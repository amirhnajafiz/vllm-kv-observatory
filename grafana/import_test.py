"""Imports every dist/dashboards/*.json into a clean Grafana and fails on any error (PLAN.md 6.5).

    python grafana/import_test.py --grafana http://127.0.0.1:3000 --prometheus http://prometheus:9090

Creates a Prometheus datasource (it may point at an empty Prometheus), then posts each file to
/api/dashboards/import with DS_PROMETHEUS bound to it, and reads the dashboard back.
"""

import argparse
import base64
import glob
import json
import os
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))


def call(base, auth, method, path, body=None):
    request = urllib.request.Request(base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json", "Authorization": auth})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read() or b"{}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--grafana", default="http://127.0.0.1:3000")
    parser.add_argument("--prometheus", default="http://127.0.0.1:9090")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--password", default="admin")
    parser.add_argument("--dist", default=os.path.join(os.path.dirname(HERE), "dist", "dashboards"))
    args = parser.parse_args(argv)
    auth = "Basic " + base64.b64encode(("%s:%s" % (args.user, args.password)).encode()).decode()
    for _ in range(60):
        try:
            call(args.grafana, auth, "GET", "/api/health")
            break
        except (urllib.error.URLError, ConnectionError):
            time.sleep(2)
    try:
        source = call(args.grafana, auth, "POST", "/api/datasources",
                      {"name": "import-test", "type": "prometheus", "access": "proxy", "url": args.prometheus})
        uid = source["datasource"]["uid"]
    except urllib.error.HTTPError as error:
        if error.code != 409:
            raise
        uid = call(args.grafana, auth, "GET", "/api/datasources/name/import-test")["uid"]
    files = sorted(glob.glob(os.path.join(args.dist, "*.json")))
    if not files:
        raise SystemExit("no files in %s: run make export" % args.dist)
    failed = 0
    for path in files:
        with open(path) as handle:
            dashboard = json.load(handle)
        body = {"dashboard": dashboard, "overwrite": True, "folderUid": "",
                "inputs": [{"name": "DS_PROMETHEUS", "type": "datasource", "pluginId": "prometheus", "value": uid}]}
        try:
            result = call(args.grafana, auth, "POST", "/api/dashboards/import", body)
            back = call(args.grafana, auth, "GET", "/api/dashboards/uid/" + result["uid"])
            panels = len(back["dashboard"]["panels"])
            print("ok   %s -> %s (%d panels)" % (os.path.basename(path), result["uid"], panels))
        except urllib.error.HTTPError as error:
            failed += 1
            print("FAIL %s: %s %s" % (os.path.basename(path), error.code, error.read()[:500]))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
