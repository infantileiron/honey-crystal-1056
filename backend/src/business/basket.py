from math import isfinite

BASKET = "仓前复温筐-A"
OPTION_KEYS = {"confidence_floor", "basket_kg", "mode", "prior_run_id"}
MODES = {"full", "recompute", "refit"}
# Injected by the worker only; never accepted from the request body.
INTERNAL_KEYS = {"_prior_metrics"}


def settings(options):
    unknown = set(options) - OPTION_KEYS - INTERNAL_KEYS
    if unknown:
        raise ValueError(f"未知分流参数 {', '.join(sorted(unknown))}")
    floor = options.get("confidence_floor", .72)
    capacity = options.get("basket_kg", 65)
    if type(floor) not in (int, float) or not .5 < floor <= .999:
        raise ValueError("confidence_floor 须大于 0.5 且不超过 0.999")
    if type(capacity) not in (int, float) or not isfinite(capacity) or not 0 < capacity <= 10000:
        raise ValueError("basket_kg 须大于零且不超过 10000")
    return floor, float(capacity)


def validate_options(options):
    """Reject unknown or worker-internal keys before persisting a submitted run."""
    unknown = set(options) - OPTION_KEYS
    if unknown:
        raise ValueError(f"未知分流参数 {', '.join(sorted(unknown))}")
    mode_of(options)


def mode_of(options):
    mode = options.get("mode", "full")
    if mode not in MODES:
        raise ValueError("mode 须为 full、recompute 或 refit")
    prior = options.get("prior_run_id")
    if mode in {"recompute", "refit"}:
        if not isinstance(prior, str) or not prior.isalnum() or len(prior) != 32:
            raise ValueError("recompute/refit 模式需要 prior_run_id")
        return mode, prior
    if prior is not None:
        raise ValueError("full 模式不接受 prior_run_id")
    return mode, None


def fill_basket(eligible, capacity):
    """Fill one shift basket from strongest evidence down, parking the overflow."""
    remaining = max(0.0, float(capacity))
    order = sorted(eligible, key=lambda pair: (-pair[0], pair[1]["mass_kg"], pair[1]["case_id"]))
    rank = 0
    for _, item in order:
        if item["mass_kg"] > remaining + 1e-9:
            item["action"] = "park_next_tempering"
            item.pop("basket", None)
            item.pop("basket_rank", None)
        else:
            item.update(action="send_tempering", basket=BASKET, basket_rank=rank)
            rank += 1
            remaining -= item["mass_kg"]
    return round(max(0.0, remaining), 4)
