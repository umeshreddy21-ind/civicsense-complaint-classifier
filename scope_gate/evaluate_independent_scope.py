"""Score frozen scope thresholds on independent synthetic examples.

This is report-only: it never writes thresholds or touches the locked grouped
civic holdout or any of its reports.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from model import ComplaintClassifier
from tune_scope_gate import gate_metrics, load_jsonl


GATE_DIR = Path(__file__).resolve().parent


def main() -> None:
    rows = load_jsonl(GATE_DIR / "independent_evaluation.jsonl")
    classifier = ComplaintClassifier()
    if not classifier.ready:
        raise RuntimeError("Freeze development-selected scope thresholds before independent evaluation.")
    category_labels = tuple(classifier.category_labels)
    diagnostics = [classifier.scope_diagnostics(row["text"]) for row in rows]
    features = np.asarray([item["features"] for item in diagnostics], dtype=float)
    labels = [row["label"] for row in rows]
    old_thresholds = np.asarray(classifier.metadata["out_of_scope"]["minimum_values"], dtype=float)
    legacy_accepted = np.all(features >= old_thresholds, axis=1)
    results = [classifier.predict(row["text"]) for row in rows]
    proposed_accepted = np.asarray([p["accepted"] for p in results], dtype=bool)
    current = [dict(d, category=p.get("category", {}).get("value"),
                    department=p.get("department", {}).get("value"))
               for d, p in zip(diagnostics, results)]

    detailed = []
    for row, prediction, accepted in zip(rows, current, proposed_accepted):
        detailed.append({
            "id": row["id"],
            "expected": row["label"],
            "predicted_category": prediction["category"],
            "department": prediction["department"],
            "accepted": bool(accepted),
            "expected_category_matches": prediction["category"] == row["label"] if row["label"] in category_labels else None,
            "similarity": prediction["similarity"],
            "scope_guard_supported_probability": prediction["supported_probability"],
            "explicit_unsupported_intent_rule": prediction["explicitly_unsupported"],
        })
    report = {
        "dataset": "scope_gate/independent_evaluation.jsonl",
        "synthetic_examples_only": True,
        "rows": len(rows),
        "thresholds_were_frozen_before_this_evaluation": True,
        "thresholds": classifier.intent_config,
        "legacy_similarity_only_metrics": gate_metrics(rows, legacy_accepted, diagnostics, category_labels),
        "intent_metrics": gate_metrics(rows, proposed_accepted, current, category_labels),
        "examples": detailed,
        "limitations": [
            "The 70 examples are fictional and manually authored; they are not a representative civic-service benchmark.",
            "The synthetic unsupported sample is still small and cannot establish general out-of-scope reliability.",
            "The scope classifier was trained on thirty synthetic unsupported examples; these 70 independent examples were not used to train or tune it.",
            "Original category probabilities are combined with retrieved subjects for the final category.",
            "The locked 123-row grouped civic holdout and its report are not opened by this script.",
        ],
    }
    (GATE_DIR / "intent_independent_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
