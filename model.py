"""Load calibrated CivicSense classifiers and apply the validation-fitted scope gate."""

from pathlib import Path
import re

import joblib
import numpy as np
from sklearn.metrics.pairwise import cosine_similarity

from scope_gate.intent import AMBIGUOUS, UNSUPPORTED, SubjectIndex, load_config


ROOT = Path(__file__).resolve().parent
MODEL_DIR = ROOT / "models"
TARGETS = ("category", "department", "urgency")


def rejection(message):
    return {"accepted": False, "status": "rejected", "message": message}


def _probability_for(classes, probabilities, label):
    matches = np.flatnonzero(np.asarray(classes) == label)
    if not len(matches):
        return 0.0
    return float(probabilities[int(matches[0])])


class ComplaintClassifier:
    def __init__(self, model_dir: Path = MODEL_DIR):
        self.model_dir = Path(model_dir)
        self.models = {}
        self.decision_models = {}
        for target in TARGETS:
            probability_path = self.model_dir / f"{target}_model.joblib"
            decision_path = self.model_dir / f"{target}_decision_model.joblib"
            if probability_path.exists():
                self.models[target] = joblib.load(probability_path)
            if decision_path.exists():
                self.decision_models[target] = joblib.load(decision_path)
        metadata_path = self.model_dir / "model_metadata.json"
        if metadata_path.exists():
            import json

            self.metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        else:
            self.metadata = {}
        self.intent_config = load_config()
        self.subjects = SubjectIndex(self.category_labels) if self.category_labels else None
        self.unsupported_intent_patterns = self._load_unsupported_intent_patterns()
        self.scope_guard = self._load("scope_guard.joblib")
        self.similarity_vectorizer = self._load("similarity_vectorizer.joblib")
        self.similarity_training_matrix = self._load("similarity_training_matrix.joblib")

    def _load(self, name):
        path = self.model_dir / name
        return joblib.load(path) if path.exists() else None

    def _load_unsupported_intent_patterns(self):
        """Load narrow, reviewed exclusions for explicit unsupported services."""
        import json

        path = ROOT / "scope_gate" / "unsupported_intents.json"
        if not path.exists():
            return ()
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))["patterns"]
            return tuple((str(row["name"]), re.compile(str(row["regex"]), re.IGNORECASE)) for row in rows)
        except (OSError, ValueError, TypeError, KeyError, re.error):
            return ()

    def explicit_unsupported_intent(self, text: str) -> str | None:
        normalized = " ".join((text or "").split())
        return next((name for name, pattern in self.unsupported_intent_patterns if pattern.search(normalized)), None)

    @property
    def ready(self) -> bool:
        return (
            all(target in self.models and target in self.decision_models for target in TARGETS)
            and self.subjects is not None
            and self.scope_guard is not None
            and self.similarity_vectorizer is not None
            and self.similarity_training_matrix is not None
            and bool(self.metadata.get("out_of_scope"))
            and bool(self.metadata.get("confidence_thresholds"))
        )

    @property
    def category_labels(self) -> tuple[str, ...]:
        """Return the trained category labels without changing model behavior."""
        model = self.models.get("category")
        if model is None or not hasattr(model, "classes_"):
            return ()
        return tuple(str(label) for label in model.classes_)

    def _scope_features(self, text, category, department, category_probs=None, department_probs=None):
        category_model = self.models["category"]
        department_model = self.models["department"]
        if category_probs is None:
            category_probs = category_model.predict_proba([text])[0]
        if department_probs is None:
            department_probs = department_model.predict_proba([text])[0]
        category_classes = np.asarray(category_model.classes_)
        department_classes = np.asarray(department_model.classes_)
        sorted_category = np.sort(category_probs)
        category_margin = float(sorted_category[-1] - sorted_category[-2]) if len(sorted_category) > 1 else 1.0

        category_confidence = _probability_for(category_classes, category_probs, category)
        department_confidence = _probability_for(department_classes, department_probs, department)
        complaint_vector = self.similarity_vectorizer.transform([text])
        similarity = float(cosine_similarity(complaint_vector, self.similarity_training_matrix).max())
        scope_classes = list(self.scope_guard.classes_)
        supported_probability = float(self.scope_guard.predict_proba([text])[0][scope_classes.index("supported")])
        return np.asarray([category_confidence, department_confidence, category_margin, similarity, supported_probability], dtype=float)

    def scope_diagnostics(self, text: str) -> dict:
        """Return prediction labels and scope scores for synthetic evaluation."""
        category = str(self.decision_models["category"].predict([text])[0])
        department = str(self.decision_models["department"].predict([text])[0])
        category_model = self.models["category"]
        category_probabilities = category_model.predict_proba([text])[0]
        category_classes = np.asarray(category_model.classes_)
        mapping = self.metadata.get("category_department_mapping", {})
        compatible_categories = [name for name, owner in mapping.items() if owner == department]
        if compatible_categories and category not in compatible_categories:
            compatible_indices = [
                int(np.flatnonzero(category_classes == name)[0])
                for name in compatible_categories
                if np.any(category_classes == name)
            ]
            if compatible_indices:
                category = str(category_classes[compatible_indices[int(category_probabilities[compatible_indices].argmax())]])
        scores = self._scope_features(text, category, department)
        return {
            "category": category,
            "department": department,
            "features": [float(value) for value in scores],
            "similarity": float(scores[3]),
            "supported_probability": float(scores[4]),
            "explicitly_unsupported": self.explicit_unsupported_intent(text) is not None,
        }

    def predict(self, text: str) -> dict:
        if not self.ready:
            missing = []
            if any(target not in self.models or target not in self.decision_models for target in TARGETS):
                missing.append("calibrated target model artifacts")
            if self.scope_guard is None:
                missing.append("scope guard")
            if self.similarity_vectorizer is None or self.similarity_training_matrix is None:
                missing.append("similarity artifacts")
            if not self.metadata:
                missing.append("model metadata")
            raise RuntimeError("Missing model artifact(s): " + ", ".join(missing))

        if self.explicit_unsupported_intent(text):
            return rejection(UNSUPPORTED)
        if len(text.split()) < 2:
            return rejection(AMBIGUOUS)

        predicted = {
            target: str(self.decision_models[target].predict([text])[0])
            for target in ("category", "department")
        }
        category_probs = self.models["category"].predict_proba([text])[0]
        department_probs = self.models["department"].predict_proba([text])[0]
        category_classes = np.asarray(self.models["category"].classes_)
        department_classes = np.asarray(self.models["department"].classes_)

        # Enforce the learned dataset routing map. Most categories map one-to-one
        # to departments; if a department owns multiple categories, select among
        # those using the calibrated category probabilities.
        mapping = self.metadata.get("category_department_mapping", {})
        by_department = {}
        for category_name, department_name in mapping.items():
            by_department.setdefault(department_name, []).append(category_name)
        compatible_categories = by_department.get(predicted["department"], [])
        if compatible_categories and predicted["category"] not in compatible_categories:
            compatible_indices = [
                int(np.flatnonzero(category_classes == label)[0])
                for label in compatible_categories
                if np.any(category_classes == label)
            ]
            if compatible_indices:
                predicted["category"] = str(category_classes[compatible_indices[int(category_probs[compatible_indices].argmax())]])

        scores = self._scope_features(text, predicted["category"], predicted["department"],
                                      category_probs, department_probs)
        category, reason = self.subjects.decide(text, scores, category_probs, self.intent_config)
        if reason:
            return rejection(reason)

        predicted["category"] = category
        predicted["department"] = mapping[category]
        predicted["urgency"] = str(self.decision_models["urgency"].predict([text])[0])
        urgency_probs = self.models["urgency"].predict_proba([text])[0]
        category_confidence = _probability_for(category_classes, category_probs, predicted["category"])
        department_confidence = _probability_for(department_classes, department_probs, predicted["department"])
        urgency_confidence = _probability_for(self.models["urgency"].classes_, urgency_probs, predicted["urgency"])

        def target_result(target, value, confidence_value):
            limits = self.metadata["confidence_thresholds"][target]
            level = (
                "High confidence" if confidence_value >= limits["moderate_to_high"] else
                "Moderate confidence" if confidence_value >= limits["low_to_moderate"] else
                "Low confidence"
            )
            return {"value": value, "confidence": confidence_value, "confidence_level": level}

        return {
            "accepted": True,
            "status": "accepted",
            "category": target_result("category", predicted["category"], category_confidence),
            "department": target_result("department", predicted["department"], department_confidence),
            "urgency": target_result("urgency", predicted["urgency"], urgency_confidence),
            "assessment": "The scope check combines the reported issue with model evidence. Percentages are the original models’ estimates for the suggested labels. Review suggestions before acting.",
        }
