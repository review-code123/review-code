from __future__ import annotations

import logging
import threading
import time
import traceback
from typing import Any, Callable, Dict, List, Optional

_logger = logging.getLogger("shared_state.async_replan_bridge")
if not _logger.handlers:
    _logger.addHandler(logging.NullHandler())


def _strict() -> bool:
    try:
        from scheduling.alns_channel import _strict_gate_enabled
        return bool(_strict_gate_enabled())
    except Exception:
        return True


_RUNNER_LOCK = threading.Lock()
_replan_runner: Optional[Callable[[str], Any]] = None

_INFLIGHT_LOCK = threading.Lock()
_inflight_states: set = set()
_pending_rerun_states: set = set()


def set_replan_runner(runner: Optional[Callable[[str], Any]]) -> None:
    global _replan_runner
    try:
        with _RUNNER_LOCK:
            _replan_runner = runner
    except Exception:
        _logger.debug("set_replan_runner failed: %s", traceback.format_exc())


def get_replan_runner() -> Optional[Callable[[str], Any]]:
    try:
        with _RUNNER_LOCK:
            return _replan_runner
    except Exception:
        return None


def _extract_keys(feedback: Optional[Dict[str, Any]]) -> Dict[str, Optional[str]]:
    keys: Dict[str, Optional[str]] = {
        "session_id": None,
        "task_id": None,
        "machine_id": None,
        "plot_id": None,
    }
    try:
        if not isinstance(feedback, dict):
            return keys
        sources: List[Dict[str, Any]] = [feedback]
        for _nk in ("task_info", "current_task", "task_complete"):
            _nested = feedback.get(_nk)
            if isinstance(_nested, dict):
                sources.append(_nested)

        def _first(*names: str) -> Optional[Any]:
            for src in sources:
                for n in names:
                    v = src.get(n)
                    if v is not None:
                        return v
            return None

        sid = _first("session_id", "source_session_id")
        task_id = _first("task_id", "taskId", "current_task_id")
        machine_id = _first("machine_id", "machineId", "agent_id")
        plot_id = _first("plot_id", "plotId", "current_plot_id", "field_id")
        if sid is not None:
            keys["session_id"] = str(sid)
        if task_id is not None:
            keys["task_id"] = str(task_id)
        if machine_id is not None:
            keys["machine_id"] = str(machine_id)
        if plot_id is not None:
            keys["plot_id"] = str(plot_id)
    except Exception:
        _logger.debug("_extract_keys failed: %s", traceback.format_exc())
    return keys


def _extract_state_version(feedback: Optional[Dict[str, Any]]) -> Optional[int]:
    try:
        if not isinstance(feedback, dict):
            return None
        sources: List[Dict[str, Any]] = [feedback]
        for _nk in ("task_info", "current_task", "task_complete"):
            _nested = feedback.get(_nk)
            if isinstance(_nested, dict):
                sources.append(_nested)
        for src in sources:
            for name in ("state_version", "shared_state_version", "version"):
                v = src.get(name)
                if v is None:
                    continue
                try:
                    return int(v)
                except (TypeError, ValueError):
                    continue
        return None
    except Exception:
        _logger.debug("_extract_state_version failed: %s", traceback.format_exc())
        return None


def _latest_snapshot_version(persistence: Any, state_id: str) -> Optional[int]:
    try:
        loader = getattr(persistence, "load_latest_snapshot", None)
        if loader is None:
            return None
        snap = loader(str(state_id))
        if snap is None:
            return None
        _v = getattr(snap, "version", None)
        if _v is None:
            return None
        try:
            return int(_v)
        except (TypeError, ValueError):
            return None
    except Exception:
        _logger.debug("_latest_snapshot_version failed: %s", traceback.format_exc())
        return None


def _machine_bound_to_state(
    persistence: Any,
    state_id: str,
    machine_id: Optional[str],
) -> bool:
    try:
        if not machine_id:
            return True
        try:
            _strict_on = _strict()
        except Exception:
            _strict_on = True
        _cannot_confirm = False if _strict_on else True
        loader = getattr(persistence, "load_latest_snapshot", None)
        if loader is None:
            return _cannot_confirm
        snap = loader(str(state_id))
        if snap is None:
            return _cannot_confirm
        _m = getattr(snap, "M", None)
        assign_rec = getattr(_m, "task_assignment", None) if _m is not None else None
        assignments = getattr(assign_rec, "value", None) if assign_rec is not None else None
        if not isinstance(assignments, list) or not assignments:
            return _cannot_confirm
        want = str(machine_id)
        for a in assignments:
            if isinstance(a, dict) and str(a.get("machine_id")) == want:
                return True
        return False
    except Exception:
        _logger.debug("_machine_bound_to_state failed: %s", traceback.format_exc())
        try:
            return False if _strict() else True
        except Exception:
            return True


