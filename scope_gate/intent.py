"""Lightweight intent retrieval and validation-fitted scope scoring for CivicSense."""
from __future__ import annotations

import json
from pathlib import Path
import re

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer


HERE = Path(__file__).resolve().parent
UNSUPPORTED = "This issue does not fall under the supported civic service categories. Please submit a civic-related complaint."
AMBIGUOUS = "We could not confidently identify the civic issue. Please provide more specific details."
FEATURES = ("category", "department", "margin", "similarity", "scope", "civic_match",
            "private_match", "specificity", "agreement", "ambiguity")
# Parse the issue separately from a landmark. Retain the entire original sentence
# for the existing sentence classifiers and for comparison when context is weak.
LOCATION = re.compile(r"\b(?:outside|opposite|by the|in front of|near(?:by)?|beside|alongside|behind|next to|across from)\b")
EDUCATION = re.compile(r"\b(?:write (?:me )?(?:an? |the )?(?:essay|report|poem|story|article)|define|explain (?!why |the delay|what happened)|teach me|homework|school project|assignment|what (?:is|are) (?:an? |the )?(?:meaning|definition|causes|benefits|difference)|how (?:do|does) .{1,48} work\b)")
WORD = re.compile("[a-z]+")
# Remove function words rather than matching instructions such as 'repair it'.
SKIP = frozenset("a an the from at to is are has have had of in for on please my our their and it with its can could will been be this that no".split())


def rows(name):
    for line in (HERE / name).read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        label, *texts = line.split("|")
        for text in texts:
            yield label, text


def terms(text):
    return [w for w in WORD.findall(text.lower()) if w not in SKIP and len(w) <= 40]


def off_topic(text):
    return bool(EDUCATION.search(" ".join(text.lower().split())))


class SubjectIndex:
    """Retrieve labelled one-to-four word subjects, including spelling variants."""

    def __init__(self, labels):
        self.labels = tuple(labels)
        self.groups = self.labels + ("unsupported", "ambiguous")
        examples = list(rows("intent_training.txt"))
        self.vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)
        phrases = [" ".join(terms(t)) for _, t in examples]
        self.matrix = self.vectorizer.fit_transform(phrases).T.tocsr()
        self.classes = np.array([self.groups.index(k) for k, _ in examples])
        self.lengths = np.array([len(p.split()) for p in phrases])
        self.phrases = np.array(phrases)

        # A single omitted, transposed or inserted letter should not erase
        # a long subject. Only use a unique correction, never a short prefix.
        self.words = set(" ".join(phrases).split())
        self.variants = {}
        for word in self.words:
            if len(word) >= 5:
                for i in range(len(word)):
                    stem = word[:i] + word[i+1:]
                    self.variants.setdefault(stem, set()).add(word)

    def correct(self, word):
        if word in self.words or not 4 <= len(word) <= 24:
            return word
        choices = self.variants.get(word, set()).copy()
        for i in range(len(word)):
            shortened = word[:i] + word[i+1:]
            if shortened in self.words and len(shortened) >= 5:
                choices.add(shortened)
            if i:
                swapped = word[:i-1] + word[i] + word[i-1] + word[i+1:]
                if swapped in self.words:
                    choices.add(swapped)
        return next(iter(choices)) if len(choices) == 1 else word

    def matches(self, text):
        # Damp location evidence only when there is a subject before it.
        text = text.lower()
        # Leading place clauses (e.g. "Near the mall, ...") precede the subject.
        if LOCATION.match(text) and "," in text:
            text = text.split(",", 1)[1]
        parts = LOCATION.split(text, maxsplit=1)
        front = [self.correct(w) for w in terms(parts[0])]
        spans = {}
        segments = [(front, 1.)]
        if len(parts) == 2:
            segments.append(([self.correct(w) for w in terms(parts[1])], .32 if front else 1.))
        for segment, weight in segments:
            for n in range(1, 5):
                for i in range(len(segment) - n + 1):
                    span = " ".join(segment[i:i+n])
                    spans.setdefault(span, weight)
        values = np.zeros(len(self.groups))
        if not spans:
            return values
        keys = np.array(list(spans))
        sim = (self.vectorizer.transform(keys) @ self.matrix).tocoo()
        # Length agreement avoids matching "street" to "street lighting".
        nwords = np.array([len(k.split()) for k in keys])
        keep = nwords[sim.row] == self.lengths[sim.col]
        i, j = sim.row[keep], sim.col[keep]
        exact = keys[i] == self.phrases[j]
        scores = np.where(exact, 1., .87 * sim.data[keep] ** 2)
        # A shared generic token alone must not match a multiword phrase.
        scores *= np.where((nwords[i] > 1) & ~exact, .38, 1.)
        scores *= np.array(list(spans.values()))[i] * (1 + .16 * (nwords[i] - 1))
        np.maximum.at(values, self.classes[j], scores)
        return values

    def features(self, text, evidence, probabilities):
        scores = self.matches(text)
        civic, private, vague = scores[:-2], scores[-2], scores[-1]
        # A competing road or device mention can be a landmark. Prefer the
        # original calibrated category when the retrieved subjects tie.
        best = int((civic + .12 * probabilities).argmax())
        strength = civic[best]
        return np.r_[evidence, strength, private, strength - private,
                     probabilities[best] * strength, vague], civic

    def decide(self, text, evidence, probabilities, config):
        features, civic = self.features(text, evidence, probabilities)
        logit = np.dot(features, config["coefficients"]) + config["intercept"]
        if not np.isfinite(logit):
            return None, AMBIGUOUS
        if off_topic(text):
            return None, UNSUPPORTED
        if logit < config["threshold"] or features[5] < config["subject_floor"]:
            return None, UNSUPPORTED if features[6] >= config["subject_floor"] else AMBIGUOUS
        label = self.labels[int((civic + config["category_weight"] * probabilities).argmax())]
        return label, None


def load_config():
    config = json.loads((HERE / "intent_config.json").read_text(encoding="utf-8"))
    if config["features"] != list(FEATURES) or len(config["coefficients"]) != len(FEATURES):
        raise ValueError("Intent feature mismatch")
    numeric = [*config["coefficients"], config["intercept"], config["threshold"],
               config["subject_floor"], config["category_weight"]]
    if not all(isinstance(v, (float, int)) and np.isfinite(v) for v in numeric):
        raise ValueError("Invalid intent parameters")
    return config
