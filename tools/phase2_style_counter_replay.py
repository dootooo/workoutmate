#!/usr/bin/env python3
"""Offline replay of the proposed style-aware production candidate detector.

This is the gate before touching the production counter:
  - adult sessions only
  - fixed torso scale (like the app locks it at countdown start)
  - 1.2 s style ratio + hysteresis
  - hip candidates for feet-together; hip + higher-foot fusion for alternating
  - adaptive crossing detectors, 200 ms refractory
  - low-amplitude rejection (0.05)
  - labels are used only for evaluation, never for candidate generation
"""
import csv
import math
import pathlib
import statistics
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from phase2_offline_classifier import load_frames, parse_segments  # noqa: E402

MANIFEST = ROOT / "data" / "phase2_manifest.csv"
OUT = ROOT / "data" / "style_counter_replay.csv"

STYLE_WINDOW_S = 1.2
STYLE_ENTER = 0.55
STYLE_EXIT = 0.42
STYLE_HOLD_S = 0.6
HIP_THRESHOLD = 0.028
TOP_THRESHOLD = 0.020
REFRACTORY_S = 0.2
MIN_EVENT_AMPLITUDE = 0.05
EVENT_AMP_WINDOW_S = 0.6
SIGNAL_MODE = "style"  # style | top | union | hip


def load_rows(path):
    frames = load_frames(path)
    if not frames:
        return []
    t0 = frames[0]["t"]
    raw = []
    for frame in frames:
        p = frame["p"]
        if len(p) < 17:
            continue
        if any(p[i][2] < 0.2 for i in (5, 6, 11, 12)):
            continue
        sx = (p[5][0] + p[6][0]) / 2
        sy = (p[5][1] + p[6][1]) / 2
        hx = (p[11][0] + p[12][0]) / 2
        hy = (p[11][1] + p[12][1]) / 2
        torso = math.hypot(hx - sx, hy - sy)
        if torso < 1e-3:
            continue
        la = p[15]
        ra = p[16]
        top = None
        diff = None
        if la[2] >= 0.2 and ra[2] >= 0.2:
            top = min(la[1], ra[1])
            diff = abs(la[1] - ra[1])
        raw.append(( (frame["t"] - t0) / 1000.0, hy, torso, top, diff))
    if not raw:
        return []
    # The app locks the torso scale when the full body is detected; use a
    # robust early-session median as the replay equivalent.
    early = [r[2] for r in raw[:60]]
    locked_torso = statistics.median(early) if early else raw[0][2]
    rows = []
    for t, hy, torso, top, diff in raw:
        if locked_torso < 1e-3:
            continue
        rows.append(
            {
                "t": t,
                "hip": hy / locked_torso,
                "top": top / locked_torso if top is not None else None,
                "diff": diff / locked_torso if diff is not None else None,
            }
        )
    return rows


def amplitude(values):
    if not values:
        return 0.0
    return float(np.percentile(values, 95) - np.percentile(values, 5))


class CrossingDetector:
    def __init__(self, threshold):
        self.threshold = threshold
        self.smoothed = None
        self.baseline = None
        self.above = False
        self.last = -1e9

    def update(self, value, t):
        if value is None:
            return False
        if self.smoothed is None:
            self.smoothed = value
            self.baseline = value
            return False
        self.smoothed = 0.60 * value + 0.40 * self.smoothed
        self.baseline = 0.12 * self.smoothed + 0.88 * self.baseline
        centered = self.smoothed - self.baseline
        was_above = self.above
        if centered > self.threshold:
            self.above = True
        elif centered < -0.5 * self.threshold:
            self.above = False
        if self.above and not was_above and t - self.last >= REFRACTORY_S:
            self.last = t
            return True
        return False


def style_ratio(rows, t):
    window = [r for r in rows if t - STYLE_WINDOW_S <= r["t"] <= t]
    if len(window) < 8:
        return None
    hip = amplitude([r["hip"] for r in window])
    diffs = [r["diff"] for r in window if r["diff"] is not None]
    if hip < 0.03 or len(diffs) < 6:
        return None
    return amplitude(diffs) / hip


def precompute_style_ratios(rows):
    """Style ratio depends only on the signal, not on gating parameters."""
    return [style_ratio(rows, row["t"]) for row in rows]


