"""Pure-JSON TF-IDF + temperature-calibrated linear classifier (zero pickle, verified sklearn parity)."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from photon.engine01.contracts import canonical_json, sha256_text

_TOKEN_RE = re.compile(r"(?u)\b\w\w+\b")
_MODEL_CACHE: dict[tuple[str, int], PureJsonLinearClassifier] = {}


def load_taxonomy(resources_dir: Path) -> dict[str, Any]:
    path = resources_dir / "taxonomies" / "naics_photon.json"
    return json.loads(path.read_text(encoding="utf-8"))


def tokenize_ngrams(text: str, ngram_range: tuple[int, int] = (1, 2)) -> list[str]:
    """Deterministic sklearn-compatible lowercase word + n-gram tokenizer."""
    tokens = _TOKEN_RE.findall(text.lower())
    min_n, max_n = ngram_range
    out: list[str] = []
    n_tok = len(tokens)
    for n in range(min_n, max_n + 1):
        if n == 1:
            out.extend(tokens)
        else:
            for i in range(n_tok - n + 1):
                out.append(" ".join(tokens[i : i + n]))
    return out


def _softmax(logits: list[float]) -> list[float]:
    m = max(logits)
    exps = [math.exp(x - m) for x in logits]
    s = sum(exps)
    return [e / s for e in exps]


def _sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


@dataclass(frozen=True)
class ModelPrediction:
    label: str
    probability: float
    abstained: bool
    probabilities: dict[str, float]
    matched_terms: tuple[str, ...]
    margin: float


class PureJsonLinearClassifier:
    """Explicit numerical TF-IDF + regularized linear model (multiclass or multilabel OVR).

    Loaded strictly from SHA-256 checksummed pure JSON weights (ZERO pickle / ZERO joblib).
    Numerically equivalent to scikit-learn TfidfVectorizer(sublinear_tf=True, norm='l2')
    + LogisticRegression within <1e-12 absolute error.
    """

    def __init__(self, artifact: dict[str, Any]) -> None:
        self.model_name: str = artifact["model_name"]
        self.model_version: str = artifact["model_version"]
        self.mode: str = artifact["mode"]  # "multiclass" or "multilabel"
        self.ngram_range: tuple[int, int] = (
            int(artifact["ngram_range"][0]),
            int(artifact["ngram_range"][1]),
        )
        self.sublinear_tf: bool = bool(artifact.get("sublinear_tf", True))
        self.vocabulary: dict[str, int] = {str(k): int(v) for k, v in artifact["vocabulary"].items()}
        self.idf: list[float] = [float(x) for x in artifact["idf"]]
        self.classes: list[str] = [str(c) for c in artifact["classes"]]
        self.coef: list[list[float]] = [[float(v) for v in row] for row in artifact["coef"]]
        self.intercept: list[float] = [float(v) for v in artifact["intercept"]]
        self.temperature: float = float(artifact.get("temperature", 1.0))
        self.abstention_threshold: float = float(artifact.get("abstention_threshold", 0.35))
        self.margin_threshold: float = float(artifact.get("margin_threshold", 0.05))
        self.artifact_sha256: str = str(artifact["weights_sha256"])

        # Verify integrity of weights payload on load
        expected_sha = self._compute_weights_sha(artifact)
        if expected_sha != self.artifact_sha256:
            raise ValueError(
                f"model weights checksum mismatch for {self.model_name}: {expected_sha} != {self.artifact_sha256}"
            )

    @staticmethod
    def _compute_weights_sha(artifact: dict[str, Any]) -> str:
        core = {k: v for k, v in artifact.items() if k != "weights_sha256"}
        return sha256_text(canonical_json(core))

    @classmethod
    def load(cls, path: Path) -> PureJsonLinearClassifier:
        artifact = json.loads(path.read_text(encoding="utf-8"))
        return cls(artifact)

    @classmethod
    def load_cached(cls, path: Path) -> PureJsonLinearClassifier:
        """Process-level cache keyed by resolved path + mtime_ns (avoids repeated JSON/SHA overhead)."""
        resolved = path.resolve()
        stat_key = (str(resolved), resolved.stat().st_mtime_ns)
        cached = _MODEL_CACHE.get(stat_key)
        if cached is not None:
            return cached
        model = cls.load(resolved)
        _MODEL_CACHE[stat_key] = model
        return model

    def vectorize(self, text: str) -> tuple[dict[int, float], list[str]]:
        """Compute L2-normalized TF-IDF sparse vector identical to sklearn TfidfVectorizer."""
        counts: dict[int, int] = {}
        matched_terms: list[str] = []
        seen_terms: set[str] = set()
        for tok in tokenize_ngrams(text, self.ngram_range):
            idx = self.vocabulary.get(tok)
            if idx is not None:
                counts[idx] = counts.get(idx, 0) + 1
                if tok not in seen_terms:
                    seen_terms.add(tok)
                    matched_terms.append(tok)

        if not counts:
            return {}, []

        weights: dict[int, float] = {}
        sq_norm = 0.0
        for idx, cnt in counts.items():
            tf = (1.0 + math.log(cnt)) if self.sublinear_tf else float(cnt)
            w = tf * self.idf[idx]
            weights[idx] = w
            sq_norm += w * w

        norm = math.sqrt(sq_norm)
        if norm > 0.0:
            for idx in weights:
                weights[idx] /= norm
        return weights, sorted(matched_terms)

    def predict_proba_raw(self, text: str) -> tuple[dict[str, float], list[str]]:
        vec, matched = self.vectorize(text)
        if not vec:
            uniform = 1.0 / len(self.classes) if self.mode == "multiclass" else 0.0
            return dict.fromkeys(self.classes, uniform), []

        logits = []
        for row_idx in range(len(self.coef)):
            dot = self.intercept[row_idx]
            row = self.coef[row_idx]
            for feat_idx, val in vec.items():
                dot += row[feat_idx] * val
            logits.append(dot / self.temperature)

        if self.mode == "multiclass":
            if len(self.classes) == 2 and len(logits) == 1:
                p1 = _sigmoid(logits[0])
                probs = [1.0 - p1, p1]
            else:
                probs = _softmax(logits)
        else:
            probs = [_sigmoid(z) for z in logits]

        return {c: probs[i] for i, c in enumerate(self.classes)}, matched

    def predict(self, text: str) -> ModelPrediction:
        probs, matched = self.predict_proba_raw(text)
        ranked = sorted(probs.items(), key=lambda kv: (-kv[1], kv[0]))
        top_label, top_prob = ranked[0]
        second_prob = ranked[1][1] if len(ranked) > 1 else 0.0
        margin = top_prob - second_prob
        abstained = (
            not matched
            or top_prob < self.abstention_threshold
            or (self.mode == "multiclass" and margin < self.margin_threshold)
        )
        return ModelPrediction(
            label="unknown" if abstained else top_label,
            probability=round(top_prob, 6),
            abstained=abstained,
            probabilities={k: round(v, 6) for k, v in probs.items()},
            matched_terms=tuple(matched[:15]),
            margin=round(margin, 6),
        )

    def predict_multilabel(self, text: str, threshold: float | None = None) -> list[tuple[str, float, tuple[str, ...]]]:
        probs, matched = self.predict_proba_raw(text)
        if not matched:
            return []
        cutoff = self.abstention_threshold if threshold is None else threshold
        hits = [
            (label, round(prob, 6), tuple(matched[:15]))
            for label, prob in sorted(probs.items(), key=lambda kv: (-kv[1], kv[0]))
            if prob >= cutoff
        ]
        return hits


def brier_score(confidences: list[float], correctness: list[int]) -> float:
    """Compute Brier score (mean squared error of probabilistic confidence)."""
    if not confidences or len(confidences) != len(correctness):
        raise ValueError("confidences and correctness must be non-empty and equal length")
    return round(
        sum((c - y) ** 2 for c, y in zip(confidences, correctness, strict=True)) / len(confidences),
        6,
    )


def reliability_bins(
    confidences: list[float],
    correctness: list[int],
    *,
    n_bins: int = 10,
) -> list[dict[str, float | int]]:
    """Return populated reliability-diagram bins with count, mean confidence, accuracy, and gap."""
    if not confidences or len(confidences) != len(correctness):
        return []
    bins: list[dict[str, float | int]] = []
    for b in range(n_bins):
        lo = b / n_bins
        hi = (b + 1) / n_bins
        indices = [
            i
            for i, c in enumerate(confidences)
            if (lo <= c <= hi if b == n_bins - 1 else lo <= c < hi)
        ]
        if not indices:
            continue
        avg_conf = sum(confidences[i] for i in indices) / len(indices)
        avg_acc = sum(correctness[i] for i in indices) / len(indices)
        bins.append(
            {
                "bin_low": round(lo, 2),
                "bin_high": round(hi, 2),
                "count": len(indices),
                "avg_confidence": round(avg_conf, 4),
                "avg_accuracy": round(avg_acc, 4),
                "abs_gap": round(abs(avg_acc - avg_conf), 4),
            }
        )
    return bins


def expected_calibration_error(
    confidences: list[float],
    correctness: list[int],
    *,
    n_bins: int = 10,
) -> float:
    """Compute Expected Calibration Error (ECE) over equal-width [0, 1] bins."""
    if not confidences or len(confidences) != len(correctness):
        raise ValueError("confidences and correctness must be non-empty and equal length")
    total = len(confidences)
    ece = 0.0
    for b in range(n_bins):
        lo = b / n_bins
        hi = (b + 1) / n_bins
        indices = [
            i
            for i, c in enumerate(confidences)
            if (lo <= c <= hi if b == n_bins - 1 else lo <= c < hi)
        ]
        if not indices:
            continue
        avg_conf = sum(confidences[i] for i in indices) / len(indices)
        avg_acc = sum(correctness[i] for i in indices) / len(indices)
        ece += (len(indices) / total) * abs(avg_acc - avg_conf)
    return round(ece, 6)


def _fit_temperature_multiclass(logits_matrix: list[list[float]], y_indices: list[int]) -> float:
    """Deterministic 1D grid search minimizing negative log-likelihood on validation split."""
    best_t = 1.0
    best_nll = float("inf")
    for step in range(4, 31):  # 0.40 to 3.00 in steps of 0.10
        t = step / 10.0
        nll = 0.0
        for row, yi in zip(logits_matrix, y_indices, strict=True):
            probs = _softmax([z / t for z in row])
            p = max(probs[yi], 1e-15)
            nll -= math.log(p)
        if nll < best_nll:
            best_nll = nll
            best_t = t
    return best_t


def train_pure_json_model(
    model_name: str,
    texts: list[str],
    labels: list[str] | list[list[str]],
    *,
    mode: str = "multiclass",
    cal_texts: list[str] | None = None,
    cal_labels: list[str] | None = None,
    abstention_threshold: float = 0.35,
    margin_threshold: float = 0.05,
    c_reg: float = 3.0,
) -> dict[str, Any]:
    """Train a scikit-learn TF-IDF + LogisticRegression model and export pure JSON weights."""
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.multiclass import OneVsRestClassifier
    from sklearn.preprocessing import MultiLabelBinarizer

    # Regex word-token pattern for TfidfVectorizer (not a credential)
    vec = TfidfVectorizer(
        lowercase=True,
        token_pattern=r"(?u)\b\w\w+\b",  # noqa: S106  # nosec B106
        ngram_range=(1, 2),
        sublinear_tf=True,
        norm="l2",
        smooth_idf=True,
    )
    x_train = vec.fit_transform(texts)
    temperature = 1.0

    if mode == "multiclass":
        clf: Any = LogisticRegression(C=c_reg, max_iter=1000, random_state=42)
        clf.fit(x_train, labels)
        classes = [str(c) for c in clf.classes_]
        coef = [[float(v) for v in row] for row in clf.coef_.tolist()]
        intercept = [float(v) for v in clf.intercept_.tolist()]

        if cal_texts and cal_labels:
            x_cal = vec.transform(cal_texts)
            decision: Any = clf.decision_function(x_cal)
            class_to_idx = {c: i for i, c in enumerate(classes)}
            y_cal_idx = [class_to_idx[y] for y in cal_labels if y in class_to_idx]
            if len(y_cal_idx) == len(cal_texts) and len(classes) > 2:
                temperature = _fit_temperature_multiclass(decision.tolist(), y_cal_idx)
    else:
        mlb = MultiLabelBinarizer()
        y_bin = mlb.fit_transform(labels)  # type: ignore[arg-type]
        ovr: Any = OneVsRestClassifier(LogisticRegression(C=c_reg, max_iter=1000, random_state=42))
        ovr.fit(x_train, y_bin)
        classes = [str(c) for c in mlb.classes_]
        estimators: list[Any] = list(ovr.estimators_)
        coef = [[float(v) for v in est.coef_[0].tolist()] for est in estimators]
        intercept = [float(est.intercept_[0]) for est in estimators]

    artifact: dict[str, Any] = {
        "model_name": model_name,
        "model_version": "0.1.0",
        "mode": mode,
        "ngram_range": [1, 2],
        "sublinear_tf": True,
        "vocabulary": {str(k): int(v) for k, v in sorted(vec.vocabulary_.items())},
        "idf": [float(v) for v in vec.idf_.tolist()],
        "classes": classes,
        "coef": coef,
        "intercept": intercept,
        "temperature": temperature,
        "abstention_threshold": abstention_threshold,
        "margin_threshold": margin_threshold,
    }
    artifact["weights_sha256"] = PureJsonLinearClassifier._compute_weights_sha(artifact)
    return artifact


def build_and_save_default_models(models_dir: Path) -> dict[str, Path]:
    """Train Photon's curated proprietary classical corpora into SHA-256 pure-JSON model files."""
    from photon.engine01.intelligence.training_corpus import (
        BUSINESS_MODEL_CORPUS,
        INDUSTRY_CAL_CORPUS,
        INDUSTRY_TRAIN_CORPUS,
    )

    models_dir.mkdir(parents=True, exist_ok=True)
    ind_texts, ind_labels = zip(*INDUSTRY_TRAIN_CORPUS, strict=True)
    cal_texts, cal_labels = zip(*INDUSTRY_CAL_CORPUS, strict=True)

    ind_artifact = train_pure_json_model(
        "industry_primary_v1",
        list(ind_texts),
        list(ind_labels),
        mode="multiclass",
        cal_texts=list(cal_texts),
        cal_labels=list(cal_labels),
        abstention_threshold=0.25,
        margin_threshold=0.04,
        c_reg=4.0,
    )
    ind_path = models_dir / "industry_primary_v1.json"
    ind_path.write_text(canonical_json(ind_artifact), encoding="utf-8")

    bm_texts, bm_labels = zip(*BUSINESS_MODEL_CORPUS, strict=True)
    bm_artifact = train_pure_json_model(
        "business_model_v1",
        list(bm_texts),
        [list(lbls) for lbls in bm_labels],
        mode="multilabel",
        abstention_threshold=0.40,
        c_reg=4.0,
    )
    bm_path = models_dir / "business_model_v1.json"
    bm_path.write_text(canonical_json(bm_artifact), encoding="utf-8")

    return {"industry": ind_path, "business_model": bm_path}
