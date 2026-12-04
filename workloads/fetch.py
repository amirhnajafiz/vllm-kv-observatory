"""Brings the public workloads of sources.json onto the laptop or a host.

    python workloads/fetch.py                      every source into workloads/raw
    python workloads/fetch.py mooncake-conversation azure-conv
    python workloads/fetch.py agent-traces --shards 8   the first eight parquet shards

A source with a `url` (or `urls`) is one curl each, a release asset included;
`release` is a GitHub release asset through gh where curl cannot reach it; `hf_id` is a hub dataset, its parquet shards or the
files of its `hf_patterns` through huggingface_hub, with HF_TOKEN for a gated
one once its terms are accepted on the hub. The
raw files are data, not code: nothing here runs them.
"""

import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "raw")


def sources():
    with open(os.path.join(HERE, "sources.json")) as handle:
        return json.load(handle)["sources"]


def fetch_url(url, out):
    if os.path.exists(out):
        return "kept"
    subprocess.check_call(["curl", "-sSL", "-o", out + ".part", url])
    os.replace(out + ".part", out)
    return "fetched"


def fetch_release(spec, out_dir):
    """`owner/repo vTag, asset`."""
    repo_tag, asset = [part.strip() for part in spec.split(",", 1)]
    repo, tag = repo_tag.rsplit(" ", 1)
    if os.path.exists(os.path.join(out_dir, asset)):
        return "kept"
    subprocess.check_call(["gh", "release", "download", tag, "-R", repo, "-p", asset, "-D", out_dir])
    return "fetched"


def fetch_hub(hf_id, out_dir, shards, patterns=None, gated=False):
    """The parquet shards of a hub set, or the files matching `patterns`.
    A gated set needs the terms accepted on the hub and HF_TOKEN set."""
    try:
        from huggingface_hub import HfApi, hf_hub_download, snapshot_download
    except ImportError:
        raise SystemExit("fetch.py needs huggingface_hub for %s: pip install huggingface_hub" % hf_id)
    try:
        if patterns:
            snapshot_download(hf_id, repo_type="dataset", local_dir=out_dir, allow_patterns=list(patterns))
            return "fetched %s" % ", ".join(patterns)
        files = [entry.path for entry in HfApi().list_repo_tree(hf_id, repo_type="dataset", recursive=True)
                 if entry.path.endswith(".parquet")]
        files.sort()
        if shards:
            files = files[:shards]
        for path in files:
            hf_hub_download(hf_id, path, repo_type="dataset", local_dir=out_dir)
        return "fetched %d shard(s)" % len(files)
    except Exception as error:  # noqa: BLE001, the hub's errors are many
        text = str(error).splitlines()[0] if str(error) else type(error).__name__
        if gated or "401" in text or "403" in text or "gated" in text.lower():
            return ("gated: accept the terms at https://huggingface.co/datasets/%s and export HF_TOKEN (%s)"
                    % (hf_id, text))
        return "failed: %s" % text


def main(argv=None):
    """Entry point of fetch.py: download the sources named in sources.json."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("names", nargs="*", help="sources to fetch; all by default")
    parser.add_argument("--raw", default=RAW, help="where the raw files go")
    parser.add_argument("--shards", type=int, default=0, help="parquet shards of a hub set; all by default")
    args = parser.parse_args(argv)
    catalog = sources()
    names = args.names or list(catalog)
    for name in names:
        source = catalog.get(name)
        if source is None:
            raise SystemExit("no source %r; sources.json lists %s" % (name, ", ".join(catalog)))
        out_dir = os.path.join(args.raw, name)
        os.makedirs(out_dir, exist_ok=True)
        try:
            if "url" in source:
                result = fetch_url(source["url"], os.path.join(out_dir, os.path.basename(source["url"])))
            elif "urls" in source:
                result = ", ".join(fetch_url(url, os.path.join(out_dir, os.path.basename(url)))
                                   for url in source["urls"])
            elif "release" in source:
                result = fetch_release(source["release"], out_dir)
            elif "hf_id" in source:
                result = fetch_hub(source["hf_id"], out_dir, args.shards, source.get("hf_patterns"),
                                   source.get("gated", False))
            else:
                result = "nothing to fetch"
        except (subprocess.CalledProcessError, OSError) as error:
            # One source failing (no gh, no network) must not stop the rest.
            result = "failed: %s" % error
        print("%-22s %s" % (name, result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