def resolve_state_id_strict(
    persistence: Any,
    feedback: Optional[Dict[str, Any]],
    session_id: Optional[str] = None,
) -> Optional[str]:
    try:
        if persistence is None:
            return None
        keys = _extract_keys(feedback)
        if session_id and not keys.get("session_id"):
            keys["session_id"] = str(session_id)

        finder = getattr(persistence, "find_state_id_by_context", None)
        if finder is None:
            return None
        candidate = finder(
            session_id=keys.get("session_id"),
            task_id=keys.get("task_id"),
            machine_id=keys.get("machine_id"),
            plot_id=keys.get("plot_id"),
        )
        if not candidate:
            return None
        candidate = str(candidate)

        if not _machine_bound_to_state(persistence, candidate, keys.get("machine_id")):
            _logger.info(
                "resolve_state_id_strict: rejected stale link machine=%s -> "
                "state=%s (machine not in current assignment)",
                keys.get("machine_id"), candidate,
            )
            return None

        _fb_version = _extract_state_version(feedback)
        if _fb_version is not None:
            try:
                _strict_on = _strict()
            except Exception:
                _strict_on = True
            if _strict_on:
                _cand_version = _latest_snapshot_version(persistence, candidate)
                if _cand_version is not None and _cand_version < _fb_version:
                    _logger.info(
                        "resolve_state_id_strict: rejected candidate state=%s "
                        "(latest version %s < feedback state_version %s)",
                        candidate, _cand_version, _fb_version,
                    )
                    return None
        return candidate
    except Exception:
        _logger.debug("resolve_state_id_strict failed: %s", traceback.format_exc())
        return None


def replay_unassociated_feedback(persistence: Any) -> Dict[str, int]:
    stats = {"total": 0, "replayed": 0, "remaining": 0}
    try:
        if not _strict():
            return stats
        if persistence is None:
            return stats
        loader = getattr(persistence, "load_unassociated_feedback", None)
        rewriter = getattr(persistence, "rewrite_unassociated_feedback", None)
        if loader is None or rewriter is None:
            return stats

        records = loader() or []
        stats["total"] = len(records)
        if not records:
            return stats

        remaining: List[Dict[str, Any]] = []
        _to_replan: List[str] = []
        for rec in records:
            if not isinstance(rec, dict):
                continue
            feedback = rec.get("feedback")
            if not isinstance(feedback, dict):
                remaining.append(rec)
                continue
            lookup = rec.get("lookup_keys") if isinstance(rec.get("lookup_keys"), dict) else {}
            sess = lookup.get("session_id")

            state_id = resolve_state_id_strict(persistence, feedback, sess)
            if not state_id:
                remaining.append(rec)
                continue

            applied = _apply_feedback_to_state(persistence, state_id, feedback, sess)
            if applied:
                stats["replayed"] += 1
                if state_id not in _to_replan:
                    _to_replan.append(str(state_id))
            else:
                remaining.append(rec)

        stats["remaining"] = len(remaining)
        rewriter(remaining)

        for _sid in _to_replan:
            try:
                request_async_replan(_sid, reason="unassociated_replay")
            except Exception:
                _logger.debug(
                    "replay_unassociated_feedback: request_async_replan failed "
                    "for state=%s: %s", _sid, traceback.format_exc(),
                )
        return stats
    except Exception:
        _logger.debug("replay_unassociated_feedback failed: %s", traceback.format_exc())
        return stats


