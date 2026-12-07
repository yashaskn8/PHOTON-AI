"""Numerical equivalence between scikit-learn and pure-JSON runtime inference + calibration tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression

from photon.engine01.intelligence.models import (
    PureJsonLinearClassifier,
    expected_calibration_error,
    train_pure_json_model,
)
from photon.engine01.intelligence.training_corpus import INDUSTRY_CAL_CORPUS, INDUSTRY_TRAIN_CORPUS


def test_pure_json_numerical_equivalence_with_sklearn() -> None:
    texts, labels = zip(*INDUSTRY_TRAIN_CORPUS, strict=True)
    artifact = train_pure_json_model(
        "parity_test",
        list(texts),
        list(labels),
        mode="multiclass",
        c_reg=3.0,
    )
    pure_clf = PureJsonLinearClassifier(artifact)

    # Train identical reference sklearn pipeline directly
    vec = TfidfVectorizer(
        lowercase=True,
        token_pattern=r"(?u)\b\w\w+\b",
        ngram_range=(1, 2),
        sublinear_tf=True,
        norm="l2",
        smooth_idf=True,
    )
    x_tr = vec.fit_transform(list(texts))
    sk_clf = LogisticRegression(C=3.0, max_iter=1000, random_state=42)
    sk_clf.fit(x_tr, list(labels))

    max_diff = 0.0
    for sample_text, _ in INDUSTRY_CAL_CORPUS:
        sk_probs = sk_clf.predict_proba(vec.transform([sample_text]))[0]
        pure_probs, _ = pure_clf.predict_proba_raw(sample_text)
        for cls_name, sk_p in zip(sk_clf.classes_, sk_probs, strict=True):
            diff = abs(float(sk_p) - pure_probs[str(cls_name)])
            max_diff = max(max_diff, diff)

    assert max_diff < 1e-12, f"numerical divergence {max_diff} exceeds 1e-12"


def test_model_checksum_tamper_rejected(tmp_path: Path) -> None:
    model_path = Path("resources/models/industry_primary_v1.json")
    data = json.loads(model_path.read_text(encoding="utf-8"))
    data["intercept"][0] += 0.5
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ValueError, match="checksum mismatch"):
        PureJsonLinearClassifier.load(tampered)


def test_model_abstains_on_out_of_distribution_text() -> None:
    clf = PureJsonLinearClassifier.load(Path("resources/models/industry_primary_v1.json"))
    pred = clf.predict("lorem ipsum dolor sit amet xyzzy foobar quux")
    assert pred.abstained is True
    assert pred.label == "unknown"


def test_expected_calibration_error_bounds() -> None:
    perfect_ece = expected_calibration_error([0.9, 0.9, 0.1, 0.1], [1, 1, 0, 0])
    assert perfect_ece == pytest.approx(0.1, abs=1e-6)
    zero_ece = expected_calibration_error([1.0, 1.0, 0.0, 0.0], [1, 1, 0, 0])
    assert zero_ece == 0.0
