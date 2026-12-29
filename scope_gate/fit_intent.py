"""Run after assembly from repository root with python scope_gate/fit_intent.py."""
import json
from pathlib import Path
import sys

import numpy as np
from sklearn.linear_model import LogisticRegression

from intent import FEATURES, HERE, SubjectIndex, off_topic, rows


def fit(labels, describe):
    subjects = SubjectIndex(labels)
    train = list(rows("gate_fit.txt"))
    valid = [(r["label"], r["text"]) for r in map(json.loads,
             (HERE / "development_validation.jsonl").read_text(encoding="utf-8").splitlines())]
    valid.extend(rows("intent_validation.txt"))
    if set(t.casefold() for _, t in train) & set(t.casefold() for _, t in valid):
        raise ValueError("Overlapping fit and validation examples")

    def vector(text):
        d = describe(text)
        probs = np.array([d["probs"][k] for k in labels])
        x, matches = subjects.features(text, d["features"], probs)
        return x, matches, probs

    model = LogisticRegression(C=2, class_weight="balanced", max_iter=1000).fit(
        [vector(text)[0] for _, text in train], [key in labels for key, _ in train])
    features, matches, probs = map(np.asarray, zip(*(vector(text) for _, text in valid)))
    logits = model.decision_function(features)
    support = np.array([k in labels for k, _ in valid])
    eligible = np.array([not off_topic(t) for _, t in valid])
    best = None
    for weight in (.35, .55, .75, 1., 1.25):
        predicted = np.array(labels)[(matches + weight * probs).argmax(axis=1)]
        right = predicted == np.array([k for k, _ in valid])
        for floor in (.35, .45, .55, .65, .75):
            for threshold in np.arange(-2, 2.1, .25):
                accepted = eligible & (logits >= threshold) & (features[:, 5] >= floor)
                correct = int((accepted & right).sum())
                rejected = int((~support & ~accepted).sum())
                # Maximize balanced end-to-end performance. Break ties by
                # rejecting unrelated requests, then preferring central values.
                score = (correct/support.sum() + rejected/(~support).sum(), rejected,
                         -abs(threshold), -abs(floor-.55), -abs(weight-.55))
                if best is None or score > best:
                    best = score
                    config = dict(features=list(FEATURES), coefficients=model.coef_[0].round(8).tolist(),
                                  intercept=round(float(model.intercept_[0]), 8),
                                  threshold=float(threshold), subject_floor=floor, category_weight=weight,
                                  fit_rows=len(train), validation_rows=len(valid),
                                  validation_correct=correct, validation_rejected=rejected)
    return config


if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parent / "app_bundle" / "CivicSense-Complaint-Classifier"))
    from model import ComplaintClassifier

    classifier = ComplaintClassifier()

    def describe(t):
        d = classifier.scope_diagnostics(t)
        d["probs"] = dict(zip(classifier.category_labels, classifier.models["category"].predict_proba([t])[0]))
        return d

    result = fit(classifier.category_labels, describe)
    (HERE / "intent_config.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(result)
