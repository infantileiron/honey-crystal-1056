import json
from hashlib import sha256
from math import isfinite
from uuid import uuid4

from sqlalchemy import (
    JSON, Column, DateTime, ForeignKey, Integer, String, Table, Text, UniqueConstraint, func, select, text,
)
from sqlalchemy.dialects.postgresql import insert

from src.audit import record
from src.business.classifier import CLASSES, MEASUREMENTS
from src.business.limits import field_error
from src.storage import metadata

datasets = Table(
    "datasets", metadata,
    Column("id", String(32), primary_key=True),
    Column("name", String(150), nullable=False),
    Column("checksum", String(64), unique=True, nullable=False),
    Column("size", Integer, nullable=False),
    Column("payload", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)
SUMMARY = [datasets.c[key] for key in ("id", "name", "checksum", "size", "created_at")]

# Every dataset version hangs off one shared base file (the blind-review lineage).
dataset_versions = Table(
    "dataset_versions", metadata,
    Column("dataset_id", String(32), ForeignKey(datasets.c.id), primary_key=True),
    Column("lineage_id", String(32), nullable=False, index=True),
    Column("parent_id", String(32), ForeignKey(datasets.c.id)),
    Column("revision", Integer, nullable=False),
    Column("origin", String(20), nullable=False),
    UniqueConstraint("lineage_id", "revision", name="uq_dataset_version_revision"),
)

corrections = Table(
    "corrections", metadata,
    Column("id", Integer, primary_key=True),
    Column("dataset_id", String(32), ForeignKey(datasets.c.id), nullable=False, index=True),
    Column("parent_id", String(32), ForeignKey(datasets.c.id), nullable=False),
    Column("lineage_id", String(32), nullable=False, index=True),
    Column("case_id", String(150), nullable=False, index=True),
    Column("changes", JSON, nullable=False),
    Column("before", JSON, nullable=False),
    Column("after", JSON, nullable=False),
    Column("actor", String(150), nullable=False),
    Column("note", String(500), nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)

# A batch week cannot be moved by a correction; only these fields may change.
CORRECTABLE = frozenset((*MEASUREMENTS, "review_label"))
CORRECTION_LOCK = 1373212003


class DatasetNotFound(Exception):
    pass


class CorrectionNotFound(Exception):
    pass


class CorrectionConflict(Exception):
    pass


def _payload(rows):
    return json.dumps(sorted(rows, key=lambda row: row["case_id"]), ensure_ascii=False,
                      sort_keys=True, separators=(",", ":"), allow_nan=False)


def save_dataset(conn, name, rows, actor, *, lineage_id=None, parent_id=None, revision=0,
                 origin="import"):
    payload = _payload(rows)
    checksum = sha256(payload.encode("utf-8")).hexdigest()
    query = (
        insert(datasets).values(id=uuid4().hex, name=name, checksum=checksum, size=len(rows), payload=payload)
        .on_conflict_do_nothing(index_elements=[datasets.c.checksum]).returning(*SUMMARY)
    )
    inserted = conn.execute(query).mappings().one_or_none()
    if inserted is not None:
        dataset_id = inserted["id"]
        conn.execute(dataset_versions.insert().values(
            dataset_id=dataset_id, lineage_id=lineage_id or dataset_id,
            parent_id=parent_id, revision=revision, origin=origin,
        ))
        record(conn, actor, "dataset_corrected" if origin == "correction" else "dataset_imported", dataset_id)
        return dict(inserted), True
    existing = conn.execute(select(*SUMMARY).where(datasets.c.checksum == checksum)).mappings().one()
    return dict(existing), False


def list_datasets(conn, limit, offset):
    query = select(*SUMMARY).order_by(datasets.c.created_at.desc(), datasets.c.id).limit(limit).offset(offset)
    return [dict(row) for row in conn.execute(query).mappings()]


def read_dataset(conn, dataset_id):
    row = conn.execute(select(datasets).where(datasets.c.id == dataset_id)).mappings().one_or_none()
    if row is None:
        return None
    return [*json.loads(row["payload"])]


def version_of(conn, dataset_id):
    row = conn.execute(select(dataset_versions).where(dataset_versions.c.dataset_id == dataset_id)
                       ).mappings().one_or_none()
    if row is not None:
        return dict(row)
    # Datasets imported before versioning was introduced are their own lineage root.
    return {"dataset_id": dataset_id, "lineage_id": dataset_id, "parent_id": None,
            "revision": 0, "origin": "legacy"}


def latest_version(conn, lineage_id):
    return conn.execute(
        select(dataset_versions).where(dataset_versions.c.lineage_id == lineage_id)
        .order_by(dataset_versions.c.revision.desc()).limit(1)
    ).mappings().one_or_none()


def dataset_state(conn, dataset_id):
    """Describe whether a dataset version is still the signable head of its lineage."""
    exists = conn.execute(select(datasets.c.id).where(datasets.c.id == dataset_id)).scalar()
    if exists is None:
        return None
    version = version_of(conn, dataset_id)
    latest = latest_version(conn, version["lineage_id"])
    if latest is None:
        current, latest_id, latest_revision = True, dataset_id, version["revision"]
    else:
        current = latest["dataset_id"] == dataset_id
        latest_id, latest_revision = latest["dataset_id"], latest["revision"]
    return {**version, "current": current, "latest_id": latest_id, "latest_revision": latest_revision,
            "superseded_by": None if current else latest_id}


def _validate_changes(changes):
    if not changes:
        raise ValueError("至少需要一个更正字段")
    unknown = set(changes) - CORRECTABLE
    if unknown:
        raise ValueError(f"批周归属不可更改，且仅可更正测项或盲评标签；不支持 {', '.join(sorted(unknown))}")
    normalized = {}
    for field, value in changes.items():
        if field == "review_label":
            if not isinstance(value, str) or value not in CLASSES:
                raise ValueError("review_label 须为 reversible 或 hold")
            normalized[field] = value
        else:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
                raise ValueError(f"{field} 须为有限数值")
            value = float(value)
            error = field_error(field, value)
            if error:
                raise ValueError(error)
            normalized[field] = value
    return normalized


def apply_correction(conn, dataset_id, case_id, changes, note, actor):
    if conn.execute(select(datasets.c.id).where(datasets.c.id == dataset_id)).scalar() is None:
        raise DatasetNotFound(dataset_id)
    head = dataset_state(conn, dataset_id)
    # Serialise corrections on the lineage so two amendments cannot claim one revision.
    conn.execute(text("SELECT pg_advisory_xact_lock(:key, hashtext(:lineage))"),
                 {"key": CORRECTION_LOCK, "lineage": head["lineage_id"]})
    head = dataset_state(conn, dataset_id)
    if not head["current"]:
        raise CorrectionConflict(
            f"仅有最新版本可更正；请改到版本 {head['latest_id']}")

    row = conn.execute(select(datasets).where(datasets.c.id == dataset_id)).mappings().one()
    rows = json.loads(row["payload"])
    target = next((item for item in rows if item["case_id"] == case_id), None)
    if target is None:
        raise CorrectionNotFound(case_id)
    if target["cohort"] != "history":
        raise ValueError("只可按原批号更正历史批次的测项或盲评标签")

    normalized = _validate_changes(changes)
    before = {field: target[field] for field in normalized}
    corrected = {**target, **normalized}
    if corrected == target:
        raise ValueError("更正内容与当前版本一致，未产生变更")

    corrected_rows = [corrected if item["case_id"] == case_id else item for item in rows]
    dataset, created = save_dataset(
        conn, row["name"], corrected_rows, actor,
        lineage_id=head["lineage_id"], parent_id=dataset_id, revision=head["revision"] + 1,
        origin="correction",
    )
    if not created:
        raise CorrectionConflict("更正后的底档与已有版本内容相同；请核对更正值")
    conn.execute(corrections.insert().values(
        dataset_id=dataset["id"], parent_id=dataset_id, lineage_id=head["lineage_id"],
        case_id=case_id, changes=normalized, before=before,
        after={field: corrected[field] for field in normalized}, actor=actor, note=note,
    ))
    return {
        "dataset": {**dataset, "lineage_id": head["lineage_id"], "parent_id": dataset_id,
                    "revision": head["revision"] + 1, "origin": "correction"},
        "correction": {"case_id": case_id, "week": target["supply_week"],
                       "changes": normalized, "before": before,
                       "after": {field: corrected[field] for field in normalized}},
    }


def list_corrections(conn, dataset_id):
    state = dataset_state(conn, dataset_id)
    if state is None:
        raise DatasetNotFound(dataset_id)
    query = (select(corrections).where(corrections.c.lineage_id == state["lineage_id"])
             .order_by(corrections.c.id))
    return [dict(row) for row in conn.execute(query).mappings()]


def _positions(result):
    items = (result or {}).get("items") or []
    return [{"case_id": item["case_id"], "action": item.get("action"),
             "basket_rank": item.get("basket_rank"),
             "reversibility_probability": item.get("reversibility_probability")} for item in items]


def correction_effect(conn, parent_id, week):
    """Say whether a correction feeds the held-out score or the fitted model."""
    from src.runs import basket_name, complete_items, mass_fingerprint, runs as run_table

    query = (select(run_table.c.id, run_table.c.result)
             .where(run_table.c.dataset_id == parent_id, run_table.c.status == "succeeded")
             .order_by(run_table.c.created_at.desc(), run_table.c.id.desc()).limit(1))
    run = conn.execute(query).mappings().one_or_none()
    if run is None:
        return {"effect": "none", "scope": "unmodeled", "run_id": None,
                "recalculate": None, "previous_positions": []}
    result = run["result"] or {}
    metrics = result.get("metrics", {})
    send = complete_items({"result": result})
    info = {"run_id": run["id"], "previous_signature": mass_fingerprint(send),
            "previous_positions": _positions(result)}
    if week in metrics.get("held_out_weeks", []):
        # Scoring only: the fitted model and every candidate prediction stay as they were.
        return {**info, "effect": "recompute_scores", "scope": "held_out",
                "recalculate": {"mode": "recompute", "prior_run_id": run["id"]}}
    if week in metrics.get("training_weeks", []):
        # Refit on the corrected evidence, then re-rank the pending batches' basket slots.
        return {**info, "effect": "refit_model", "scope": "training",
                "previous_basket": basket_name(send),
                "recalculate": {"mode": "refit", "prior_run_id": run["id"]}}
    return {**info, "effect": "none", "scope": "unmodeled"}
