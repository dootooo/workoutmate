#!/usr/bin/env python3
"""Offline nonlinear-classifier validation for Phase 2.

Compares the current logistic baseline with tree ensembles under the same
leave-one-session-out split. This is validation only; no Android model changes.
"""
import csv
import json
import pathlib
import statistics
import sys

import numpy as np
from sklearn.ensemble import ExtraTreesClassifier, RandomForestClassifier
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from phase2_offline_classifier import (  # noqa: E402
    FEATURE_NAMES,
    SESSION_DIR,
    build_windows,
    parse_segments,
)

MANIFEST = ROOT / "data" / "phase2_manifest.csv"
OUT = ROOT / "data" / "phase2_nonlinear_validation.json"


def collect():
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
        segments = parse_segments(row.get("segments", ""))
        X, y = build_windows(row["session_id"], path, segments)
        if len(X) == 0 or len(y) == 0:
            continue
        sessions.append((row["group"], np.asarray(X), np.asarray(y)))
    return sessions


def models():
    return {
        "logistic": None,  # handled separately by the existing baseline module
        "random_forest": RandomForestClassifier(
            n_estimators=300,
            max_depth=8,
            min_samples_leaf=4,
            class_weight="balanced_subsample",
            n_jobs=-1,
            random_state=42,
        ),
        "extra_trees": ExtraTreesClassifier(
            n_estimators=300,
            max_depth=10,
            min_samples_leaf=3,
            class_weight="balanced",
            n_jobs=-1,
            random_state=42,
        ),
        "hist_gradient": HistGradientBoostingClassifier(
            max_iter=250,
            learning_rate=0.06,
            max_leaf_nodes=15,
            min_samples_leaf=10,
            l2_regularization=0.1,
            random_state=42,
        ),
    }


def main():
    sessions = collect()
    print("usable positive/negative sessions:", len(sessions))
    results = {}
    for name, model in models().items():
        if name == "logistic":
            continue
        scores = []
        labels = []
        session_rows = []
        for held_out in range(len(sessions)):
            train = [s for i, s in enumerate(sessions) if i != held_out]
            test = sessions[held_out]
            X_train = np.vstack([s[1] for s in train])
            y_train = np.concatenate([s[2] for s in train])
            X_test, y_test = test[1], test[2]
            import copy
            candidate = copy.deepcopy(model)
            candidate.fit(X_train, y_train)
            prob = candidate.predict_proba(X_test)[:, 1]
            pred = (prob >= 0.5).astype(int)
            scores.extend(prob.tolist())
            labels.extend(y_test.tolist())
            session_rows.append(
                {
                    "group": test[0],
                    "n": int(len(y_test)),
                    "pos": int(y_test.sum()),
                    "acc": float((pred == y_test).mean()),
                    "tpr": float(pred[y_test == 1].mean()) if np.any(y_test == 1) else None,
                    "tnr": float((1 - pred[y_test == 0]).mean()) if np.any(y_test == 0) else None,
                }
            )
        auc = roc_auc_score(labels, scores) if len(set(labels)) > 1 else float("nan")
        pred_all = (np.asarray(scores) >= 0.5).astype(int)
        acc = float(np.mean(pred_all == np.asarray(labels)))
        results[name] = {"auc": auc, "accuracy": acc, "sessions": session_rows}
        print(f"{name}: AUC={auc:.3f} accuracy={acc:.3f}")

    # Print the most informative per-session comparison.
    for name, data in results.items():
        weak = sorted(
            data["sessions"],
            key=lambda r: (r["acc"], -abs((r["tpr"] or 0) - (r["tnr"] or 0))),
        )[:8]
        print(f"\n{name} weakest:")
        for r in weak:
            print(
                f"  {r['group']:8s} acc={r['acc']:.2f} "
                f"tpr={r['tpr'] if r['tpr'] is None else round(r['tpr'], 2)} "
                f"tnr={r['tnr'] if r['tnr'] is None else round(r['tnr'], 2)}"
            )

    OUT.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nSaved {OUT}")


if __name__ == "__main__":
    main()
