"""Checks run in background threads. The browser polls /api/jobs/<id> for the current step, so no request is held open
for minutes, and closing the tab never loses a report (it is saved to the account when it finishes)."""
from __future__ import annotations

import logging
import secrets
import threading
import time

import auth
import pipeline
import store
from errors import ApiError

log = logging.getLogger("aligned")
_jobs: dict = {}
_lock = threading.Lock()
_slots: threading.BoundedSemaphore | None = None
_waiting = 0


def configure(max_concurrent: int) -> None:
    global _slots
    _slots = threading.BoundedSemaphore(max_concurrent)


def _public(job: dict) -> dict:
    return {k: job[k] for k in ("id", "status", "step", "steps", "reportId", "profileId", "kind", "error", "position") if k in job}


def start(settings, user: dict, req: dict) -> dict:
    global _waiting
    with _lock:
        _cleanup()
        mine = [j for j in _jobs.values() if j["userId"] == user["id"] and j["status"] in ("queued", "running")]
        if mine:
            raise ApiError(409, "You already have a check running. Please wait for it to finish.")
        if _waiting >= settings.max_concurrent_checks * 3:
            raise ApiError(503, "Many people are checking right now. Please try again in a minute.")
        job = {"id": secrets.token_urlsafe(12), "userId": user["id"], "status": "queued", "step": "", "kind": req["kind"],
               "steps": [{"key": k, "label": label} for k, label in pipeline.steps_for(req["kind"])], "reportId": None,
               "profileId": None, "error": "",
               "created": time.time(), "position": _waiting + 1}
        _jobs[job["id"]] = job
        _waiting += 1
    threading.Thread(target=_work, args=(settings, user, req, job), name=f"check-{job['id'][:6]}", daemon=True).start()
    return _public(job)


def _work(settings, user: dict, req: dict, job: dict) -> None:
    global _waiting
    _slots.acquire()
    with _lock:
        _waiting -= 1
        job["status"], job["position"] = "running", 0

    def progress(step: str) -> None:
        with _lock:
            job["step"] = step

    is_check = req["kind"] == "check"   # only a check uses up one of the daily checks; reading a resume does not
    try:
        if is_check:
            data = pipeline.run_check(settings, req, progress)
            if data.get("cached") and auth.user_plan(store.get_user(user["id"]) or user, settings) != "free":
                store.give_back_check(user["id"])  # same profile + job again: no AI cost, does not use up a check on paid plans
            rid = store.save_report(user["id"], data, settings.retention_days)
            store.add_readiness(rid, data["score"]["overall"], *_demonstrated(data))
            with _lock:
                job.update(status="done", step="done", reportId=rid)
        else:
            parsed = pipeline.run_parse(settings, req, progress)
            pid = store.save_profile(user["id"], req["hash"], parsed, req["target"], settings.retention_days)
            with _lock:
                job.update(status="done", step="done", profileId=pid)
    except ApiError as e:
        if is_check:
            store.give_back_check(user["id"])
        with _lock:
            job.update(status="error", error=e.message)
    except Exception:  # noqa: BLE001 - never show internals to the user
        log.exception("%s failed", req["kind"])
        if is_check:
            store.give_back_check(user["id"])
        with _lock:
            job.update(status="error", error="Something went wrong on our side. Please try again.")
    finally:
        _slots.release()


def _demonstrated(data: dict) -> tuple:
    """(skills the job names that are Demonstrated, skills the job names) for the readiness line."""
    kws = data.get("keywords") or []
    return sum(1 for k in kws if k.get("label") == "Demonstrated"), len(kws)


def get(user: dict, job_id: str) -> dict:
    with _lock:
        job = _jobs.get(str(job_id))
        if not job or job["userId"] != user["id"]:
            raise ApiError(404, "This check was not found. It may have finished long ago; see My reports.")
        if job["status"] == "queued":
            ahead = sum(1 for j in _jobs.values() if j["status"] == "queued" and j["created"] < job["created"])
            job["position"] = ahead + 1
        return _public(job)


def _cleanup() -> None:
    old = time.time() - 3600
    for k in [k for k, j in _jobs.items() if j["created"] < old and j["status"] in ("done", "error")]:
        del _jobs[k]
