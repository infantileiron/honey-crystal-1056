import numpy as np

from .basket import fill_basket, settings
from .classifier import CLASSES, MEASUREMENTS, learn, matrix


def calculate(rows, options):
    floor, capacity = settings(options)
    history = sorted((row for row in rows if row["cohort"] == "history"), key=lambda row: row["case_id"])
    candidates = [row for row in rows if row["cohort"] == "candidate"]
    if not candidates:
        raise ValueError("缺少当班待检批次")
    for row in rows:
        if (not 0 < row["grain_um"] <= 2000 or not 0 <= row["scattering"] <= 10000
                or not 0 <= row["layer_percent"] <= 100 or not 0 <= row["uniformity"] <= 1
                or not 0 < row["mass_kg"] <= 10000):
            raise ValueError(f"批次 {row['case_id']} 的质量或显微测项超出物理口径")
        if row["cohort"] == "history" and row["review_label"] not in CLASSES:
            raise ValueError(f"批次 {row['case_id']} 缺少有效盲评标签")
    transformer, classifier, positive, metrics, support = learn(history)
    items, eligible = [], []
    for row in sorted(candidates, key=lambda case: case["case_id"]):
        item = {"case_id": row["case_id"], "floral": row["floral"], "mass_kg": row["mass_kg"]}
        observed = matrix([row])
        if row["floral"] not in support:
            item["action"] = "request_floral_reference"
        else:
            low, high = support[row["floral"]]
            outside = (observed[0] < low) | (observed[0] > high)
            if np.any(outside):
                item.update(action="reinspect_outside_support",
                            out_of_support=[field for field, flag in zip(MEASUREMENTS, outside) if flag])
            else:
                probability = float(classifier.predict_proba(transformer.transform(observed))[0, positive])
                item["reversibility_probability"] = round(probability, 5)
                if probability >= floor:
                    eligible.append((probability, item))
                elif 1 - probability >= floor:
                    item["action"] = "hold_quality_review"
                else:
                    item["action"] = "repeat_blind_panel"
        items.append(item)
    metrics["basket_remaining_kg"] = fill_basket(eligible, capacity)
    metrics["basket_capacity_kg"] = capacity
    return {"metrics": metrics, "items": items}
