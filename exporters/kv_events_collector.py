"""Block-level KV cache events from vLLM's ZMQ publisher, as bounded Prometheus series.

    python exporters/kv_events_collector.py --endpoint tcp://vllm:5557 --port 9108 --out recordings/events

OPTIONAL: needs an engine started with KV_EVENTS=1 (serve.sh adds `--kv-events-config`).
The layout, checked against vllm/distributed/kv_events.py of v0.32.0: a ZMQ multipart (topic,
8 byte sequence, payload) whose payload is msgpack `[ts, [event, ...], dp_rank]` (EventBatch is
array_like), each event a map tagged by `type`: `{"type": "BlockStored", "block_hashes",
"parent_block_hash", "token_ids", "block_size", "lora_id", "medium", ...}`, `{"type":
"BlockRemoved", "block_hashes", "medium", ...}` or `{"type": "AllBlocksCleared"}`. Older
array-encoded events are read too. medium is GPU, CPU or STORAGE.

Published, never one label per block or prefix:

    kvobs_blocks_resident{medium}                 blocks stored and not yet removed
    kvobs_block_stores_total{medium}              block stores
    kvobs_block_removals_total{medium}            block removals
    kvobs_block_restores_total{medium}            a block stored again after its removal:
                                                  evicted, then computed or loaded again
    kvobs_block_residency_seconds{medium}         histogram, store to removal
    kvobs_block_reuse_gap_seconds{medium}         histogram, removal to the next store
    kvobs_prefix_rank_requests{rank}              store events under the 20 busiest prefix heads

Raw events go to hourly gzipped JSON line files under --out for offline analysis.
"""

import argparse
import datetime
import gzip
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import promtext  # noqa: E402

BUCKETS = [0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600]
TOP = 20


def decode_batch(payload):
    """`(ts, [(kind, fields)])` of one msgpack payload."""
    import msgpack

    batch = msgpack.unpackb(payload, raw=False, strict_map_key=False)
    if isinstance(batch, dict):
        ts, events = batch.get("ts", time.time()), batch.get("events", [])
    else:
        ts, events = batch[0], batch[1]
    found = []
    for event in events:
        if isinstance(event, dict):
            kind = event.get("type") or event.get("tag")
            found.append((kind, event))
            continue
        kind = event[0]
        if kind == "BlockStored":
            fields = dict(zip(["block_hashes", "parent_block_hash", "token_ids", "block_size", "lora_id",
                               "medium"], event[1:], strict=False))
        elif kind == "BlockRemoved":
            fields = dict(zip(["block_hashes", "medium"], event[1:], strict=False))
        else:
            fields = {}
        found.append((kind, fields))
    return ts, found


def _key(block_hash):
    return block_hash.hex() if isinstance(block_hash, (bytes, bytearray)) else block_hash


