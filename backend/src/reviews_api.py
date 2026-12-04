from fastapi import APIRouter, Depends, HTTPException

from src.business.profile import PROFILE
from src.contracts import ReviewInput
from src.exports import as_csv
from src.reviews import decide, read_review
from src.runs import basket_ledger, basket_name, complete_items, reserve_plan
from src.runs_api import require_run
from src.security import identity, require_role
from src.settings import JWT_ISSUER
from src.storage import engine

router = APIRouter(prefix="/api/plans")


def _items(run):
    return (run.get("result") or {}).get("items") or []


@router.get("/{run_id}")
def plan(run_id: str, actor=Depends(identity)):
    with engine.connect() as conn:
        run = require_run(conn, run_id, succeeded=True)
        review = read_review(conn, run_id)
        metrics = (run.get("result") or {}).get("metrics") or {}
        send = complete_items(run)
        basket = basket_name(send)
        ledger = (basket_ledger(conn, basket, metrics.get("basket_capacity_kg", 65))
                  if basket else None)
    return {"run_id": run_id, "project": PROFILE["title"], "review": review,
            "dataset_current": run["dataset_current"],
            "dataset_superseded_by": run["dataset_superseded_by"],
            "metrics": metrics, "items": _items(run), "basket_ledger": ledger}


@router.post("/{run_id}/review", status_code=201)
def review_plan(run_id: str, payload: ReviewInput, actor=Depends(require_role("reviewer"))):
    with engine.begin() as conn:
        run = require_run(conn, run_id, succeeded=True, current=True)
        review = decide(conn, run_id, actor["email"], payload.decision, payload.note)
        if review is None:
            raise HTTPException(409, "The plan already has a recorded decision; submit a new run")
        reservation = None
        if payload.decision == "approved":
            reserved = reserve_plan(conn, run_id, run, actor["email"])
            if reserved.get("conflict"):
                # Raising rolls the approval back, so a full basket never records a signature.
                raise HTTPException(409, "The shift basket is already fully occupied by signed plans",
                                    headers={"X-Basket-Capacity-KG": str(reserved["capacity_kg"]),
                                             "X-Basket-Occupied-KG": str(reserved["occupied_kg"]),
                                             "X-Basket-Requested-KG": str(reserved["requested_kg"])})
            reservation = reserved["reservation"]
    return {**review, "basket_reservation": reservation}


@router.get("/{run_id}/export")
def export_plan(run_id: str, actor=Depends(identity)):
    with engine.connect() as conn:
        run = require_run(conn, run_id, succeeded=True)
        review = read_review(conn, run_id)
    if review is None or review["decision"] != "approved":
        raise HTTPException(409, "Approval is required before handoff")
    return as_csv(_items(run), f"{JWT_ISSUER}-{run_id[:8]}.csv")