def _apply_feedback_to_state(
    persistence: Any,
    state_id: str,
    feedback: Dict[str, Any],
    session_id: Optional[str],
) -> bool:
    try:
        from shared_state.manager import SharedStateManager, get_manager

        mgr = None
        try:
            if session_id:
                cand = get_manager(str(session_id))
                if cand is not None and cand.matches_context(shared_state_id=str(state_id)):
                    mgr = cand
        except Exception:
            mgr = None

        if mgr is None:
            _strict_on = True
            try:
                _strict_on = _strict()
            except Exception:
                _strict_on = True
            if _strict_on and state_id and persistence is not None:
                try:
                    loader = getattr(persistence, "load_latest_snapshot", None)
                    _snap = loader(str(state_id)) if loader is not None else None
                    if _snap is not None:
                        mgr = SharedStateManager(
                            initial_master_state={},
                            state_id=str(state_id),
                            persistence=persistence,
                            _restored_state=_snap,
                            owns_state=True,
                        )
                except Exception:
                    mgr = None

        if mgr is None:
            mgr = SharedStateManager(
                initial_master_state={},
                state_id="",
                persistence=persistence,
                owns_state=False,
            )
        _outcome = mgr.record_feedback_with_context(feedback, session_id)
        return str(_outcome) == "applied"
    except Exception:
        _logger.debug("_apply_feedback_to_state failed: %s", traceback.format_exc())
        return False


def request_async_replan(
    state_id: str,
    reason: Optional[str] = None,
    block: bool = False,
) -> bool:
    try:
        if not _strict():
            return False
        if not state_id:
            return False
        runner = get_replan_runner()
        if runner is None:
            _logger.debug("request_async_replan: no runner registered; skipping")
            return False

        sid = str(state_id)
        with _INFLIGHT_LOCK:
            if sid in _inflight_states:
                _pending_rerun_states.add(sid)
                _logger.debug(
                    "request_async_replan: state=%s already in flight; "
                    "marked pending rerun", sid,
                )
                return False
            _inflight_states.add(sid)
            _pending_rerun_states.discard(sid)

        def _run() -> None:
            try:
                runner(sid)
            except Exception:
                _logger.debug(
                    "request_async_replan runner failed for state=%s: %s",
                    sid, traceback.format_exc(),
                )
            finally:
                _needs_rerun = False
                with _INFLIGHT_LOCK:
                    _inflight_states.discard(sid)
                    if sid in _pending_rerun_states:
                        _pending_rerun_states.discard(sid)
                        _needs_rerun = True
                if _needs_rerun:
                    try:
                        request_async_replan(sid, reason="pending_rerun")
                    except Exception:
                        _logger.debug(
                            "request_async_replan pending-rerun re-dispatch "
                            "failed for state=%s: %s", sid, traceback.format_exc(),
                        )

        if block:
            _run()
            return True
        t = threading.Thread(
            target=_run,
            name=f"async-replan-{sid}",
            daemon=True,
        )
        t.start()
        return True
    except Exception:
        _logger.debug("request_async_replan failed: %s", traceback.format_exc())
        try:
            with _INFLIGHT_LOCK:
                _inflight_states.discard(str(state_id))
        except Exception:
            pass
        return False


class AsyncReplanListener:
    def __init__(
        self,
        persistence: Any,
        interval_seconds: float = 5.0,
        pending_states_provider: Optional[Callable[[], List[str]]] = None,
    ):
        self._persistence = persistence
        self._interval = max(0.5, float(interval_seconds))
        self._pending_states_provider = pending_states_provider
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> bool:
        try:
            if not _strict():
                return False
            if self._persistence is None:
                return False
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop,
                name="async-replan-listener",
                daemon=True,
            )
            self._thread.start()
            return True
        except Exception:
            _logger.debug("AsyncReplanListener.start failed: %s", traceback.format_exc())
            return False

    def stop(self, join_timeout: float = 2.0) -> None:
        try:
            self._stop.set()
            if self._thread is not None:
                self._thread.join(timeout=max(0.0, float(join_timeout)))
        except Exception:
            _logger.debug("AsyncReplanListener.stop failed: %s", traceback.format_exc())

    def tick(self) -> Dict[str, int]:
        stats = {"total": 0, "replayed": 0, "remaining": 0}
        try:
            if not _strict():
                return stats
            stats = replay_unassociated_feedback(self._persistence)
            if self._pending_states_provider is not None:
                try:
                    pending = self._pending_states_provider() or []
                except Exception:
                    pending = []
                for sid in pending:
                    if not sid:
                        continue
                    request_async_replan(str(sid), reason="async_listener")
        except Exception:
            _logger.debug("AsyncReplanListener.tick failed: %s", traceback.format_exc())
        return stats

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                _logger.debug(
                    "AsyncReplanListener._loop tick failed: %s",
                    traceback.format_exc(),
                )
            self._stop.wait(self._interval)
