"""In-memory progress state for the catalog refresh pipeline, generalized to
one independently-triggerable job per pipeline step instead of state.py's
single all-or-nothing job.

Single-user, single-process app: no DB table, no persistence across a
backend restart, mirroring state.py's tradeoff -- including last_run_at/
last_run_result, which reset to None on restart rather than surviving it.

The image downloader, thumbnail generator, embedding backfill, and logo
downloader can run alongside each other: they write separate fields/files or
only read scans. Metadata import and the "run all" combo remain exclusive,
because they change catalog structure. The running-key set enforces that
compatibility. The combo uses key "__all__" for aggregate state and
begin_substep()/finish_substep() for each individual step's state.
"""

import logging
import threading
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

logger = logging.getLogger(__name__)


@dataclass
class StepState:
    status: str = "idle"  # idle | running | done | error
    step: str | None = None  # for "__all__": which sub-step is currently running
    step_label: str | None = None
    step_index: int = 0
    total_steps: int = 0
    percent: int = 0
    sub_done: int = 0
    sub_total: int = 0
    result: dict = field(default_factory=dict)
    error: str | None = None
    last_run_at: str | None = None
    last_run_result: dict | None = None


_lock = threading.Lock()
_states: dict[str, StepState] = {}
_running_keys: set[str] = set()
_CONCURRENT_STEP_KEYS = {
    "scrape_images",
    "generate_thumbnails",
    "update_embeddings",
    "scrape_logos_symbols",
    "download_variant_icons",
}


def _get(key: str) -> StepState:
    return _states.setdefault(key, StepState())


def _recompute_percent(state: StepState) -> None:
    if state.total_steps:
        completed = max(state.step_index - 1, 0)
        fraction = (state.sub_done / state.sub_total) if state.sub_total else 0.0
        state.percent = min(99, round((completed + fraction) / state.total_steps * 100))
    elif state.sub_total:
        state.percent = min(99, round(state.sub_done / state.sub_total * 100))


def is_running(key: str) -> bool:
    with _lock:
        return _get(key).status == "running"


def is_any_running() -> bool:
    with _lock:
        return bool(_running_keys)


def get_state(key: str) -> dict:
    with _lock:
        return asdict(_get(key))


def try_start(key: str, total_steps: int = 0) -> bool:
    """Atomically start a compatible job and return whether it was accepted."""
    with _lock:
        concurrent = key in _CONCURRENT_STEP_KEYS
        if _running_keys and (
            not concurrent or not _running_keys <= _CONCURRENT_STEP_KEYS
        ):
            return False
        _states[key] = StepState(status="running", total_steps=total_steps)
        _running_keys.add(key)
    logger.info("Catalog refresh step %r: started", key)
    return True


def set_step(key: str, step_key: str, step_label: str, step_index: int) -> None:
    """Records which sub-step the "__all__" combo job is currently on."""
    with _lock:
        state = _get(key)
        state.step = step_key
        state.step_label = step_label
        state.step_index = step_index
        state.sub_done = 0
        state.sub_total = 0
        _recompute_percent(state)
    logger.info(
        "Catalog refresh: step %d/%d - %s", step_index, state.total_steps, step_label
    )


def set_sub_progress(key: str, done: int, total: int) -> None:
    with _lock:
        state = _get(key)
        state.sub_done = done
        state.sub_total = total
        _recompute_percent(state)


def begin_substep(key: str) -> None:
    """Resets one step's own state to running, without touching the shared
    busy lock -- used by the "__all__" combo job so each step's individual
    status/last-run stays accurate whether triggered standalone or via the
    combo."""
    with _lock:
        _states[key] = StepState(status="running")


def finish_substep(key: str, **result) -> None:
    with _lock:
        state = _get(key)
        state.status = "done"
        state.percent = 100
        state.result = result
        state.last_run_at = datetime.now(UTC).isoformat()
        state.last_run_result = result
    logger.info("Catalog refresh step %r: finished, result=%s", key, result)


def fail_substep(key: str, message: str) -> None:
    """Mark a combo substep failed without releasing the combo's busy lock."""
    with _lock:
        state = _get(key)
        state.status = "error"
        state.error = message
    logger.error("Catalog refresh substep %r: failed - %s", key, message)


def finish(key: str, **result) -> None:
    """Completes a standalone single-step job, or the "__all__" combo job --
    releases the shared busy lock."""
    with _lock:
        state = _get(key)
        state.status = "done"
        state.step = None
        state.step_label = None
        state.percent = 100
        state.result = result
        state.last_run_at = datetime.now(UTC).isoformat()
        state.last_run_result = result
        _running_keys.discard(key)
    logger.info("Catalog refresh step %r: finished, result=%s", key, result)


def fail(key: str, message: str) -> None:
    with _lock:
        state = _get(key)
        state.status = "error"
        state.error = message
        _running_keys.discard(key)
    logger.error("Catalog refresh step %r: failed - %s", key, message)
