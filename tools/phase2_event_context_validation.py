#!/usr/bin/env python3
"""Candidate-event classifier with temporal context features (offline)."""
import csv
import json
import pathlib
import statistics
import sys

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import roc_auc_score

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from phase2_offline_classifier import (  # noqa: E402
    SESSION_DIR, frame_features, load_frames, parse_segments, window_vector,
)
import phase2_style_counter_replay as replay  # noqa: E402

MANIFEST = ROOT / "data" / "phase2_manifest.csv"
OUT = ROOT / "data" / "event_context_validation.json"


def load_rows(path):
    frames = load_frames(path)
    rows = []
    for frame in frames:
        item = frame_features(frame)
        if item is not None:
            rows.append(item)
    if not rows:
        return []
    t0 = rows[0]["t"]
    for row in rows:
        row["t"] -= t0
    return rows


def label_event(t, segments):
    for start, end, kind in segments:
        if start <= t < end:
            return 1 if kind == "jump" else 0
    return 0


def main():
    with MANIFEST.open(encoding="utf-8") as handle:
        manifest = list(csv.DictReader(handle))
    sessions = []
    for row in manifest:
        if row.get("age", "").strip():
            try:
                if int(row["age"]) < 18:
                    continue
            except ValueError:
                pass
        if not row.get("actual_jumps", "").strip():
            continue
        path = SESSION_DIR / f"session_{row['session_id']}.jsonl"
        if not path.exists():
            continue
        rows = load_rows(path)
        replay_rows = replay.load_rows(path)
        events = replay.detect(replay_rows, replay.precompute_style_ratios(replay_rows))
        if not rows or not events:
            continue
        segments = parse_segments(row.get("segments", ""))
        records = []
        for event_t, _, _ in events:
            window = [r for r in rows if event_t - 0.4 <= r["t"] <= event_t + 0.4]
            if len(window) < 6:
                continue
            records.append(
                {
                    "t": event_t,
                    "vector": np.asarray(window_vector(window), dtype=float),
                    "label": label_event(event_t, segments),
                }
            )
        if not records:
            continue
        records.sort(key=lambda item: item["t"])
        times = [item["t"] for item in records]
        vectors = []
        labels = []
        for index, item in enumerate(records):
            previous = times[index - 1] if index > 0 else item["t"]
            following = times[index + 1] if index + 1 < len(times) else item["t"]
            recent = times[max(0, index - 4):index + 1]
            gaps = np.diff(recent) if len(recent) > 1 else np.array([0.0])
            context = np.array(
                [
                    item["t"] - previous,
                    following - item["t"],
                    float(np.mean(gaps)),
                    float(np.std(gaps)),
                    index / max(1, len(times) - 1),
                    len(times),
                ],
                dtype=float,
            )
            vectors.append(np.concatenate([item["vector"], context]))
            labels.append(item["label"])
        sessions.append((row, np.asarray(vectors), np.asarray(labels)))

    print("sessions", len(sessions))
    all_scores = []
    all_labels = []
    count_errors = []
    session_rows = []
    for held_out in range(len(sessions)):
        train = [s for i, s in enumerate(sessions) if i != held_out]
        test = sessions[held_out]
        X_train = np.vstack([s[1] for s in train])
        y_train = np.concatenate([s[2] for s in train])
        if len(np.unique(y_train)) < 2:
            continue
        rf = RandomForestClassifier(
            n_estimators=300,
            max_depth=7,
            min_samples_leaf=3,
            class_weight="balanced_subsample",
            n_jobs=-1,
            random_state=42,
        )
        rf.fit(X_train, y_train)
        scores = rf.predict_proba(test[1])[:, 1]
        all_scores.extend(scores.tolist())
        all_labels.extend(test[2].tolist())
        predicted_count = int((scores >= 0.5).sum())
        error = abs(predicted_count - int(test[0]["actual_jumps"]))
        count_errors.append(error)
        pred = (scores >= 0.5).astype(int)
        session_rows.append({
            "group": test[0],
            "actual": int(test[0]["actual_jumps"]),
            "predicted": predicted_count,
            "error": error,
            "tpr": float(pred[test[2] == 1].mean()) if np.any(test[2] == 1) else None,
            "tnr": float((1 - pred[test[2] == 0]).mean()) if np.any(test[2] == 0) else None,
        })

    labels = np.asarray(all_labels)
    scores = np.asarray(all_scores)
    pred = (scores >= 0.5).astype(int)
    result = {
        "sessions": len(sessions),
        "accuracy": float(np.mean(pred == labels)),
        "tpr": float(pred[labels == 1].mean()),
        "tnr": float((1 - pred[labels == 0]).mean()),
        "auc": float(roc_auc_score(labels, scores)),
        "count_mae": float(statistics.mean(count_errors)),
        "count_max_error": int(max(count_errors)),
        "session_rows": sorted(session_rows, key=lambda row: row["error"], reverse=True),
    }
    print(json.dumps(result, indent=2))
    for threshold in (0.4, 0.5, 0.6):
        errors = []
        for held_out in range(len(sessions)):
            train = [s for i, s in enumerate(sessions) if i != held_out]
            test = sessions[held_out]
            X_train = np.vstack([s[1] for s in train])
            y_train = np.concatenate([s[2] for s in train])
            if len(np.unique(y_train)) < 2:
                continue
            rf = RandomForestClassifier(
                n_estimators=300, max_depth=7, min_samples_leaf=3,
                class_weight="balanced_subsample", n_jobs=-1, random_state=42,
            )
            rf.fit(X_train, y_train)
            scores = rf.predict_proba(test[1])[:, 1]
            errors.append(abs(int((scores >= threshold).sum()) - int(test[0]["actual_jumps"])))
        print(f"threshold={threshold} countMAE={statistics.mean(errors):.2f}")
    OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Saved {OUT}")


if __name__ == "__main__":
    main()
