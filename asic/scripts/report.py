#!/usr/bin/env python3
"""Build the DVIP breakpoint report (one self-contained HTML file) from results folders.

    python report.py <folder> [<folder> ...] [-o report.html] [--pd-target 0.99]

Reads every results.jsonl / summary.json below the given folders (a regress.py output,
a single run's results dir, or several of either) and writes:
    - run summary (packets, PASS/PERF/HARD_FAIL, false alarms per second)
    - breakpoint table: lowest SNR from which Pd stays >= target, per channel model
    - Pd vs SNR per channel, detection latency histogram, CFO error vs SNR
    - SNR x CFO pass-rate heatmap
    - flag counts and a failure table with replay commands
"""
from __future__ import annotations

import argparse
import html
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

PALETTE = ["#3366cc", "#dc7633", "#2e9e5b", "#a04ac2", "#c0392b", "#7f8c8d", "#16a085", "#d4ac0d"]


def load(folders):
    rows, sums = [], []
    for f in folders:
        for p in Path(f).rglob("results.jsonl"):
            for line in p.read_text().splitlines():
                if line.strip():
                    r = json.loads(line)
                    r["_dir"] = str(p.parent)
                    rows.append(r)
        for p in Path(f).rglob("summary.json"):
            s = json.loads(p.read_text())
            s["_dir"] = str(p.parent)
            sums.append(s)
    return rows, sums


def snr_bin(v, w=5):
    return int(math.floor(v / w) * w)


def cfo_bin(v, w=100e3):
    return int(math.floor(v / w) * w)


def ok_packet(r, cfo_max=None):
    m = r["metrics"]
    if r["hard_fail"] or not m.get("detected"):
        return False
    return not any(f in r["perf"] for f in ("late", "cfo_error", "missed"))


# ------------------------------------------------------------------ tiny SVG helpers
def line_chart(series, title, xlabel, ylabel, ymin=None, ymax=None, hline=None, w=640, h=300):
    pts = [p for s in series.values() for p in s]
    if not pts:
        return f"<p><i>{html.escape(title)}: no data</i></p>"
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x0, x1 = min(xs), max(xs)
    y0 = min(ys) if ymin is None else ymin
    y1 = max(ys) if ymax is None else ymax
    if x1 == x0:
        x1 = x0 + 1
    if y1 == y0:
        y1 = y0 + 1
    L, R, T, B = 60, 130, 30, 45
    X = lambda x: L + (x - x0) / (x1 - x0) * (w - L - R)
    Y = lambda y: h - B - (y - y0) / (y1 - y0) * (h - T - B)
    out = [f'<svg width="{w}" height="{h}" class="chart"><text x="{L}" y="18" class="t">{html.escape(title)}</text>']
    for k in range(6):
        yv = y0 + k * (y1 - y0) / 5
        out.append(f'<line x1="{L}" x2="{w - R}" y1="{Y(yv):.1f}" y2="{Y(yv):.1f}" class="g"/>'
                   f'<text x="{L - 6}" y="{Y(yv) + 4:.1f}" class="a" text-anchor="end">{yv:.3g}</text>')
    for xv in sorted(set(xs)):
        out.append(f'<text x="{X(xv):.1f}" y="{h - B + 16}" class="a" text-anchor="middle">{xv:g}</text>')
    out.append(f'<text x="{(L + w - R) / 2}" y="{h - 8}" class="a" text-anchor="middle">{html.escape(xlabel)}</text>')
    out.append(f'<text x="14" y="{(T + h - B) / 2}" class="a" transform="rotate(-90 14 {(T + h - B) / 2})" text-anchor="middle">{html.escape(ylabel)}</text>')
    if hline is not None:
        out.append(f'<line x1="{L}" x2="{w - R}" y1="{Y(hline):.1f}" y2="{Y(hline):.1f}" class="h"/>')
    for i, (name, s) in enumerate(sorted(series.items())):
        c = PALETTE[i % len(PALETTE)]
        s = sorted(s)
        d = " ".join(f"{'M' if j == 0 else 'L'}{X(x):.1f},{Y(y):.1f}" for j, (x, y) in enumerate(s))
        out.append(f'<path d="{d}" fill="none" stroke="{c}" stroke-width="2"/>')
        out += [f'<circle cx="{X(x):.1f}" cy="{Y(y):.1f}" r="3" fill="{c}"><title>{name}: {x:g} -> {y:.3g}</title></circle>' for x, y in s]
        out.append(f'<text x="{w - R + 10}" y="{T + 16 * i + 10}" fill="{c}" class="a">{html.escape(str(name))}</text>')
    out.append("</svg>")
    return "".join(out)


