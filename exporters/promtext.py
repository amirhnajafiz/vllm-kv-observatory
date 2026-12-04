"""A small Prometheus text exposition: counters and gauges with labels, served over HTTP.

The exporters of this repository use it instead of a client library so they run on a bare
Python image. Label sets are fixed by the callers: no session or prefix id is ever a label.
"""

import http.server
import socketserver
import threading


def _escape(value):
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _format(value):
    if value == float("inf"):
        return "+Inf"
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return repr(value) if isinstance(value, float) else str(value)


class Metric:
    def __init__(self, name, kind, help_text, labels=()):
        self.name = name
        self.kind = kind
        self.help = help_text
        self.labels = tuple(labels)
        self.values = {}

    def key(self, labels):
        if set(labels) != set(self.labels):
            raise ValueError("%s takes labels %s, not %s" % (self.name, self.labels, sorted(labels)))
        return tuple(str(labels[name]) for name in self.labels)

    def render(self):
        lines = ["# HELP %s %s" % (self.name, self.help), "# TYPE %s %s" % (self.name, self.kind)]
        for key, value in sorted(self.values.items()):
            if key:
                pairs = ",".join('%s="%s"' % (name, _escape(part)) for name, part in zip(self.labels, key, strict=True))
                lines.append("%s{%s} %s" % (self.name, pairs, _format(value)))
            else:
                lines.append("%s %s" % (self.name, _format(value)))
        return lines


class Histogram:
    """A cumulative histogram with fixed buckets and fixed labels."""

    def __init__(self, name, help_text, buckets, labels=()):
        self.name = name
        self.help = help_text
        self.buckets = sorted(buckets) + [float("inf")]
        self.labels = tuple(labels)
        self.series = {}

    def observe(self, value, **labels):
        key = tuple(str(labels[name]) for name in self.labels)
        counts, total = self.series.get(key, ([0] * len(self.buckets), [0.0, 0]))
        for index, bound in enumerate(self.buckets):
            if value <= bound:
                counts[index] += 1
        total[0] += value
        total[1] += 1
        self.series[key] = (counts, total)

    def render(self):
        lines = ["# HELP %s %s" % (self.name, self.help), "# TYPE %s histogram" % self.name]
        for key, (counts, total) in sorted(self.series.items()):
            base = ['%s="%s"' % (name, _escape(part)) for name, part in zip(self.labels, key, strict=True)]
            for bound, count in zip(self.buckets, counts, strict=True):
                pairs = ",".join(base + ['le="%s"' % _format(float(bound))])
                lines.append("%s_bucket{%s} %d" % (self.name, pairs, count))
            suffix = "{%s}" % ",".join(base) if base else ""
            lines.append("%s_sum%s %s" % (self.name, suffix, _format(float(total[0]))))
            lines.append("%s_count%s %d" % (self.name, suffix, total[1]))
        return lines


class Registry:
    def __init__(self):
        self.metrics = {}
        self.lock = threading.Lock()

    def _get(self, name, kind, help_text, labels):
        metric = self.metrics.get(name)
        if metric is None:
            metric = self.metrics[name] = Metric(name, kind, help_text, labels)
        return metric

    def counter(self, name, help_text, labels=()):
        return self._get(name, "counter", help_text, labels)

    def gauge(self, name, help_text, labels=()):
        return self._get(name, "gauge", help_text, labels)

    def histogram(self, name, help_text, buckets, labels=()):
        metric = self.metrics.get(name)
        if metric is None:
            metric = self.metrics[name] = Histogram(name, help_text, buckets, labels)
        return metric

    def inc(self, name, amount=1, **labels):
        with self.lock:
            metric = self.metrics[name]
            key = metric.key(labels)
            metric.values[key] = metric.values.get(key, 0) + amount

    def set(self, name, value, **labels):
        with self.lock:
            metric = self.metrics[name]
            metric.values[metric.key(labels)] = value

    def clear(self, name):
        with self.lock:
            self.metrics[name].values.clear()

    def observe(self, name, value, **labels):
        with self.lock:
            self.metrics[name].observe(value, **labels)

    def value(self, name, **labels):
        metric = self.metrics[name]
        return metric.values.get(metric.key(labels), 0)

    def render(self):
        with self.lock:
            lines = []
            for metric in self.metrics.values():
                lines.extend(metric.render())
            return "\n".join(lines) + "\n"


class _Server(http.server.ThreadingHTTPServer):
    def server_bind(self):
        # HTTPServer.server_bind looks the host up with getfqdn, seconds on a host without
        # reverse DNS: the exporter would start behind the client it runs beside.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def serve(registry, port, host="0.0.0.0"):
    """Serve `registry` on /metrics in a daemon thread; returns the server."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802, the stdlib's name
            if self.path.split("?")[0] not in ("/metrics", "/"):
                self.send_error(404)
                return
            body = registry.render().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = _Server((host, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
