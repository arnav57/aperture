#!/usr/bin/env python3
"""Run a regression list serially (one Questa seat) and collect DVIP results.

A regression YAML (asic/dv/iris/regressions/<name>.yaml):

    name: nightly
    runs:
      - {tb: iris, top: iris_top, test: iris_rand_test, scenario: nightly, seeds: 4, seed_base: 1000}
      - {tb: cordic, top: cordic, test: cordic_base_test}

`seeds` is a count (seed_base, seed_base+1, ...) or an explicit list. Each run calls run.py
with --no-waves (replay a failure with the command in its failures/*/replay.txt).

Output: asic/regress/<name>_<timestamp>/ with one results dir per run, run logs,
and regress_summary.json. Then build the report with:  python report.py <that folder>
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import yaml

SCRIPTS = Path(__file__).resolve().parent
ASIC = SCRIPTS.parent
REGRESSIONS = ASIC / "dv" / "iris" / "regressions"


def expand(run: dict):
    seeds = run.get("seeds", [None])
    if isinstance(seeds, int):
        base = int(run.get("seed_base", 1))
        seeds = list(range(base, base + seeds))
    for s in seeds:
        yield s


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("regression", help="name under dv/iris/regressions or a YAML path")
    ap.add_argument("--out", default=None, help="output folder (default asic/regress/<name>_<time>)")
    ap.add_argument("--dry-run", action="store_true", help="print the run.py commands only")
    args = ap.parse_args()

    path = Path(args.regression)
    if not path.suffix:
        path = REGRESSIONS / f"{args.regression}.yaml"
    reg = yaml.safe_load(path.read_text())
    name = reg.get("name", path.stem)
    out = Path(args.out) if args.out else ASIC / "regress" / f"{name}_{datetime.now():%Y%m%d_%H%M%S}"
    out.mkdir(parents=True, exist_ok=True)

    jobs = []
    for run in reg["runs"]:
        for seed in expand(run):
            tag = f"{run['test']}" + (f"_{run['scenario']}" if run.get("scenario") else "") + (f"_s{seed}" if seed is not None else "")
            cmd = [sys.executable, str(SCRIPTS / "run.py"), "-tb", run["tb"], "-test", run["test"],
                   "-top", run["top"], "--no-waves", "--results-dir", str(out / tag / "results")]
            if seed is not None:
                cmd += ["--seed", str(seed)]
            if run.get("scenario"):
                cmd += ["--scenario", run["scenario"]]
            jobs.append((tag, cmd))

    print(f"regression {name}: {len(jobs)} sims -> {out}")
    summary = {"name": name, "regression_file": str(path), "started": datetime.now().isoformat(), "runs": []}
    for k, (tag, cmd) in enumerate(jobs, 1):
        print(f"[{k}/{len(jobs)}] {tag}\n    {' '.join(cmd)}")
        if args.dry_run:
            continue
        (out / tag).mkdir(parents=True, exist_ok=True)
        t0 = time.time()
        with open(out / tag / "run.log", "w") as logf:
            rc = subprocess.call(cmd, cwd=SCRIPTS, stdout=logf, stderr=subprocess.STDOUT)
        dt = time.time() - t0
        entry = {"tag": tag, "cmd": cmd, "returncode": rc, "seconds": round(dt, 1), "passed": rc == 0}
        sj = out / tag / "results"
        entry["dvip"] = {}
        for f in sorted(sj.glob("*/summary.json")):
            s = json.loads(f.read_text())
            entry["dvip"][f.parent.name] = {"counts": s.get("counts"), "false_alarms": s.get("false_alarms"),
                                            "packets": s.get("n_packets"), "hard_fail": s.get("hard_fail")}
        n_pk = sum(v["packets"] or 0 for v in entry["dvip"].values())
        if n_pk:
            entry["packets_per_minute"] = round(n_pk / (dt / 60), 1)
        summary["runs"].append(entry)
        print(f"    {'PASS' if rc == 0 else 'FAIL'} in {dt / 60:.1f} min"
              + "".join(f", {k}: {v['counts']}" for k, v in entry.get("dvip", {}).items()))
        (out / "regress_summary.json").write_text(json.dumps(summary, indent=2))

    if args.dry_run:
        return 0
    n_fail = sum(1 for r in summary["runs"] if not r["passed"])
    summary["finished"] = datetime.now().isoformat()
    (out / "regress_summary.json").write_text(json.dumps(summary, indent=2))
    print(f"\n{len(jobs) - n_fail}/{len(jobs)} sims passed. Report: python {SCRIPTS / 'report.py'} {out}")
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