def histogram(values, title, xlabel, bins=30, w=640, h=260):
    if not values:
        return f"<p><i>{html.escape(title)}: no data</i></p>"
    lo, hi = min(values), max(values)
    if hi == lo:
        hi = lo + 1
    width = (hi - lo) / bins
    counts = [0] * bins
    for v in values:
        counts[min(bins - 1, int((v - lo) / width))] += 1
    L, R, T, B = 50, 20, 30, 45
    cmax = max(counts)
    bw = (w - L - R) / bins
    out = [f'<svg width="{w}" height="{h}" class="chart"><text x="{L}" y="18" class="t">{html.escape(title)}</text>']
    for i, c in enumerate(counts):
        bh = c / cmax * (h - T - B)
        out.append(f'<rect x="{L + i * bw:.1f}" y="{h - B - bh:.1f}" width="{bw - 1:.1f}" height="{bh:.1f}" fill="#3366cc">'
                   f'<title>{lo + i * width:.0f}-{lo + (i + 1) * width:.0f}: {c}</title></rect>')
    for k in range(6):
        xv = lo + k * (hi - lo) / 5
        out.append(f'<text x="{L + k * (w - L - R) / 5:.1f}" y="{h - B + 16}" class="a" text-anchor="middle">{xv:.0f}</text>')
    out.append(f'<text x="{(L + w - R) / 2}" y="{h - 8}" class="a" text-anchor="middle">{html.escape(xlabel)}</text>')
    out.append(f'<text x="{L - 6}" y="{T + 4}" class="a" text-anchor="end">{cmax}</text></svg>')
    return "".join(out)


def heatmap(cells, xs, ys, title, xlabel, ylabel, w=680, h=340):
    if not cells:
        return f"<p><i>{html.escape(title)}: no data</i></p>"
    L, R, T, B = 80, 20, 30, 50
    cw = (w - L - R) / max(1, len(xs))
    ch = (h - T - B) / max(1, len(ys))
    out = [f'<svg width="{w}" height="{h}" class="chart"><text x="{L}" y="18" class="t">{html.escape(title)}</text>']
    for j, y in enumerate(ys):
        for i, x in enumerate(xs):
            if (x, y) not in cells:
                continue
            rate, n = cells[(x, y)]
            r, g = int(220 * (1 - rate)) + 30, int(180 * rate) + 40
            yy = h - B - (j + 1) * ch
            out.append(f'<rect x="{L + i * cw:.1f}" y="{yy:.1f}" width="{cw - 1:.1f}" height="{ch - 1:.1f}" fill="rgb({r},{g},70)">'
                       f'<title>{xlabel} {x:g}, {ylabel} {y:g}: {rate:.0%} of {n}</title></rect>')
            if cw > 34 and ch > 14:
                out.append(f'<text x="{L + (i + .5) * cw:.1f}" y="{yy + ch / 2 + 4:.1f}" class="c" text-anchor="middle">{rate:.0%}</text>')
    for i, x in enumerate(xs):
        out.append(f'<text x="{L + (i + .5) * cw:.1f}" y="{h - B + 16}" class="a" text-anchor="middle">{x / 1e3:g}k</text>')
    for j, y in enumerate(ys):
        out.append(f'<text x="{L - 6}" y="{h - B - (j + .5) * ch + 4:.1f}" class="a" text-anchor="end">{y:g}</text>')
    out.append(f'<text x="{(L + w - R) / 2}" y="{h - 10}" class="a" text-anchor="middle">{html.escape(xlabel)}</text>')
    out.append(f'<text x="16" y="{(T + h - B) / 2}" class="a" transform="rotate(-90 16 {(T + h - B) / 2})" text-anchor="middle">{html.escape(ylabel)}</text></svg>')
    return "".join(out)


def table(headers, rows):
    h = "".join(f"<th>{html.escape(str(x))}</th>" for x in headers)
    b = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><tr>{h}</tr>{b}</table>"


