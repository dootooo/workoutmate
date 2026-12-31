#!/usr/bin/env python3
"""Phase 2 ensemble validation, still offline only."""
import copy
import csv
import json
import pathlib
import sys

import numpy as np
from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import roc_auc_score

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from phase2_offline_classifier import (  # noqa: E402
    SESSION_DIR, build_windows, parse_segments, train_logistic, predict,
)

MANIFEST = ROOT / "data" / "phase2_manifest.csv"
OUT = ROOT / "data" / "phase2_ensemble_validation.json"
WINDOWS_OUT = ROOT / "data" / "phase2_ensemble_windows.csv"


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
        X, y = build_windows(row["session_id"], path, parse_segments(row.get("segments", "")))
        if len(X):
            sessions.append((row["group"], np.asarray(X), np.asarray(y)))
    return sessions


def make_models():
    return {
        "rf": RandomForestClassifier(
            n_estimators=300, max_depth=8, min_samples_leaf=4,
            class_weight="balanced_subsample", n_jobs=-1, random_state=42,
        ),
        "et": ExtraTreesClassifier(
            n_estimators=300, max_depth=10, min_samples_leaf=3,
            class_weight="balanced", n_jobs=-1, random_state=42,
        ),
        "hgb": HistGradientBoostingClassifier(
            max_iter=250, learning_rate=0.06, max_leaf_nodes=15,
            min_samples_leaf=10, l2_regularization=0.1, random_state=42,
        ),
    }


def main():
    sessions = collect()
    print("sessions", len(sessions))
    results = {
        "rf_et_hgb": [], "rf_et_hgb_logistic": [], "sessions": [],
    }
    window_rows = []
    all_probs = {name: [] for name in results if name != "sessions"}
    all_labels = []
    for held_out in range(len(sessions)):
        train = [s for i, s in enumerate(sessions) if i != held_out]
        test = sessions[held_out]
        X_train = np.vstack([s[1] for s in train])
        y_train = np.concatenate([s[2] for s in train])
        X_test, y_test = test[1], test[2]

        base = make_models()
        probs = {}
        for name, model in base.items():
            fitted = copy.deepcopy(model)
            fitted.fit(X_train, y_train)
            probs[name] = fitted.predict_proba(X_test)[:, 1]

        # Logistic baseline on standardized features.
        mean = X_train.mean(axis=0)
        std = X_train.std(axis=0)
        std[std < 1e-6] = 1.0
        pos = max(1, int(y_train.sum()))
        neg = max(1, len(y_train) - pos)
        weights = np.where(y_train == 1, neg / pos, 1.0)
        w, b = train_logistic((X_train - mean) / std, y_train, weights)
        probs["logistic"] = predict((X_test - mean) / std, w, b)

        variants = {
            "rf_et_hgb": (probs["rf"] + probs["et"] + probs["hgb"]) / 3.0,
            "rf_et_hgb_logistic": (
                0.30 * probs["rf"] + 0.30 * probs["et"] +
                0.25 * probs["hgb"] + 0.15 * probs["logistic"]
            ),
        }
        for name, prob in variants.items():
            all_probs[name].extend(prob.tolist())
            pred = (prob >= 0.5).astype(int)
            all_probs[name].append(None)  # placeholder removed below
            all_probs[name].pop()
        all_labels.extend(y_test.tolist())

        row = {
            "group": test[0],
            "n": int(len(y_test)),
            "pos": int(y_test.sum()),
        }
        for name, prob in variants.items():
            pred = (prob >= 0.5).astype(int)
            row[name] = {
                "acc": float((pred == y_test).mean()),
                "tpr": float(pred[y_test == 1].mean()) if np.any(y_test == 1) else None,
                "tnr": float((1 - pred[y_test == 0]).mean()) if np.any(y_test == 0) else None,
            }
        results["sessions"].append(row)

        if test[0] in {"hard1", "7", "neg09", "neg11"}:
            for i in range(len(y_test)):
                window_rows.append({
                    "group": test[0],
                    "label": int(y_test[i]),
                    "ensemble": float(variants["rf_et_hgb"][i]),
                    "ensemble_logistic": float(variants["rf_et_hgb_logistic"][i]),
                    "rf": float(probs["rf"][i]),
                    "et": float(probs["et"][i]),
                    "hgb": float(probs["hgb"][i]),
                    "logistic": float(probs["logistic"][i]),
                })

    for name in all_probs:
        probs = np.asarray(all_probs[name])
        labels = np.asarray(all_labels)
        auc = roc_auc_score(labels, probs)
        acc = float(((probs >= 0.5).astype(int) == labels).mean())
        results[name] = {"accuracy": acc, "auc": float(auc)}
        print(f"{name}: acc={acc:.3f} AUC={auc:.3f}")

    weak = sorted(results["sessions"], key=lambda r: r["rf_et_hgb"]["acc"])[:8]
    print("\nweakest sessions (rf_et_hgb):")
    for row in weak:
        print(f"  {row['group']:8s} acc={row['rf_et_hgb']['acc']:.2f} "
              f"tpr={row['rf_et_hgb']['tpr']} tnr={row['rf_et_hgb']['tnr']}")

    OUT.write_text(json.dumps(results, indent=2), encoding="utf-8")
    with WINDOWS_OUT.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(window_rows[0].keys()))
        writer.writeheader()
        writer.writerows(window_rows)
    print(f"\nSaved {OUT} and {WINDOWS_OUT}")


if __name__ == "__main__":
    main()
