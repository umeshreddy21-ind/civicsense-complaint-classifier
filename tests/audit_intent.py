"""Fixed, synthetic, evaluation-only comparison against the released 2834035 decision."""
import csv
import json
from pathlib import Path
import re
import sys
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "app_bundle" / "CivicSense-Complaint-Classifier"
sys.path.insert(0, str(BUNDLE))

from model import ComplaintClassifier
from scope_gate.intent import rows as examples
from sklearn.metrics import classification_report, confusion_matrix


def normalized(t):
    return " ".join(re.findall("[a-z0-9]+", t.lower()))


def fixtures():
    path = ROOT / "tests/fixtures/intent_audit.tsv"
    with path.open(encoding="utf-8", newline="") as file:
        cases = list(csv.DictReader(file, delimiter="\t"))
    blocked = set()
    for name in ("intent_training.txt", "gate_fit.txt", "intent_validation.txt"):
        blocked.update(normalized(t) for _, t in examples(name))
    for name in ("development_validation.jsonl", "synthetic_training_negatives.jsonl", "independent_evaluation.jsonl"):
        blocked.update(normalized(json.loads(line)["text"]) for line in
                       (ROOT / "scope_gate" / name).read_text(encoding="utf-8").splitlines())
    blocked.update(normalized(json.loads(line)["text"]) for line in
                   (ROOT / "tests/fixtures/production_readiness_synthetic.jsonl").read_text(encoding="utf-8").splitlines())
    texts = {normalized(case["text"]) for case in cases}
    assert len(texts) == len(cases) == 525 and not texts & blocked, sorted(texts & blocked)
    assert set(Counter(case["group"] for case in cases).values()) == {25}
    return cases


def summarize(truth, predicted, labels, groups):
    accepted = [p != "rejected" for p in predicted]
    positive = [t != "rejected" for t in truth]
    correct = sum(t == p and t != "rejected" for t, p in zip(truth, predicted))
    tp = sum(s and a for s, a in zip(positive, accepted))
    fp = sum(not s and a for s, a in zip(positive, accepted))
    fn = sum(positive) - tp
    tn = len(truth) - tp - fp - fn
    precision = tp / max(1, tp + fp)
    recall = tp / (tp + fn)
    report = classification_report(truth, predicted, labels=labels, output_dict=True, zero_division=0)
    return {
        "correct_categories": correct, "category_accuracy": correct / (tp + fn),
        "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "scope_precision": precision, "scope_recall": recall,
        "scope_f1": 2 * tp / (2 * tp + fp + fn), "false_acceptance": fp / (fp + tn),
        "false_rejection": fn / (fn + tp), "rejection_rate": tn / (tn + fp),
        "per_group_correct": dict(Counter(g for g, t, p in zip(groups, truth, predicted) if p == t)),
        "labels": labels, "matrix_actual_rows_predicted_columns": confusion_matrix(truth, predicted, labels=labels).tolist(),
        "classification_report": report,
    }


def main():
    model = ComplaintClassifier()
    cases = fixtures()
    labels = list(model.category_labels)
    assert len(labels) == 10 and set(labels) <= {case["group"] for case in cases}
    counts = {"before": [], "after": []}
    groups, truth = [], []
    thresholds = json.loads((ROOT / "scope_gate/selected_thresholds.json").read_text(encoding="utf-8"))
    for case in cases:
        group, text = case["group"], case["text"]
        d = model.scope_diagnostics(text)
        # Original decision models, department reconciliation, passport check
        # and OR gate. No private training corpus or holdout is opened here.
        old = not d["explicitly_unsupported"] and (
            d["similarity"] >= thresholds["similarity_minimum"] or
            d["supported_probability"] >= thresholds["supported_probability_minimum"])
        out = model.predict(text)
        counts["before"].append(d["category"] if old else "rejected")
        counts["after"].append(out["category"]["value"] if out["accepted"] else "rejected")
        truth.append(group if group in labels else "rejected")
        groups.append(group)
    summary = {"sample": "500 synthetic supported and unsupported cases plus 25 ambiguous controls",
               "baseline": "28340352872380c094e3d56318c0337e7afb3bee"}
    indices = [i for i, g in enumerate(groups) if g != "ambiguous"]
    assert len(indices) == 500 and truth.count("rejected") == 275
    for version, outcomes in counts.items():
        scores = summarize([truth[i] for i in indices], [outcomes[i] for i in indices],
                           labels + ["rejected"], [groups[i] for i in indices])
        scores["ambiguous_withheld_of_25"] = sum(p == "rejected" for p, g in zip(outcomes, groups) if g == "ambiguous")
        summary[version] = scores
        print(version, {k: round(v, 4) for k, v in scores.items() if isinstance(v, (float, int))})
    output = ROOT / "tests/reports/intent_audit.json"
    output.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
