"""Print what failed in a report of ``bru run --reporter-json``.

    python3 summary.py results.json
"""

import json
import sys
from pathlib import Path

d = json.loads(Path(sys.argv[1]).read_text("utf-8"))
runs = d if isinstance(d, list) else [d]
total = bad = skipped = 0
for it in runs:
    for r in it["results"]:
        total += 1
        name = r.get("name") or r["test"]["filename"]
        resp = r.get("response") or {}
        if resp.get("status") == "skipped" or r.get("status") == "skipped":
            skipped += 1
            continue
        fails = []
        for a in r.get("assertionResults", []):
            if a["status"] != "pass":
                fails.append(f'{a["lhsExpr"]} {a["rhsExpr"]}: {a.get("error","")}')
        for k in ("testResults", "preRequestTestResults", "postResponseTestResults"):
            for t in r.get(k, []):
                if t["status"] != "pass":
                    fails.append(f'{t["description"]}: {t.get("error","")}')
        if r.get("error"):
            fails.append("ERR " + str(r["error"]))
        if fails:
            bad += 1
            body = json.dumps(resp.get("data"))[:200]
            print(f'## {r["test"]["filename"] if "test" in r else name} [{resp.get("status")}] {body}')
            for x in dict.fromkeys(fails):
                print("    ", x[:220])
print("requests", total, "failed", bad, "skipped", skipped)
sys.exit(1 if bad else 0)
