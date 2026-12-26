"""Train only the experimental scope guard on civic train rows and synthetic negatives.

The category, department and urgency artifacts are never touched. Only the
indices named ``train_indices`` in the existing split lock are used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import joblib
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion, Pipeline


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if not (ROOT / "preprocessing.py").is_file():
    bundled_app = ROOT / "app_bundle" / "CivicSense-Complaint-Classifier"
    if bundled_app.is_dir():
        sys.path.insert(0, str(bundled_app))

from preprocessing import normalize_complaint


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, default=ROOT / "data" / "processed")
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent / "scope_guard.joblib")
    parser.add_argument("--report", type=Path, default=Path(__file__).resolve().parent / "training_report.json")
    args = parser.parse_args()

    dataset_dir = args.dataset_dir.resolve()
    source = dataset_dir / "civicdex_english.csv"
    split_path = dataset_dir / "final_split_lock.json"
    if not source.is_file() or not split_path.is_file():
        raise FileNotFoundError("The locked English training data and split file are required.")
    split = json.loads(split_path.read_text(encoding="utf-8"))
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if digest != split.get("csv_sha256"):
        raise RuntimeError("The English dataset does not match its existing split lock.")

    # Read only training indices into the scope-model training set. The locked
    # validation and test indices are not used by this scope-guard fit.
    frame = pd.read_csv(source, dtype=str, keep_default_na=False).reset_index(drop=True)
    train = frame.iloc[split["train_indices"]].reset_index(drop=True)
    positive_texts = train["complaint_text_en"].astype(str).tolist()
    negative_path = Path(__file__).resolve().parent / "synthetic_training_negatives.jsonl"
    negative_rows = [json.loads(line) for line in negative_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not negative_rows or any(row.get("synthetic") is not True or row.get("label") != "unsupported" for row in negative_rows):
        raise ValueError("Scope training negatives must be explicitly labelled synthetic and unsupported.")
    negative_texts = [str(row["text"]) for row in negative_rows]

    scope_guard = Pipeline([
        ("features", FeatureUnion([
            ("word", TfidfVectorizer(preprocessor=normalize_complaint, ngram_range=(1, 2), min_df=1, sublinear_tf=True)),
            ("char", TfidfVectorizer(analyzer="char", preprocessor=normalize_complaint, ngram_range=(3, 5), min_df=1, sublinear_tf=True)),
        ], transformer_weights={"word": 1.0, "char": 0.5})),
        ("classifier", LogisticRegression(C=1.0, max_iter=3000, class_weight="balanced", random_state=42)),
    ]).fit(positive_texts + negative_texts, ["supported"] * len(positive_texts) + ["out_of_scope"] * len(negative_texts))

    args.output.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(scope_guard, args.output)
    report = {
        "scope_guard_training_rows": len(positive_texts) + len(negative_texts),
        "civic_train_rows": len(positive_texts),
        "synthetic_unsupported_training_rows": len(negative_texts),
        "synthetic_negative_ids": [row["id"] for row in negative_rows],
        "dataset_sha256_checked": digest,
        "uses_only_existing_civic_training_indices": True,
        "does_not_use_validation_rows": True,
        "does_not_use_locked_test_rows": True,
        "scope_model": "word and character TF-IDF plus class-balanced LogisticRegression",
        "limitation": "Thirty synthetic unsupported examples broaden training coverage but cannot establish general out-of-scope reliability.",
    }
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
