import csv

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder

from src.business.profile import PROFILE
from src.contracts import CorrectionInput
from src.csv_input import FIELDS, MAX_BYTES, parse_csv
from src.datasets import (
    CorrectionConflict, CorrectionNotFound, DatasetNotFound, apply_correction, correction_effect,
    dataset_state, list_corrections, list_datasets, read_dataset, save_dataset,
)
from src.queue import notify_worker
from src.runs import start_run
from src.security import identity, require_role
from src.storage import engine

router = APIRouter(prefix="/api")


@router.get("/profile")
def model_profile(actor=Depends(identity)):
    return {**PROFILE, "csv_fields": FIELDS}


@router.get("/datasets")
def datasets(limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0),
             actor=Depends(identity)):
    with engine.connect() as conn:
        rows = list_datasets(conn, limit, offset)
        for row in rows:
            state = dataset_state(conn, row["id"])
            row.update(lineage_id=state["lineage_id"], revision=state["revision"],
                       origin=state["origin"], current=state["current"],
                       superseded_by=state["superseded_by"])
        return rows


@router.get("/datasets/{dataset_id}/rows")
def dataset_rows(dataset_id: str, actor=Depends(identity)):
    with engine.connect() as conn:
        rows = read_dataset(conn, dataset_id)
        state = dataset_state(conn, dataset_id) if rows is not None else None
    if rows is None:
        raise HTTPException(404, "Dataset not found")
    return {"dataset_id": dataset_id, "rows": rows,
            "version": None if state is None else {
                key: state[key] for key in
                ("lineage_id", "revision", "origin", "current", "latest_id", "superseded_by")}}


@router.get("/datasets/{dataset_id}/corrections")
def dataset_corrections(dataset_id: str, actor=Depends(identity)):
    with engine.connect() as conn:
        try:
            rows = list_corrections(conn, dataset_id)
        except DatasetNotFound:
            raise HTTPException(404, "Dataset not found") from None
    return {"dataset_id": dataset_id, "corrections": jsonable_encoder(rows)}


@router.post("/datasets/{dataset_id}/corrections", status_code=201)
async def correct_dataset(dataset_id: str, payload: CorrectionInput,
                          actor=Depends(require_role("analyst"))):
    with engine.begin() as conn:
        try:
            outcome = apply_correction(conn, dataset_id, payload.case_id, payload.changes,
                                       payload.note, actor["email"])
            effect = correction_effect(conn, dataset_id, outcome["correction"]["week"])
        except DatasetNotFound:
            raise HTTPException(404, "Dataset not found") from None
        except CorrectionNotFound:
            raise HTTPException(404, f"Batch {payload.case_id} not found in this version") from None
        except CorrectionConflict as error:
            raise HTTPException(409, str(error)) from None
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
    response = {**jsonable_encoder(outcome), "effect": effect}
    recalculate = effect.get("recalculate")
    if payload.recalculate and recalculate:
        # Recalculation is queued against the corrected version; hand out a stable thread.
        new_run = await run_in_threadpool(queue_recalculation, outcome["dataset"]["id"], recalculate,
                                          actor["email"])
        response["recalculation"] = new_run
    return response


def queue_recalculation(dataset_id, recalculate, email):
    with engine.begin() as conn:
        run = start_run(conn, dataset_id, recalculate, email)
    notify_worker()
    return run


@router.post("/datasets")
async def import_dataset(request: Request, name: str = Header(alias="X-Dataset-Name", min_length=1, max_length=150),
                         actor=Depends(require_role("analyst"))):
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip()
    if content_type != "text/csv":
        raise HTTPException(415, "Upload a UTF-8 text/csv request body")
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > MAX_BYTES:
            raise HTTPException(413, "CSV exceeds 1 MiB")
    return await run_in_threadpool(persist_upload, bytes(raw), name, actor["email"])


def persist_upload(raw, name, email):
    try:
        rows = parse_csv(raw)
    except (ValueError, csv.Error) as error:
        raise HTTPException(422, str(error)) from error
    name = name.strip()
    if not name:
        raise HTTPException(422, "Dataset name is blank")
    with engine.begin() as conn:
        dataset, created = save_dataset(conn, name, rows, email)
        state = dataset_state(conn, dataset["id"])
    return JSONResponse({"dataset": {**jsonable_encoder(dataset), "lineage_id": state["lineage_id"],
                                     "revision": state["revision"], "origin": state["origin"]},
                         "created": created},
                        status_code=201 if created else 200)
