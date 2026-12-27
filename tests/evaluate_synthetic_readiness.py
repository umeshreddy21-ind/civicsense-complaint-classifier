"""Evaluate only the manually authored, test-only readiness examples."""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "tests" / "fixtures" / "production_readiness_synthetic.jsonl"
LABELS = (
    "water_supply", "sanitation", "roads", "electricity", "street_lighting",
    "transport", "drainage", "certificates", "public_health", "welfare", "rejected",
)


def load_examples(path: Path = DATASET) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def evaluate(classifier, examples: list[dict]) -> dict:
    predictions = []
    by_group = defaultdict(list)
    confusion = {expected: {actual: 0 for actual in LABELS} for expected in LABELS}
    for example in examples:
        result = classifier.predict(example["text"])
        actual = result["category"]["value"] if result.get("accepted") else "rejected"
        expected = example["expected_label"]
        if actual not in LABELS or expected not in LABELS:
            raise ValueError(f"Unknown category label in synthetic example {example['id']}")
        row = {
            "id": example["id"],
            "group": example["group"],
            "expected": expected,
            "actual": actual,
            "accepted": bool(result.get("accepted")),
            "category_confidence": (
                result["category"]["confidence"] if result.get("accepted") else None
            ),
        }
        predictions.append(row)
        by_group[example["group"]].append(row)
        confusion[expected][actual] += 1

    def group_summary(rows):
        negatives = [row for row in rows if row["expected"] == "rejected"]
        supported = [row for row in rows if row["expected"] != "rejected"]
        return {
            "total": len(rows),
            "supported_expected": len(supported),
            "supported_correct_category": sum(row["actual"] == row["expected"] for row in supported),
            "supported_false_rejections": sum(row["actual"] == "rejected" for row in supported),
            "supported_wrong_category_accepts": sum(
                row["actual"] not in {"rejected", row["expected"]} for row in supported
            ),
            "unsupported_expected": len(negatives),
            "unsupported_false_accepts": sum(row["actual"] != "rejected" for row in negatives),
            "unsupported_correct_rejections": sum(row["actual"] == "rejected" for row in negatives),
        }

    supported = [row for row in predictions if row["expected"] != "rejected"]
    negatives = [row for row in predictions if row["expected"] == "rejected"]
    category_errors = [
        {"id": row["id"], "group": row["group"], "expected": row["expected"], "actual": row["actual"]}
        for row in predictions
        if row["expected"] != row["actual"]
    ]
    per_category = {}
    for category in LABELS[:-1]:
        rows = [row for row in supported if row["expected"] == category]
        per_category[category] = {
            "examples": len(rows),
            "correct_category": sum(row["actual"] == category for row in rows),
            "false_rejections": sum(row["actual"] == "rejected" for row in rows),
            "wrong_category_accepts": sum(row["actual"] not in {"rejected", category} for row in rows),
        }
    return {
        "scope": "New manually authored synthetic examples only; no training or holdout rows were read.",
        "example_count": len(predictions),
        "group_counts": {group: len(rows) for group, rows in sorted(by_group.items())},
        "groups": {group: group_summary(rows) for group, rows in sorted(by_group.items())},
        "supported": {
            "examples": len(supported),
            "correct_category": sum(row["actual"] == row["expected"] for row in supported),
            "false_rejections": sum(row["actual"] == "rejected" for row in supported),
            "wrong_category_accepts": sum(
                row["actual"] not in {"rejected", row["expected"]} for row in supported
            ),
            "by_category": per_category,
        },
        "negative_examples": {
            "examples": len(negatives),
            "false_accepts": sum(row["actual"] != "rejected" for row in negatives),
            "correct_rejections": sum(row["actual"] == "rejected" for row in negatives),
        },
        "category_confusion_matrix": confusion,
        "category_errors": category_errors,
        "predictions": predictions,
        "calibration": "No calibration metric was estimated from this synthetic sample.",
        "thresholds_changed": False,
        "models_modified": False,
        "locked_holdout_accessed": False,
        "limitations": [
            "All examples are synthetic and manually authored; this is not a representative real-user sample.",
            "The counts are descriptive only and do not establish real-world accuracy or reliable out-of-scope detection.",
            "The examples were not used for model selection, threshold tuning, training, or calibration.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-dir", type=Path, required=True, help="Assembled app directory containing the unchanged models")
    parser.add_argument("--output", type=Path, help="Optional JSON report path")
    args = parser.parse_args()
    app_dir = args.app_dir.resolve()
    if not (app_dir / "models" / "model_metadata.json").is_file():
        parser.error("--app-dir must point to the assembled CivicSense application")
    sys.path.insert(0, str(app_dir))
    from model import ComplaintClassifier

    classifier = ComplaintClassifier()
    if not classifier.ready:
        raise SystemExit("The assembled model artifacts did not load")
    report = evaluate(classifier, load_examples())
    rendered = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