def detect(rows, ratios=None):
    if ratios is None:
        ratios = precompute_style_ratios(rows)
    hip_detector = CrossingDetector(HIP_THRESHOLD)
    top_detector = CrossingDetector(TOP_THRESHOLD)
    style = False
    style_known = False
    pending = None
    pending_since = None
    events = []
    last_event = -1e9

    for index, row in enumerate(rows):
        t = row["t"]
        ratio = ratios[index]
        if ratio is not None:
            if not style_known:
                style_known = True
                style = ratio >= STYLE_ENTER
            else:
                desired = style
                if style and ratio <= STYLE_EXIT:
                    desired = False
                elif not style and ratio >= STYLE_ENTER:
                    desired = True
                if desired == style:
                    pending = None
                elif pending != desired:
                    pending = desired
                    pending_since = t
                elif pending_since is not None and t - pending_since >= STYLE_HOLD_S:
                    style = desired
                    pending = None

        hip_event = hip_detector.update(row["hip"], t)
        top_event = top_detector.update(row["top"], t)
        if SIGNAL_MODE == "top":
            selected = top_event
            source = "top"
        elif SIGNAL_MODE == "union":
            selected = hip_event or top_event
            source = "top" if (top_event and not hip_event) else "hip"
        elif SIGNAL_MODE == "hip":
            selected = hip_event
            source = "hip"
        else:
            selected = (hip_event or top_event) if style else hip_event
            source = "top" if (style and top_event and not hip_event) else "hip"
        if not selected:
            continue
        if t - last_event < REFRACTORY_S:
            continue
        values = [
            (r[source] if r[source] is not None else r["hip"])
            for r in rows
            if t - EVENT_AMP_WINDOW_S <= r["t"] <= t + EVENT_AMP_WINDOW_S
        ]
        if amplitude(values) < MIN_EVENT_AMPLITUDE:
            continue
        last_event = t
        events.append((t, style, source))
    return events


def main():
    with MANIFEST.open(encoding="utf-8") as handle:
        manifest = list(csv.DictReader(handle))

    results = []
    for row in manifest:
        if row.get("age", "").strip():
            try:
                if int(row["age"]) < 18:
                    continue
            except ValueError:
                pass
        if not row.get("actual_jumps", "").strip():
            continue
        path = ROOT / "data" / "sessions" / f"session_{row['session_id']}.jsonl"
        if not path.exists():
            continue
        rows = load_rows(path)
        if not rows:
            continue
        ratios = precompute_style_ratios(rows)
        events = detect(rows, ratios)
        segments = parse_segments(row.get("segments", ""))
        jump_segments = [(s, e) for s, e, kind in segments if kind == "jump"]
        negative_segments = [(s, e) for s, e, kind in segments if kind != "jump"]
        actual = int(row["actual_jumps"])
        if jump_segments:
            positive_events = [event for event in events if any(s <= event[0] < e for s, e in jump_segments)]
            negative_events = [event for event in events if any(s <= event[0] < e for s, e in negative_segments)]
        else:
            positive_events = events
            negative_events = []
        count = len(positive_events)
        results.append(
            {
                "group": row["group"],
                "session_id": row["session_id"],
                "actual": actual,
                "app_count": row.get("app_count", ""),
                "candidate_count": count,
                "error": count - actual,
                "false_in_negative": len(negative_events),
                "alternating_events": sum(1 for _, alt, _ in positive_events if alt),
                "style": "alternating" if sum(1 for _, alt, _ in positive_events if alt) > len(positive_events) / 2 else "feet",
            }
        )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)

    positives = [r for r in results if r["actual"] > 0]
    negatives = [r for r in results if r["actual"] == 0]
    errors = [abs(r["error"]) for r in positives]
    print(f"sessions={len(results)} positive={len(positives)} negative={len(negatives)}")
    print(f"positive MAE={statistics.mean(errors):.2f} max={max(errors)}")
    print(f"positive signed mean={statistics.mean(r['error'] for r in positives):.2f}")
    print(f"negative candidate max={max((r['candidate_count'] for r in negatives), default=0)}")
    print(f"negative false events max={max((r['false_in_negative'] for r in negatives), default=0)}")
    print("\nper session:")
    for result in results:
        print(
            f"  {result['group']:8s} actual={result['actual']:3d} app={result['app_count']:>4s} "
            f"candidate={result['candidate_count']:3d} error={result['error']:+3d} "
            f"false_neg={result['false_in_negative']:2d} style={result['style']}"
        )
    print(f"\nSaved {OUT}")


if __name__ == "__main__":
    main()