# ------------------------------------------------------------------ report
def build(rows, sums, pd_target):
    parts = []
    # run summary
    srows = []
    for s in sorted(sums, key=lambda s: (s.get("scenario", ""), s.get("seed", 0))):
        c = s.get("counts", {})
        srows.append([html.escape(s.get("scenario", "")), s.get("seed"), s.get("n_packets"), c.get("PASS", 0),
                      c.get("PERF", 0), c.get("HARD_FAIL", 0), s.get("false_alarms"),
                      f"{s.get('fa_per_s', 0):.1f}", "yes" if s.get("passed") else "<b>no</b>",
                      html.escape("; ".join(s.get("hard_fail", []))[:200])])
    parts.append("<h2>Runs</h2>" + table(["scenario", "seed", "packets", "PASS", "PERF", "HARD_FAIL",
                                          "false alarms", "FA / s", "passed", "stream hard failures"], srows))

    allpk = [r for r in rows if r["params"]]
    # Pd / pass-rate statistics use clean packets only: a packet overlapped by another, or hit
    # by a dropped UDP payload, is missed for reasons that have nothing to do with its SNR.
    pk = [r for r in allpk if not (r["truth"].get("overlapped") or r["truth"].get("damaged"))]
    n_excl = len(allpk) - len(pk)
    # Pd per (channel, snr bin)
    det = defaultdict(lambda: [0, 0])
    ontime = defaultdict(lambda: [0, 0])
    for r in pk:
        k = (r["params"]["channel"], snr_bin(r["params"]["snr_db"]))
        det[k][1] += 1
        ontime[k][1] += 1
        if r["metrics"].get("detected"):
            det[k][0] += 1
            if "late" not in r["perf"]:
                ontime[k][0] += 1
    pd_series = defaultdict(list)
    for (ch, sb), (a, n) in det.items():
        pd_series[f"ch {ch}"].append((sb, a / n))
    ot_series = defaultdict(list)
    for (ch, sb), (a, n) in ontime.items():
        ot_series[f"ch {ch}"].append((sb, a / n))

    # breakpoints
    brows = []
    for ch in sorted({k[0] for k in det}):
        bins = sorted((sb, a / n, n) for (c, sb), (a, n) in det.items() if c == ch)
        bp = None
        for i in range(len(bins)):
            if all(p >= pd_target for _, p, _ in bins[i:]):
                bp = bins[i][0]
                break
        brows.append([ch, f"{bp} dB" if bp is not None else "not reached", sum(n for *_, n in bins),
                      " ".join(f"{sb}:{p:.0%} (n={n})" for sb, p, n in bins)])
    parts.append(f"<h2>Breakpoints</h2><p>Lowest SNR bin (5 dB, lower edge) from which Pd stays at or above "
                 f"{pd_target:.0%} for every higher bin. Clean packets only: {n_excl} overlapped or "
                 f"UDP-damaged packets are excluded here and counted in the flag table. Bins with few "
                 f"packets (n) are not meaningful; the sweep regression is sized for these curves.</p>"
                 + table(["channel", f"Pd &ge; {pd_target:.0%} from", "packets", "Pd per SNR bin"], brows))

    parts.append("<h2>Detection</h2>")
    parts.append(line_chart(pd_series, "Detection probability vs SNR", "SNR bin (dB)", "Pd", 0, 1, hline=pd_target))
    parts.append(line_chart(ot_series, "Detected before the deadline (CFO sum on plateau) vs SNR", "SNR bin (dB)", "fraction", 0, 1, hline=pd_target))
    lat = [r["metrics"]["latency_samples"] for r in pk if r["metrics"].get("detected")]
    parts.append(histogram(lat, "Detection latency (samples from STF start; deadline ~87)", "samples"))
    hi_ = [r["metrics"]["fall_after_stf_end"] for r in pk if r["metrics"].get("fall_after_stf_end") is not None]
    parts.append(histogram(hi_, "stf_det fall relative to STF end", "samples (negative = before STF end)"))

    # CFO
    cfo = defaultdict(list)
    for r in pk:
        m = r["metrics"]
        if m.get("cfo_err_hz") is not None and "cfo_beyond_wrap" not in r["perf"]:
            cfo[(r["params"]["channel"], snr_bin(r["params"]["snr_db"]))].append(m["cfo_err_hz"])
    cfo_series = defaultdict(list)
    for (ch, sb), v in cfo.items():
        cfo_series[f"ch {ch}"].append((sb, math.sqrt(sum(x * x for x in v) / len(v)) / 1e3))
    parts.append("<h2>CFO</h2>")
    parts.append(line_chart(cfo_series, "RMS coarse CFO error vs SNR (inside +/-625 kHz)", "SNR bin (dB)", "kHz"))
    res = defaultdict(list)
    for r in pk:
        v = r["metrics"].get("derot_residual_hz")
        if v is not None:
            res[(r["params"]["channel"], snr_bin(r["params"]["snr_db"]))].append(v)
    res_series = defaultdict(list)
    for (ch, sb), v in res.items():
        res_series[f"ch {ch}"].append((sb, math.sqrt(sum(x * x for x in v) / len(v)) / 1e3))
    parts.append(line_chart(res_series, "RMS residual CFO after derotation (LTF) vs SNR", "SNR bin (dB)", "kHz"))

    # heatmap SNR x CFO
    cell = defaultdict(lambda: [0, 0])
    for r in pk:
        k = (cfo_bin(r["params"]["cfo_hz"]), snr_bin(r["params"]["snr_db"]))
        cell[k][1] += 1
        cell[k][0] += ok_packet(r)
    xs = sorted({k[0] for k in cell})
    ys = sorted({k[1] for k in cell})
    parts.append(heatmap({k: (a / n, n) for k, (a, n) in cell.items()}, xs, ys,
                         "Pass rate (detected on time, CFO within target, no hard failure)",
                         "CFO bin (100 kHz, lower edge)", "SNR bin (dB)"))

    # flags + failures
    flags = Counter(f for r in allpk for f in r["perf"])
    hard = Counter(f for r in allpk for f in r["hard_fail"])
    parts.append("<h2>Flags</h2>" + table(["flag", "kind", "packets"],
                 [[html.escape(k), "hard", v] for k, v in hard.most_common()] +
                 [[html.escape(k), "perf", v] for k, v in flags.most_common()]))
    fails = [r for r in allpk if r["hard_fail"]] + [r for r in allpk if not r["hard_fail"] and r["perf"]]
    frows = []
    for r in fails[:100]:
        p = r["params"]
        frows.append([html.escape(r.get("scenario", "")), r.get("stream_seed"), r["pkt_id"], r["status"],
                      f"{p['snr_db']:.1f}", f"{p['cfo_hz'] / 1e3:.1f}", p["channel"],
                      html.escape(", ".join(r["hard_fail"] + r["perf"])),
                      html.escape(str(Path(r["_dir"]) / "failures" / f"pkt_{r['pkt_id']:04d}"))])
    parts.append(f"<h2>Failing packets</h2><p>{len(fails)} packets with a hard failure or perf flag "
                 f"(first 100; hard failures first).</p>"
                 + table(["scenario", "seed", "pkt", "status", "SNR dB", "CFO kHz", "ch", "flags", "dump"], frows))
    return parts


