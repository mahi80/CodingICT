"""TF-IDF + one-vs-rest logistic regression: the classic strong baseline for ICD coding."""

from __future__ import annotations

import pickle
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.multiclass import OneVsRestClassifier
from sklearn.preprocessing import MultiLabelBinarizer


class TfidfCoder:
    def __init__(self, labels: list[str]):
        self.labels = labels
        self.mlb = MultiLabelBinarizer(classes=labels)
        self.vec = TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True,
                                   token_pattern=r"[a-z]+(?:-[a-z]+)*|\d+(?:\.\d+)?[a-z]?")
        self.clf = OneVsRestClassifier(LogisticRegression(C=8.0, max_iter=2000), n_jobs=-1)

    @classmethod
    def fit(cls, texts: list[str], label_sets: list[list[str]], labels: list[str]) -> "TfidfCoder":
        self = cls(labels)
        Y = self.mlb.fit_transform([[l for l in ls if l in labels] for ls in label_sets])
        X = self.vec.fit_transform([t.lower() for t in texts])
        # Labels that never occur in training would break the per-label classifiers.
        self.active = Y.sum(0) > 0
        self.clf.fit(X, Y[:, self.active])
        return self

    def predict_proba(self, texts: list[str]) -> np.ndarray:
        X = self.vec.transform([t.lower() for t in texts])
        out = np.zeros((len(texts), len(self.labels)))
        out[:, self.active] = self.clf.predict_proba(X)
        return out

    def save(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        with (path / "tfidf.pkl").open("wb") as f:
            pickle.dump(self, f)

    @staticmethod
    def load(path: Path) -> "TfidfCoder":
        with (path / "tfidf.pkl").open("rb") as f:
            return pickle.load(f)
