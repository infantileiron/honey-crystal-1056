import numpy as np

from .basket import fill_basket, mode_of, settings
from .classifier import CLASSES, MEASUREMENTS, learn, matrix, replay
from .limits import physical_error


def _validate(rows):
    for row in rows:
        error = physical_error(row, f"批次 {row['case_id']}")
        if error:
            raise ValueError(error)
        if row["cohort"] == "history" and row["review_label"] not in CLASSES:
            raise ValueError(f"批次 {row['case_id']} 缺少有效盲评标签")


def _dispose(items_input, transformer, classifier, positive, support, floor, capacity):
    """Apply evidence scope and confidence to the shift; then fill the basket."""
    items, eligible = [], []
    for row in sorted(items_input, key=lambda case: case["case_id"]):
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
    metrics = {"basket_remaining_kg": fill_basket(eligible, capacity), "basket_capacity_kg": capacity}
    return metrics, items


def calculate(rows, options):
    floor, capacity = settings(options)
    mode, prior_id = mode_of(options)
    history = sorted((row for row in rows if row["cohort"] == "history"), key=lambda row: row["case_id"])
    candidates = [row for row in rows if row["cohort"] == "candidate"]
    if not candidates:
        raise ValueError("缺少当班待检批次")
    _validate(rows)
    if mode == "full":
        transformer, classifier, positive, model_metrics, support, _, _ = learn(history)
    else:
        prior = options["_prior_metrics"]
        transformer, classifier, positive, model_metrics, support, _, _ = replay(
            history, prior, require_unchanged_training=(mode == "recompute"))
    shift_metrics, items = _dispose(candidates, transformer, classifier, positive, support, floor, capacity)
    merged = {**model_metrics, **shift_metrics, "mode": mode}
    if mode != "full":
        merged["prior_run_id"] = prior_id
    return {"metrics": merged, "items": items}
