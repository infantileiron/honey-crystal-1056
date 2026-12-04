from math import isfinite


def settings(options):
    unknown = set(options) - {"confidence_floor", "basket_kg"}
    if unknown:
        raise ValueError(f"未知分流参数 {', '.join(sorted(unknown))}")
    floor = options.get("confidence_floor", .72)
    capacity = options.get("basket_kg", 65)
    if type(floor) not in (int, float) or not .5 < floor <= .999:
        raise ValueError("confidence_floor 须大于 0.5 且不超过 0.999")
    if type(capacity) not in (int, float) or not isfinite(capacity) or not 0 < capacity <= 10000:
        raise ValueError("basket_kg 须大于零且不超过 10000")
    return floor, float(capacity)


def fill_basket(eligible, capacity):
    remaining = capacity
    order = sorted(eligible, key=lambda pair: (-pair[0], pair[1]["mass_kg"], pair[1]["case_id"]))
    for _, item in order:
        if item["mass_kg"] > remaining + 1e-9:
            item["action"] = "park_next_tempering"
        else:
            item.update(action="send_tempering", basket="仓前复温筐-A")
            remaining -= item["mass_kg"]
    return round(max(0, remaining), 4)
