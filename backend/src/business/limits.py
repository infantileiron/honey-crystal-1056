from math import isfinite

# field -> (lower, upper, lower_is_exclusive)
BOUNDS = {
    "grain_um": (0.0, 2000.0, True),
    "scattering": (0.0, 10000.0, False),
    "layer_percent": (0.0, 100.0, False),
    "uniformity": (0.0, 1.0, False),
    "mass_kg": (0.0, 10000.0, True),
}


def physical_error(row, label):
    """Return an error message when a batch falls outside the physical range."""
    for field, (low, high, exclusive_low) in BOUNDS.items():
        value = row[field]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return f"{label} 的质量或显微测项超出物理口径"
        if not isfinite(value) or value < low or value > high or (exclusive_low and value == low):
            return f"{label} 的质量或显微测项超出物理口径"
    return None


def field_error(field, value):
    low, high, exclusive_low = BOUNDS[field]
    if not isfinite(value) or value < low or value > high or (exclusive_low and value == low):
        return f"{field} 超出物理口径"
    return None
