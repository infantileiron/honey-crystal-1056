from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import (
    JSON, Column, DateTime, ForeignKey, Integer, Numeric, String, Table, Text, and_, func, or_, select, text,
)
from sqlalchemy.dialects.postgresql import insert

from src.audit import record
from src.datasets import datasets, dataset_state, version_of
from src.storage import metadata

runs = Table(
    "runs", metadata,
    Column("id", String(32), primary_key=True),
    Column("dataset_id", ForeignKey(datasets.c.id), index=True, nullable=False),
    Column("lineage_id", String(32), index=True),
    Column("lineage_revision", Integer),
    Column("author", String(150), nullable=False),
    Column("options", JSON, nullable=False),
    Column("status", String(20), index=True, nullable=False),
    Column("result", JSON),
    Column("error", Text),
    Column("attempt", String(32)),
    Column("lease_until", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)
PUBLIC = ("id", "dataset_id", "lineage_id", "lineage_revision", "author", "options", "status", "result",
          "error", "created_at")
SUMMARY = tuple(key for key in PUBLIC if key != "result")

# Signed basket slots, one row per batch: a re-ranked draft reusing a signed batch
# cannot deduct that mass twice, and a signed plan keeps its slot.
reservations = Table(
    "basket_reservations", metadata,
    Column("case_id", String(150), primary_key=True),
    Column("basket", String(50), nullable=False, index=True),
    Column("run_id", String(32), ForeignKey(runs.c.id), nullable=False, index=True),
    Column("mass_kg", Numeric(12, 4), nullable=False),
    Column("capacity_kg", Numeric(12, 4), nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)
APPROVAL_LOCK = 1373212005


def start_run(conn, dataset_id, options, author):
    state = dataset_state(conn, dataset_id)
    if state is None:
        raise LookupError(dataset_id)
    run_id = uuid4().hex
    conn.execute(runs.insert().values(id=run_id, dataset_id=dataset_id,
                                      lineage_id=state["lineage_id"],
                                      lineage_revision=state["revision"],
                                      options=options, author=author, status="queued"))
    record(conn, author, "run_queued", run_id)
    return {"id": run_id, "status": "queued", "dataset_id": dataset_id,
            "lineage_id": state["lineage_id"], "lineage_revision": state["revision"],
            "superseded": not state["current"],
            "superseded_by": state["superseded_by"]}


def read_run(conn, run_id):
    statement = select(*(runs.c[key] for key in PUBLIC)).where(runs.c.id == run_id)
    row = conn.execute(statement).mappings().one_or_none()
    if row is None:
        return None
    run = dict(row)
    state = dataset_state(conn, run["dataset_id"])
    if state is not None:
        run["dataset_current"] = state["current"]
        run["dataset_latest_id"] = state["latest_id"]
        run["dataset_superseded_by"] = state["superseded_by"]
    return run


def list_runs(conn, limit, offset):
    fields = [runs.c[key] for key in SUMMARY]
    query = select(*fields).order_by(runs.c.created_at.desc(), runs.c.id).limit(limit).offset(offset)
    return [dict(row) for row in conn.execute(query).mappings()]


def claim_run(conn):
    now = datetime.now(timezone.utc)
    available = or_(runs.c.status == "queued",
                    and_(runs.c.status == "running", runs.c.lease_until < now))
    statement = (select(runs.c.id, runs.c.dataset_id, runs.c.options).where(available)
                 .order_by(runs.c.created_at, runs.c.id).limit(1).with_for_update(skip_locked=True))
    row = conn.execute(statement).mappings().one_or_none()
    if row is None:
        return None
    attempt = uuid4().hex
    conn.execute(runs.update().where(runs.c.id == row["id"]).values(
        status="running", attempt=attempt, lease_until=now + timedelta(minutes=2),
    ))
    return {**row, "attempt": attempt}


def finish_run(conn, job, status, result=None, error=None):
    guard = and_(runs.c.id == job["id"], runs.c.attempt == job["attempt"], runs.c.status == "running")
    update = conn.execute(runs.update().where(guard).values(
        status=status, result=result, error=error, attempt=None, lease_until=None,
    ))
    if update.rowcount:
        record(conn, "worker", f"run_{status}", job["id"])


def prior_succeeded_run(conn, run_id):
    """Load the prior run a recompute/refit run builds on, from the same blind-review lineage."""
    row = conn.execute(select(runs).where(runs.c.id == run_id)).mappings().one_or_none()
    if row is None or row["status"] != "succeeded" or not row["result"]:
        raise ValueError(f"原计算 {run_id} 不存在或尚未成功")
    return dict(row)


def lineage_compatible(conn, run, dataset_id):
    state = dataset_state(conn, dataset_id)
    prior = version_of(conn, run["dataset_id"])
    return state is not None and state["lineage_id"] == prior["lineage_id"]


def items_mass(items):
    return round(sum(float(item["mass_kg"]) for item in items), 4)


def mass_fingerprint(items):
    return "|".join(sorted(f"{item['case_id']}:{item['mass_kg']}" for item in items))


def complete_items(run):
    items = (run.get("result") or {}).get("items") or []
    return [item for item in items if item.get("action") == "send_tempering"]


def basket_name(items):
    return next((item.get("basket") for item in items if item.get("basket")), None)


def basket_ledger(conn, basket, capacity):
    """Signed batch slots hold their space; a signed overage is reported, not undone."""
    rows = conn.execute(select(reservations).where(reservations.c.basket == basket)).mappings()
    signed = [dict(row) for row in rows]
    occupied = round(sum(float(row["mass_kg"]) for row in signed), 4)
    return {"basket": basket, "capacity_kg": float(capacity), "occupied_kg": occupied,
            "free_kg": round(max(0.0, float(capacity) - occupied), 4),
            "overage": occupied > float(capacity) + 1e-9,
            "signed_cases": [row["case_id"] for row in signed],
            "signed_runs": sorted({row["run_id"] for row in signed})}


def reserve_plan(conn, run_id, run, actor):
    """Atomically claim basket space for an approved plan, batch by batch.

    Idempotent: a batch already holding a signed slot is not deducted again, so
    re-signing a re-ranked draft (or retrying) cannot double-book capacity.
    """
    metrics = (run.get("result") or {}).get("metrics") or {}
    send = complete_items(run)
    basket = basket_name(send)
    if basket is None:
        return {"already_reserved": False, "reservation": None}
    capacity = float(metrics.get("basket_capacity_kg", 65))
    conn.execute(text("SELECT pg_advisory_xact_lock(:key, hashtext(:basket))"),
                 {"key": APPROVAL_LOCK, "basket": basket})
    held_rows = conn.execute(select(reservations).where(reservations.c.basket == basket)
                             ).mappings().all()
    held_cases = {row["case_id"] for row in held_rows}
    held = round(sum(float(row["mass_kg"]) for row in held_rows), 4)
    fresh = [item for item in send if item["case_id"] not in held_cases]
    requested = items_mass(fresh)
    if held + requested > capacity + 1e-9:
        return {"already_reserved": False, "conflict": True, "capacity_kg": capacity,
                "occupied_kg": held, "requested_kg": requested,
                "conflicting_cases": [item["case_id"] for item in fresh]}
    for item in fresh:
        conn.execute(
            insert(reservations).values(case_id=item["case_id"], basket=basket, run_id=run_id,
                                        mass_kg=float(item["mass_kg"]), capacity_kg=capacity)
            .on_conflict_do_nothing(index_elements=[reservations.c.case_id])
        )
    signed = [{"case_id": item["case_id"], "mass_kg": item["mass_kg"]} for item in send]
    reserved_total = round(float(conn.execute(
        select(func.coalesce(func.sum(reservations.c.mass_kg), 0))
        .where(reservations.c.basket == basket)
    ).scalar()), 4)
    record(conn, actor, "basket_reserved", run_id)
    return {"already_reserved": not fresh, "newly_signed_cases": [item["case_id"] for item in fresh],
            "signed": signed,
            "reservation": {"run_id": run_id, "basket": basket, "capacity_kg": capacity,
                            "newly_reserved_kg": requested, "occupied_kg": reserved_total,
                            "free_kg": round(max(0.0, capacity - reserved_total), 4)}}
