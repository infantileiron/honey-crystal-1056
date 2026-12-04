import numpy as np
from sklearn.discriminant_analysis import LinearDiscriminantAnalysis
from sklearn.metrics import balanced_accuracy_score, brier_score_loss
from sklearn.model_selection import GroupShuffleSplit
from sklearn.preprocessing import PowerTransformer


MEASUREMENTS = ("grain_um", "scattering", "layer_percent", "uniformity")
CLASSES = {"reversible", "hold"}


def matrix(rows):
    return np.asarray([[row[field] for field in MEASUREMENTS] for row in rows], dtype=float)


def learn(history):
    groups = np.asarray([row["supply_week"] for row in history])
    outcomes = np.asarray([row["review_label"] for row in history])
    if len(history) < 32 or len(set(groups)) < 6 or set(outcomes) != CLASSES:
        raise ValueError("需要至少 6 个供应批周、32 条有两类盲评标签的历史")
    measured = matrix(history)
    train, held = next(GroupShuffleSplit(n_splits=1, test_size=.30, random_state=47).split(measured, groups=groups))
    if any(np.count_nonzero(outcomes[train] == label) < 5 for label in CLASSES) or set(outcomes[held]) != CLASSES:
        raise ValueError("训练集每类须有至少 5 条且留出批次需覆盖两类")
    if np.any(np.ptp(measured[train], axis=0) < 1e-8):
        raise ValueError("训练批次的四个显微测项均需有有效变动")
    power = PowerTransformer(method="yeo-johnson", standardize=True)
    transformed = power.fit_transform(measured[train])
    model = LinearDiscriminantAnalysis(solver="lsqr", shrinkage="auto").fit(transformed, outcomes[train])
    reversible_index = list(model.classes_).index("reversible")
    held_transformed = power.transform(measured[held])
    held_pred = model.predict(held_transformed)
    probability = model.predict_proba(held_transformed)[:, reversible_index]
    metrics = {
        "training_weeks": sorted(set(groups[train])),
        "held_out_weeks": sorted(set(groups[held])),
        "held_out_lots": len(held),
        "held_out_balanced_accuracy": round(float(balanced_accuracy_score(outcomes[held], held_pred)), 5),
        "held_out_brier": round(float(brier_score_loss(outcomes[held] == "reversible", probability)), 5),
        "power_lambdas": {field: round(float(value), 5) for field, value in zip(MEASUREMENTS, power.lambdas_)},
    }
    support = {}
    for floral in {history[i]["floral"] for i in train}:
        matching = [i for i in train if history[i]["floral"] == floral]
        if len(matching) >= 8:
            low, high = np.min(measured[matching], axis=0), np.max(measured[matching], axis=0)
            padding = .08 * (high - low)
            support[floral] = (low - padding, high + padding)
    return power, model, reversible_index, metrics, support
