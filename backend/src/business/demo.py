from random import Random


def rows():
    rng = Random(4707)
    records = []
    for index in range(160):
        coarse = index % 2 == 1
        floral = "acacia" if index % 4 < 2 else "rapeseed"
        grain = rng.lognormvariate(4.2 if coarse else 2.75, .29)
        scattering = rng.lognormvariate(3.1 if coarse else 2.52, .34)
        layer = min(100, rng.lognormvariate(3.50 if coarse else 2.62, .42))
        uniformity = min(1, max(0, rng.gauss(.36 if coarse else .71, .13)))
        records.append(
            {"case_id": f"MH-H{index:03d}", "cohort": "history", "supply_week": f"week-{index // 16:02d}",
             "floral": floral, "grain_um": round(grain, 3), "scattering": round(scattering, 3),
             "layer_percent": round(layer, 3), "uniformity": round(uniformity, 4),
             "mass_kg": rng.randint(14, 43), "review_label": "hold" if coarse else "reversible"},
        )
    queue = [
        ("acacia", 14, 13, 13, .77, 27),
        ("rapeseed", 64, 25, 36, .34, 34),
        ("rapeseed", 410, 28, 44, .30, 31),
        ("heather", 22, 15, 17, .69, 28),
        ("rapeseed", 18, 14, 15, .76, 29),
        ("acacia", 25, 16, 16, .66, 43),
    ]
    for index, (floral, grain, scattering, layer, uniformity, mass) in enumerate(queue, start=1):
        records.append({"case_id": f"MH-{index:02d}", "cohort": "candidate", "supply_week": "current",
                        "floral": floral, "grain_um": grain, "scattering": scattering, "layer_percent": layer,
                        "uniformity": uniformity, "mass_kg": mass, "review_label": None})
    return records
