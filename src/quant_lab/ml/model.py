"""Frozen ML-H01 model: HistGradientBoosting direction classifier.

scikit-learn is imported lazily so the stdlib core (and Windows runs
without sklearn) can import this package without failing. Exact
hyperparameters are frozen in ATTEMPT2_PROTOCOL Appendix B — ML-H01
performs NO tuning.
"""

from __future__ import annotations

import numpy as np

FROZEN_PARAMS: dict = {
    "max_iter": 200,
    "learning_rate": 0.05,
    "max_leaf_nodes": 31,
    "min_samples_leaf": 50,
    "l2_regularization": 0.1,
    "random_state": 42,
    # sklearn enables early stopping automatically at >=10,000 rows,
    # which would silently change the frozen 200-iteration contract.
    "early_stopping": False,
}


def make_model():
    """Construct the frozen estimator (lazy sklearn import)."""
    from sklearn.ensemble import HistGradientBoostingClassifier

    return HistGradientBoostingClassifier(**FROZEN_PARAMS)


def _usable_columns(X: np.ndarray) -> np.ndarray:
    """Boolean mask of columns sklearn can bin (finite, >1 distinct value).

    Degenerate columns (constant, all-NaN, or single distinct finite
    value in training) carry no split information and crash the
    binning mapper, so they are excluded deterministically by index.
    """
    finite = np.isfinite(X)
    keep = np.zeros(X.shape[1], dtype=bool)
    for j in range(X.shape[1]):
        col = X[finite[:, j], j]
        if col.size >= 2 and np.unique(col).size > 1:
            keep[j] = True
    return keep


def train_predict_proba(X_train: np.ndarray, y_train: np.ndarray, X_test: np.ndarray) -> np.ndarray:
    """Fit on (X_train, y_train); return P(y=1) for each row of X_test.

    Rows with non-finite labels are dropped. Columns unusable by the
    binning mapper (constant / all-NaN in training) are dropped by
    training-index (never by test data), and test rows are aligned to
    the same kept columns; NaNs in kept columns are left for sklearn's
    native missing-value handling.
    """
    y = np.asarray(y_train, dtype=np.float64)
    mask = np.isfinite(y)
    if len(np.unique(y[mask])) > 2 or not set(np.unique(y[mask])).issubset({0.0, 1.0}):
        raise ValueError("training labels must be binary 0/1 (NaN rows are dropped)")
    X_tr_full = np.asarray(X_train, dtype=np.float64)[mask]
    y_tr = y[mask].astype(int)
    if len(np.unique(y_tr)) < 2:
        raise ValueError("training labels must contain both classes")
    keep = _usable_columns(X_tr_full)
    if not keep.any():
        raise ValueError("no usable feature columns in training data")
    X_tr = X_tr_full[:, keep]
    X_te = np.asarray(X_test, dtype=np.float64)[:, keep]
    clf = make_model()
    clf.fit(X_tr, y_tr)
    proba = clf.predict_proba(X_te)
    classes = list(clf.classes_)
    if 1 not in classes:
        raise ValueError("model did not learn the positive class")
    return proba[:, classes.index(1)]
