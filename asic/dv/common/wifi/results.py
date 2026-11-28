"""Per-packet JSONL results, run summary, and failure dumps for replay."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import List, Optional

import numpy as np


def _jsonable(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(f"not JSON serialisable: {type(o)}")


class ResultWriter:
    def __init__(self, out_dir, scenario: str, seed: int, replay_cmd: Optional[str] = None):
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        self.scenario = scenario
        self.seed = seed
        self.replay_cmd = replay_cmd or os.environ.get("APERTURE_REPLAY_CMD", "")

    def write(self, results, summary, coverage=None) -> Path:
        with open(self.out / "results.jsonl", "w") as f:
            for r in results:
                d = r.to_dict()
                d["scenario"] = self.scenario
                d["stream_seed"] = self.seed
                f.write(json.dumps(d, default=_jsonable) + "\n")
        s = summary.to_dict()
        if coverage is not None:
            s["coverage"] = coverage.to_dict()
            s["coverage_holes"] = coverage.holes()
        with open(self.out / "summary.json", "w") as f:
            json.dump(s, f, indent=2, default=_jsonable)
        return self.out

    def write_trace(self, name: str, rows: List[dict]) -> Path:
        import csv
        path = self.out / name
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        return path

    def dump_failure(self, res, stream, margin: int = 500) -> Path:
        """Save the failing packet's samples (stream indices), its truth and how to replay it."""
        t = stream.truths[res.pkt_id]
        d = self.out / "failures" / f"pkt_{res.pkt_id:04d}"
        d.mkdir(parents=True, exist_ok=True)
        lo = max(0, t.start - margin)
        hi = min(stream.n_samples, t.end + t.channel_span + margin)
        stream.iq[lo:hi].astype(">i2").tofile(d / "samples.bin")
        info = {"result": res.to_dict(), "truth_stream_space": t.to_dict(with_channel=True),
                "window": [lo, hi], "note": "samples.bin is int16 big-endian I,Q from stream index window[0]"}
        (d / "truth.json").write_text(json.dumps(info, indent=2, default=_jsonable))
        (d / "replay.txt").write_text(
            f"{self.replay_cmd}\n# deterministic: same scenario + seed regenerates this packet "
            f"(pkt_id {res.pkt_id}, packet seed {res.seed}); add --waves to dump waveforms\n")
        return d
