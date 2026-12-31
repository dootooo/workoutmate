#!/usr/bin/env python3
"""Validate Phase 2 on candidate events produced by the production detector.

Window-level labels are coarse; this script asks a more relevant question:
"Given the candidates the live counter emits, can a classifier decide whether
each one is a real jump?" Evaluation is leave-one-session-out.
"""
import csv
import json
import pathlib
import sys

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import roc_auc_score

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from phase2_offline_classifier import (  # noqa: E402
    SESSION_DIR, frame_features, load_frames, parse_segments, window_vector,
    train_logistic, predict,
)
import phase2_style_counter_replay as replay  # noqa: E402

MANIFEST = ROOT / "data" / "phase2_manifest.csv"
OUT = ROOT / "data" / "candidate_event_validation.json"
CSV_OUT = ROOT / "data" / "candidate_event_validation.csv"


def load_session(path):
    frames = load_frames(path)
    rows = []
    for frame in frames:
        item = frame_features(frame)
        if item is not None:
            rows.append(item)
    if not rows:
        return [], []
    t0 = rows[0]["t"]
    for row in rows:
        row["t"] -= t0
    replay_rows = replay.load_rows(path)
    events = replay.detect(replay_rows, replay.precompute_style_ratios(replay_rows))
    return rows, events


def event_vector(rows, event_t):
    window = [r for r in rows if event_t - 0.4 <= r["t"] <= event_t + 0.4]
    if len(window) < 6:
        return None
    return np.asarray(window_vector(window), dtype=float)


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
        rows, events = load_session(path)
        if not rows or not events:
            continue
        segments = parse_segments(row.get("segments", ""))
        X = []
        y = []
        for t, _, _ in events:
            vector = event_vector(rows, t)
            if vector is None:
                continue
            X.append(vector)
            y.append(label_event(t, segments))
        if X:
            sessions.append((row["group"], np.asarray(X), np.asarray(y)))

    print("sessions", len(sessions))
    results = {"logistic": [], "random_forest": [], "sessions": []}
    all_scores = {"logistic": [], "random_forest": []}
    all_labels = []
    for held_out in range(len(sessions)):
        train = [s for i, s in enumerate(sessions) if i != held_out]
        test = sessions[held_out]
        X_train = np.vstack([s[1] for s in train])
        y_train = np.concatenate([s[2] for s in train])
        X_test, y_test = test[1], test[2]
        if len(np.unique(y_train)) < 2:
            continue

        mean = X_train.mean(axis=0)
        std = X_train.std(axis=0)
        std[std < 1e-6] = 1.0
        pos = max(1, int(y_train.sum()))
        neg = max(1, len(y_train) - pos)
        w, b = train_logistic((X_train - mean) / std, y_train, np.where(y_train == 1, neg / pos, 1.0))
        logistic_scores = predict((X_test - mean) / std, w, b)

        rf = RandomForestClassifier(
            n_estimators=300, max_depth=7, min_samples_leaf=3,
            class_weight="balanced_subsample", n_jobs=-1, random_state=42,
        )
        rf.fit(X_train, y_train)
        rf_scores = rf.predict_proba(X_test)[:, 1]

        row = {"group": test[0], "events": int(len(y_test)), "jumps": int(y_test.sum())}
        for name, score in (("logistic", logistic_scores), ("random_forest", rf_scores)):
            pred = (score >= 0.5).astype(int)
            row[name] = {
                "acc": float((pred == y_test).mean()),
                "tpr": float(pred[y_test == 1].mean()) if np.any(y_test == 1) else None,
                "tnr": float((1 - pred[y_test == 0]).mean()) if np.any(y_test == 0) else None,
            }
            all_scores[name].extend(score.tolist())
        all_labels.extend(y_test.tolist())
        results["sessions"].append(row)

    for name in all_scores:
        labels = np.asarray(all_labels)
        scores = np.asarray(all_scores[name])
        pred = (scores >= 0.5).astype(int)
        results[name] = {
            "accuracy": float((pred == labels).mean()),
            "tpr": float(pred[labels == 1].mean()),
            "tnr": float((1 - pred[labels == 0]).mean()),
            "auc": float(roc_auc_score(labels, scores)),
        }
        print(
            f"{name}: acc={results[name]['accuracy']:.3f} "
            f"tpr={results[name]['tpr']:.3f} tnr={results[name]['tnr']:.3f} "
            f"auc={results[name]['auc']:.3f}"
        )

    OUT.write_text(json.dumps(results, indent=2), encoding="utf-8")
    with CSV_OUT.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["group", "events", "jumps"])
        writer.writeheader()
        for row in results["sessions"]:
            writer.writerow({"group": row["group"], "events": row["events"], "jumps": row["jumps"]})
    print(f"Saved {OUT} and {CSV_OUT}")


if __name__ == "__main__":
    main()
