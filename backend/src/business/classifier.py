from hashlib import sha256

import numpy as np
from sklearn.discriminant_analysis import LinearDiscriminantAnalysis
from sklearn.metrics import balanced_accuracy_score, brier_score_loss
from sklearn.model_selection import GroupShuffleSplit
from sklearn.preprocessing import PowerTransformer


MEASUREMENTS = ("grain_um", "scattering", "layer_percent", "uniformity")
CLASSES = {"reversible", "hold"}
SPLIT_SEED = 47
MIN_HISTORY = 32
MIN_WEEKS = 6


def matrix(rows):
    return np.asarray([[row[field] for field in MEASUREMENTS] for row in rows], dtype=float)


def history_signature(history):
    """Identity of the training population: batch numbers and week assignments."""
    tokens = sorted(f"{row['case_id']}\x1f{row['supply_week']}" for row in history)
    return sha256("\x1e".join(tokens).encode("utf-8")).hexdigest()


def training_signature(history, train):
    """Identity of the fitted rows, including the corrected measurements."""
    records = sorted((history[int(index)] for index in train), key=lambda row: row["case_id"])
    payload = "\x1e".join(
        "\x1f".join(str(row[field]) for field in ("case_id", "supply_week", *MEASUREMENTS, "review_label", "floral"))
        for row in records
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def split(history):
    if len(history) < MIN_HISTORY or len({row["supply_week"] for row in history}) < MIN_WEEKS:
        raise ValueError("需要至少 6 个供应批周、32 条有两类盲评标签的历史")
    groups = np.asarray([row["supply_week"] for row in history])
    outcomes = np.asarray([row["review_label"] for row in history])
    if set(outcomes) != CLASSES:
        raise ValueError("历史批次须覆盖 reversible 与 hold 两类盲评标签")
    measured = matrix(history)
    train, held = next(GroupShuffleSplit(n_splits=1, test_size=.30, random_state=SPLIT_SEED)
                       .split(measured, groups=groups))
    if any(np.count_nonzero(outcomes[train] == label) < 5 for label in CLASSES):
        raise ValueError("训练集每类须有至少 5 条")
    if set(outcomes[held]) != CLASSES:
        raise ValueError("留出批次需覆盖两类")
    if np.any(np.ptp(measured[train], axis=0) < 1e-8):
        raise ValueError("训练批次的四个显微测项均需有有效变动")
    return train, held


def fit(history, train):
    transformer = PowerTransformer(method="yeo-johnson", standardize=True)
    transformed = transformer.fit_transform(matrix(history)[train])
    outcomes = np.asarray([history[int(index)]["review_label"] for index in train])
    classifier = LinearDiscriminantAnalysis(solver="lsqr", shrinkage="auto").fit(transformed, outcomes)
    return transformer, classifier, list(classifier.classes_).index("reversible")


def support_domain(history, train, measured):
    support = {}
    for floral in {history[int(index)]["floral"] for index in train}:
        matching = [int(index) for index in train if history[int(index)]["floral"] == floral]
        if len(matching) >= 8:
            low, high = np.min(measured[matching], axis=0), np.max(measured[matching], axis=0)
            padding = .08 * (high - low)
            support[floral] = (low - padding, high + padding)
    return support


def holdout_metrics(history, held, predictions):
    labels = np.asarray([history[int(index)]["review_label"] for index in held])
    predicted = np.asarray([entry["predicted_label"] for entry in predictions])
    probability = np.asarray([entry["reversible_probability"] for entry in predictions])
    return {
        "held_out_lots": len(held),
        "held_out_balanced_accuracy": round(float(balanced_accuracy_score(labels, predicted)), 5),
        "held_out_brier": round(float(brier_score_loss(labels == "reversible", probability)), 5),
    }


def learn(history):
    train, held = split(history)
    measured = matrix(history)
    transformer, classifier, positive = fit(history, train)
    held_pred = classifier.predict(transformer.transform(measured[held]))
    probability = classifier.predict_proba(transformer.transform(measured[held]))[:, positive]
    predictions = [
        {"case_id": history[int(index)]["case_id"],
         "review_label": history[int(index)]["review_label"],
         "predicted_label": str(label),
         "reversible_probability": round(float(score), 5)}
        for index, label, score in zip(held, held_pred, probability)
    ]
    metrics = {
        "training_weeks": sorted({history[int(index)]["supply_week"] for index in train}),
        "held_out_weeks": sorted({history[int(index)]["supply_week"] for index in held}),
        **holdout_metrics(history, held, predictions),
        "power_lambdas": {field: round(float(value), 5)
                          for field, value in zip(MEASUREMENTS, transformer.lambdas_)},
        "history_signature": history_signature(history),
        "training_signature": training_signature(history, train),
        "held_out_predictions": predictions,
    }
    return transformer, classifier, positive, metrics, support_domain(history, train, measured), train, held


def replay(history, prior_metrics, *, require_unchanged_training):
    """Rebuild the exact fitted model from the prior split; optionally reuse held-out predictions."""
    if history_signature(history) != prior_metrics.get("history_signature"):
        raise ValueError("历史批号或批周归属与原计算不一致，无法沿用原预测")
    train, held = split(history)
    expected = (sorted(prior_metrics.get("training_weeks", [])),
                sorted(prior_metrics.get("held_out_weeks", [])))
    actual = (sorted({history[int(index)]["supply_week"] for index in train}),
              sorted({history[int(index)]["supply_week"] for index in held}))
    if actual != expected:
        raise ValueError("留出批周与原计算不一致，请提交 full 计算")
    transformer, classifier, positive = fit(history, train)
    measured = matrix(history)
    metrics = {key: prior_metrics[key] for key in
               ("training_weeks", "held_out_weeks", "history_signature")}
    lambdas = {field: round(float(value), 5) for field, value in zip(MEASUREMENTS, transformer.lambdas_)}
    metrics["training_signature"] = training_signature(history, train)
    if require_unchanged_training:
        if metrics["training_signature"] != prior_metrics.get("training_signature"):
            raise ValueError("训练批周的测项或盲评标签已更正，需按新证据重拟模型（refit，原预测不沿用）")
        predictions = prior_metrics.get("held_out_predictions") or []
        if len(predictions) != len(held) or {
            entry["case_id"] for entry in predictions
        } != {history[int(index)]["case_id"] for index in held}:
            raise ValueError("原计算缺少可复用的留出预测，请提交 full 计算")
        # Original predictions and the frozen transform stand; only held-out labels changed.
        metrics["power_lambdas"] = prior_metrics.get("power_lambdas", lambdas)
        metrics.update(holdout_metrics(history, held, predictions))
        metrics["held_out_predictions"] = predictions
    else:
        metrics["power_lambdas"] = lambdas
        held_pred = classifier.predict(transformer.transform(measured[held]))
        probability = classifier.predict_proba(transformer.transform(measured[held]))[:, positive]
        predictions = [
            {"case_id": history[int(index)]["case_id"],
             "review_label": history[int(index)]["review_label"],
             "predicted_label": str(label),
             "reversible_probability": round(float(score), 5)}
            for index, label, score in zip(held, held_pred, probability)
        ]
        metrics.update(holdout_metrics(history, held, predictions))
        metrics["held_out_predictions"] = predictions
    return transformer, classifier, positive, metrics, support_domain(history, train, measured), train, held