CSS = """body{font:14px system-ui,sans-serif;margin:24px;max-width:1100px;color:#222}
table{border-collapse:collapse;margin:8px 0 20px}td,th{border:1px solid #ccc;padding:4px 8px;font-size:12.5px;text-align:left}
th{background:#f3f3f3}.chart{display:block;margin:10px 0 18px}.t{font-weight:600;font-size:13px}
.a{font-size:11px;fill:#555}.c{font-size:10.5px;fill:#fff}.g{stroke:#eee}.h{stroke:#c0392b;stroke-dasharray:4 3}"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="+")
    ap.add_argument("-o", "--out", default=None)
    ap.add_argument("--pd-target", type=float, default=0.99)
    a = ap.parse_args()
    rows, sums = load(a.folders)
    out = Path(a.out) if a.out else Path(a.folders[0]) / "report.html"
    body = "".join(build(rows, sums, a.pd_target))
    out.write_text(f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Aperture DVIP report</title>"
                   f"<style>{CSS}</style></head><body><h1>Aperture DVIP report</h1>"
                   f"<p>{len(rows)} packets from {len(sums)} runs: {html.escape(', '.join(a.folders))}</p>{body}</body></html>")
    print(f"wrote {out} ({len(rows)} packets, {len(sums)} runs)")


if __name__ == "__main__":
    main()
