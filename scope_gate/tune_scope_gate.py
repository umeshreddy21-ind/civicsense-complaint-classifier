"""Fit a scope-gate operating point from synthetic development examples only.

This script never opens the grouped civic holdout or its reports. The trained
category, department and urgency models are not changed.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from model import ComplaintClassifier


GATE_DIR = Path(__file__).resolve().parent


def load_jsonl(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows or any(row.get("synthetic") is not True for row in rows):
        raise ValueError(f"Every evaluation row must be explicitly labelled synthetic: {path.name}")
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError(f"Duplicate ids found in {path.name}")
    return rows


def gate_metrics(rows: list[dict], accepted: np.ndarray, diagnostics: list[dict], category_labels: tuple[str, ...]) -> dict:
    labels = [row["label"] for row in rows]
    support_indexes = [index for index, label in enumerate(labels) if label in category_labels]
    unsupported_indexes = [index for index, label in enumerate(labels) if label == "unsupported"]
    ambiguous_indexes = [index for index, label in enumerate(labels) if label == "ambiguous"]
    support_accept = int(accepted[support_indexes].sum()) if support_indexes else 0
    unsupported_reject = int((~accepted[unsupported_indexes]).sum()) if unsupported_indexes else 0
    ambiguous_reject = int((~accepted[ambiguous_indexes]).sum()) if ambiguous_indexes else 0
    tp = support_accept
    fn = len(support_indexes) - support_accept
    fp = len(unsupported_indexes) - unsupported_reject
    tn = unsupported_reject
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    by_category = {}
    for category in category_labels:
        indexes = [index for index, label in enumerate(labels) if label == category]
        if not indexes:
            continue
        accepted_indexes = [index for index in indexes if accepted[index]]
        correct = sum(diagnostics[index]["category"] == category for index in indexes)
        by_category[category] = {
            "support": len(indexes),
            "accepted": len(accepted_indexes),
            "false_rejections": len(indexes) - len(accepted_indexes),
            "category_prediction_correct": int(correct),
            "category_accuracy": correct / len(indexes),
        }
    return {
        "supported_count": len(support_indexes),
        "supported_accepted": support_accept,
        "supported_acceptance_rate": support_accept / len(support_indexes) if support_indexes else 0.0,
        "supported_false_rejections": fn,
        "unsupported_count": len(unsupported_indexes),
        "unsupported_rejected": unsupported_reject,
        "unsupported_rejection_rate": unsupported_reject / len(unsupported_indexes) if unsupported_indexes else 0.0,
        "unsupported_false_acceptances": fp,
        "ambiguous_count": len(ambiguous_indexes),
        "ambiguous_rejected": ambiguous_reject,
        "ambiguous_rejection_rate": ambiguous_reject / len(ambiguous_indexes) if ambiguous_indexes else 0.0,
        "clean_binary_precision": precision,
        "clean_binary_recall": recall,
        "clean_binary_f1": f1,
        "clean_binary_confusion_matrix": {"labels": ["supported", "unsupported"], "rows_actual_columns_predicted": [[tp, fn], [fp, tn]]},
        "per_category": by_category,
    }


def main() -> None:
    rows = load_jsonl(GATE_DIR / "development_validation.jsonl")
    classifier = ComplaintClassifier()
    if not classifier.ready:
        raise RuntimeError("The current CivicSense artifacts are not ready.")
    category_labels = tuple(classifier.category_labels)
    invalid_labels = sorted({row["label"] for row in rows} - set(category_labels) - {"unsupported", "ambiguous"})
    if invalid_labels:
        raise ValueError(f"Unsupported development labels: {invalid_labels}")

    diagnostics = [classifier.scope_diagnostics(row["text"]) for row in rows]
    features = np.asarray([item["features"] for item in diagnostics], dtype=float)
    explicit_unsupported = np.asarray([item["explicitly_unsupported"] for item in diagnostics], dtype=bool)
    labels = [row["label"] for row in rows]
    support_mask = np.asarray([label in category_labels for label in labels])
    unsupported_mask = np.asarray([label == "unsupported" for label in labels])
    ambiguous_mask = np.asarray([label == "ambiguous" for label in labels])
    legacy_thresholds = np.asarray(classifier.metadata["out_of_scope"]["minimum_values"], dtype=float)
    legacy_accepted = np.all(features >= legacy_thresholds, axis=1)

    candidates = []
    for similarity_minimum in np.arange(0.10, 0.351, 0.01):
        for supported_probability_minimum in np.arange(0.10, 0.951, 0.025):
            candidate_accepted = ~explicit_unsupported & ~(
                (features[:, 3] < similarity_minimum)
                & (features[:, 4] < supported_probability_minimum)
            )
            supported_acceptance = float(candidate_accepted[support_mask].mean())
            unsupported_rejection = float((~candidate_accepted[unsupported_mask]).mean())
            ambiguous_rejection = float((~candidate_accepted[ambiguous_mask]).mean())
            candidates.append((
                supported_acceptance >= 0.95,
                supported_acceptance,
                unsupported_rejection,
                ambiguous_rejection,
                -float(similarity_minimum),
                -float(supported_probability_minimum),
                float(similarity_minimum),
                float(supported_probability_minimum),
            ))
    feasible = [candidate for candidate in candidates if candidate[0]]
    selected = max(feasible or candidates)
    similarity_minimum, supported_probability_minimum = selected[-2:]
    selected_accepted = ~explicit_unsupported & ~(
        (features[:, 3] < similarity_minimum)
        & (features[:, 4] < supported_probability_minimum)
    )

    threshold_config = {
        "schema_version": 1,
        "method": "Reject only when both nearest-example similarity and scope-guard supported probability are below their selected floors.",
        "similarity_minimum": round(similarity_minimum, 4),
        "supported_probability_minimum": round(supported_probability_minimum, 4),
        "selected_from": "scope_gate/development_validation.jsonl",
        "synthetic_examples_only": True,
        "development_supported_acceptance_floor": 0.95,
        "not_a_reliability_claim": "Thresholds are exploratory and were selected on a small, manually authored synthetic development set.",
    }
    selected_accepted = ~explicit_unsupported & ~(
        (features[:, 3] < threshold_config["similarity_minimum"])
        & (features[:, 4] < threshold_config["supported_probability_minimum"])
    )
    report = {
        "dataset": "scope_gate/development_validation.jsonl",
        "synthetic_examples_only": True,
        "rows": len(rows),
        "thresholds_selected_on_this_dataset": True,
        "threshold_config": threshold_config,
        "legacy_similarity_only_metrics": gate_metrics(rows, legacy_accepted, diagnostics, category_labels),
        "dual_evidence_metrics": gate_metrics(rows, selected_accepted, diagnostics, category_labels),
        "feature_threshold_reason_counts": {
            "legacy_rejected_only_by_similarity": int((~legacy_accepted).sum()),
            "dual_gate_rejected_with_both_signals_below_floor": int((~selected_accepted).sum()),
        },
        "explicit_unsupported_intents_rejected": int(explicit_unsupported.sum()),
        "limitations": [
            "All examples are fictional and manually authored; results are not population estimates.",
            "The development set is small and is used to select these thresholds.",
            "The scope model uses thirty synthetic unsupported training examples; this remains a small, hand-authored sample.",
            "Ambiguous examples are reported separately and are not treated as clean supported or unsupported labels.",
            "The locked 123-row grouped civic holdout and its report are not opened by this script.",
        ],
    }
    (GATE_DIR / "selected_thresholds.json").write_text(json.dumps(threshold_config, indent=2) + "\n", encoding="utf-8")
    (GATE_DIR / "development_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