class Blocks:
    """Blocks by hash: parent, root, store and removal times, store count."""

    def __init__(self, registry, cap=2_000_000):
        self.registry = registry
        self.cap = cap
        self.blocks = {}
        self.root_stores = {}
        for name, text in (("kvobs_block_stores_total", "Block stores."),
                           ("kvobs_block_removals_total", "Block removals."),
                           ("kvobs_block_restores_total", "Blocks stored again after their removal.")):
            registry.counter(name, text, ["medium"])
        registry.gauge("kvobs_blocks_resident", "Blocks stored and not yet removed.", ["medium"])
        registry.histogram("kvobs_block_residency_seconds", "Seconds from a block's store to its removal.",
                           BUCKETS, ["medium"])
        registry.histogram("kvobs_block_reuse_gap_seconds", "Seconds from a block's removal to its next store.",
                           BUCKETS, ["medium"])
        registry.gauge("kvobs_prefix_rank_requests", "Store events under the n-th busiest prefix head.", ["rank"])

    def stored(self, now, hashes, parent, medium):
        medium = medium or "GPU"
        parent = _key(parent) if parent is not None else None
        root = self.blocks[parent]["root"] if parent in self.blocks else parent
        for raw in hashes:
            key = _key(raw)
            block = self.blocks.get(key)
            if block is None:
                block = self.blocks[key] = {"parent": parent, "root": root if root is not None else key,
                                            "stored": now, "removed": None, "count": 0, "medium": medium,
                                            "resident": False}
            elif not block["resident"] and block["removed"] is not None:
                self.registry.inc("kvobs_block_restores_total", medium=medium)
                self.registry.observe("kvobs_block_reuse_gap_seconds", max(0.0, now - block["removed"]),
                                      medium=medium)
            if not block["resident"]:
                self._resident(medium, +1)
            self.registry.inc("kvobs_block_stores_total", medium=medium)
            block.update(stored=now, resident=True, medium=medium)
            block["count"] += 1
            parent = key
            root = block["root"]
        if hashes:
            self.root_stores[root] = self.root_stores.get(root, 0) + 1
        self._trim()

    def removed(self, now, hashes, medium):
        medium = medium or "GPU"
        for raw in hashes:
            block = self.blocks.get(_key(raw))
            self.registry.inc("kvobs_block_removals_total", medium=medium)
            if block is None or not block["resident"]:
                continue
            self.registry.observe("kvobs_block_residency_seconds", max(0.0, now - block["stored"]), medium=medium)
            block.update(resident=False, removed=now)
            self._resident(medium, -1)

    def cleared(self, now):
        for block in self.blocks.values():
            if block["resident"]:
                block.update(resident=False, removed=now)
        self.registry.clear("kvobs_blocks_resident")

    def _resident(self, medium, step):
        self.registry.set("kvobs_blocks_resident", self.registry.value("kvobs_blocks_resident", medium=medium) + step,
                          medium=medium)

    def _trim(self):
        if len(self.blocks) <= self.cap:
            return
        gone = sorted((block["removed"], key) for key, block in self.blocks.items() if not block["resident"])
        for _, key in gone[:len(self.blocks) - self.cap]:
            del self.blocks[key]

    def rank(self):
        top = sorted(self.root_stores.values(), reverse=True)[:TOP]
        for index in range(TOP):
            self.registry.set("kvobs_prefix_rank_requests", top[index] if index < len(top) else 0, rank=index + 1)


class HourlyLog:
    def __init__(self, root):
        self.root = root
        self.hour = None
        self.handle = None

    def write(self, ts, kind, fields):
        if not self.root:
            return
        hour = datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y%m%d-%H")
        if hour != self.hour:
            if self.handle:
                self.handle.close()
            os.makedirs(self.root, exist_ok=True)
            self.handle = gzip.open(os.path.join(self.root, "kv-events-%s.jsonl.gz" % hour), "at")
            self.hour = hour
        record = {"ts": ts, "kind": kind}
        record.update({key: (value.hex() if isinstance(value, bytes) else value) for key, value in fields.items()
                       if key != "token_ids"})
        if isinstance(record.get("block_hashes"), list):
            record["block_hashes"] = [_key(h) for h in record["block_hashes"]]
        self.handle.write(json.dumps(record) + "\n")


def apply(blocks, log, ts, events):
    for kind, fields in events:
        if kind == "BlockStored":
            blocks.stored(ts, fields.get("block_hashes") or [], fields.get("parent_block_hash"), fields.get("medium"))
        elif kind == "BlockRemoved":
            blocks.removed(ts, fields.get("block_hashes") or [], fields.get("medium"))
        elif kind == "AllBlocksCleared":
            blocks.cleared(ts)
        log.write(ts, kind, fields)
    blocks.rank()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--endpoint", default="tcp://127.0.0.1:5557")
    parser.add_argument("--topic", default="")
    parser.add_argument("--port", type=int, default=9108)
    parser.add_argument("--out", default="", help="directory of the hourly raw event files; none if empty")
    args = parser.parse_args(argv)
    import zmq

    registry = promtext.Registry()
    blocks = Blocks(registry)
    log = HourlyLog(args.out)
    promtext.serve(registry, args.port)
    socket = zmq.Context().socket(zmq.SUB)
    socket.connect(args.endpoint)
    socket.setsockopt_string(zmq.SUBSCRIBE, args.topic)
    while True:
        parts = socket.recv_multipart()
        ts, events = decode_batch(parts[-1])
        apply(blocks, log, ts, events)


if __name__ == "__main__":
    sys.exit(main())
