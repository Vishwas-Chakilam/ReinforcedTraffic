"""Copy tuned settings, a trained policy and a benchmark from runs/ into the package.

    rtraffic tune                                   writes runs/tuning.json
    rtraffic train --episodes 420 --workers 4       writes runs/hitech_dqn.npz
    python scripts/publish.py settings policy
    rtraffic benchmark                              writes runs/benchmark/
    python scripts/publish.py benchmark
"""

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA, RUNS, DOCS = ROOT / "rtraffic" / "data", ROOT / "runs", ROOT / "docs" / "evidence"


def settings():
    path = DATA / "tuned.json"
    out = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for source in RUNS.glob("tuning*.json"):
        found = json.loads(source.read_text(encoding="utf-8"))
        out[found["site"]] = {kind: {k: v for k, v in rows[0].items() if k != "mean_delay_s"} for kind, rows in found["results"].items()}
        shutil.copy(source, DOCS / f"tuning-{found['site']}.json")
    path.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out))


def policy():
    for source in RUNS.glob("*_dqn.npz"):
        shutil.copy(source, DATA / source.name)
        shutil.copy(source.with_suffix(".json"), DOCS / f"training-{source.stem}.json")
        print("policy", source.name)


def benchmark():
    shutil.copy(RUNS / "benchmark" / "benchmark.json", DATA / "benchmark.json")
    shutil.copy(RUNS / "benchmark" / "runs.csv", DOCS / "benchmark-runs.csv")
    print("benchmark")


if __name__ == "__main__":
    DOCS.mkdir(parents=True, exist_ok=True)
    for name in sys.argv[1:] or ["settings", "policy", "benchmark"]:
        {"settings": settings, "policy": policy, "benchmark": benchmark}[name]()
