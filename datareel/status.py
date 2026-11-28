"""Firestore run-status store (runs/{run_id})."""

import logging
import os
from typing import Any

from google.cloud import firestore

logger = logging.getLogger(__name__)

_db: firestore.Client | None = None


def _get_db() -> firestore.Client | None:
    global _db
    if _db is not None:
        return _db
    if not os.environ.get("GOOGLE_CLOUD_PROJECT"):
        return None
    try:
        _db = firestore.Client(project=os.environ["GOOGLE_CLOUD_PROJECT"])
        return _db
    except Exception as exc:
        logger.warning("Firestore unavailable: %s", exc)
        return None


def set_stage(run_id: str, stage: str, status: str, detail: dict[str, Any] | None = None) -> None:
    db = _get_db()
    if db is None:
        return
    payload: dict[str, Any] = {"stages": {stage: status}}
    if detail is not None:
        payload["stage_details"] = {stage: detail}
    db.collection("runs").document(run_id).set(payload, merge=True)


def set_run_data(run_id: str, data: dict[str, Any]) -> None:
    db = _get_db()
    if db is None:
        return
    db.collection("runs").document(run_id).set(data, merge=True)


def set_outputs(run_id: str, outputs: dict[str, str]) -> None:
    set_run_data(run_id, {"outputs": outputs})


def get_run(run_id: str) -> dict[str, Any] | None:
    db = _get_db()
    if db is None:
        return None
    doc = db.collection("runs").document(run_id).get()
    if not doc.exists:
        return None
    data = doc.to_dict() or {}
    if "created" in data and hasattr(data["created"], "isoformat"):
        data["created"] = data["created"].isoformat()
    return data
