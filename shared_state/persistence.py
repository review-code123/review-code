from __future__ import annotations

import json
import logging
import os
import threading
import traceback
from contextlib import contextmanager
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from shared_state.models import SharedDecisionState

_logger = logging.getLogger("shared_state.persistence")
if not _logger.handlers:
    _logger.addHandler(logging.NullHandler())

_JSONL_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "shared_state_trace.jsonl",
)

_JSONL_LOCKS_GUARD = threading.Lock()
_JSONL_LOCKS: dict = {}


def _get_path_lock(path: str) -> threading.RLock:
    key = os.path.abspath(path)
    with _JSONL_LOCKS_GUARD:
        lock = _JSONL_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _JSONL_LOCKS[key] = lock
        return lock


class SharedStatePersistence:
    def __init__(self, jsonl_path: Optional[str] = None):
        self._jsonl_path = jsonl_path or _JSONL_PATH

    @contextmanager
    def _jsonl_lock(self, path: str):
        with _get_path_lock(path), open(str(path) + ".lock", "a+") as lock_fh:
            if os.name == "nt":
                import msvcrt
                lock_fh.seek(0)
                msvcrt.locking(lock_fh.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                if os.name == "nt":
                    lock_fh.seek(0)
                    msvcrt.locking(lock_fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)

    def save_snapshot(self, shared_state: "SharedDecisionState") -> bool:
        try:
            snapshot_dict = shared_state.to_dict()
        except Exception:
            _logger.error("SharedStatePersistence: to_dict() failed: %s",
                          traceback.format_exc())
            return False

        if self._save_to_db(snapshot_dict):
            return True

        return self._save_to_jsonl(snapshot_dict)

    def save_snapshot_conditional(
        self,
        shared_state: "SharedDecisionState",
        expected_parent_version: Optional[int],
    ) -> str:
        try:
            snapshot_dict = shared_state.to_dict()
        except Exception:
            _logger.error("save_snapshot_conditional to_dict() failed: %s",
                          traceback.format_exc())
            return "failed"

        state_id = snapshot_dict.get("state_id")
        if not state_id:
            return "failed"
        if expected_parent_version is not None and snapshot_dict.get("version") != expected_parent_version + 1:
            return "version_conflict"
        try:
            from shared_state.models import safe_json_value
            with self._jsonl_lock(self._jsonl_path):
                latest = self._jsonl_latest_version(state_id)
                if latest is not None and (expected_parent_version is None or latest > expected_parent_version):
                    return "version_conflict"
                if latest is not None and latest == expected_parent_version:
                    local = self._load_from_jsonl(state_id)
                    database = self._load_from_db(state_id)
                    if database is not None and database.version == latest:
                        if local is None or local.to_dict() != database.to_dict():
                            return "version_conflict"
                try:
                    from cloud_server.data_bridge import save_snapshot_if_parent_current
                    outcome = save_snapshot_if_parent_current(
                        state_id=state_id, expected_parent_version=expected_parent_version,
                        snapshot_dict=snapshot_dict,
                    )
                    if outcome in ("saved", "version_conflict"):
                        return outcome
                except Exception:
                    _logger.debug("DB conditional save unavailable, trying JSONL", exc_info=True)
                if latest is not None and expected_parent_version is not None and latest != expected_parent_version:
                    return "version_conflict"
                safe_dict = safe_json_value(snapshot_dict)
                line = json.dumps(safe_dict, ensure_ascii=False)
                with open(self._jsonl_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            return "saved"
        except Exception:
            _logger.error("save_snapshot_conditional JSONL fallback failed: %s",
                          traceback.format_exc())
            return "failed"

    def _jsonl_latest_version(self, state_id: Optional[str]) -> Optional[int]:
        if not state_id:
            return None
        try:
            if not os.path.isfile(self._jsonl_path):
                return None
            best: Optional[int] = None
            with open(self._jsonl_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        d = json.loads(line)
                    except Exception:
                        continue
                    if isinstance(d, dict) and d.get("state_id") == state_id:
                        v = int(d.get("version", -1))
                        if best is None or v > best:
                            best = v
            return best
        except Exception:
            return None

    def load_latest_snapshot(self, state_id: str) -> Optional["SharedDecisionState"]:
        try:
            with self._jsonl_lock(self._jsonl_path):
                database = self._load_from_db(state_id)
                local = self._load_from_jsonl(state_id)
        except (OSError, ValueError, TypeError, KeyError):
            _logger.exception("Could not read a consistent snapshot for %s", state_id)
            return None
        if database is None:
            return local
        if local is None or database.version > local.version:
            return database
        if local.version > database.version:
            return local
        if local.to_dict() != database.to_dict():
            _logger.error("Conflicting snapshots for state %s at version %s", state_id, local.version)
            return None
        return database

    def _save_to_db(self, snapshot_dict: dict) -> bool:
        try:
            from cloud_server.data_bridge import save_shared_state_snapshot
            return save_shared_state_snapshot(snapshot_dict)
        except Exception:
            _logger.debug("DB save failed, falling back to JSONL: %s",
                          traceback.format_exc())
            return False

    def _save_to_jsonl(self, snapshot_dict: dict) -> bool:
        try:
            from shared_state.models import safe_json_value
            safe_dict = safe_json_value(snapshot_dict)
            line = json.dumps(safe_dict, ensure_ascii=False)
            with self._jsonl_lock(self._jsonl_path):
                if self._jsonl_version_exists(
                    snapshot_dict.get("state_id"),
                    snapshot_dict.get("version"),
                ):
                    return True
                with open(self._jsonl_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            return True
        except Exception:
            _logger.error("JSONL save failed: %s", traceback.format_exc())
            return False

    def _jsonl_version_exists(self, state_id, version) -> bool:
        if not state_id or version is None:
            return False
        try:
            if not os.path.isfile(self._jsonl_path):
                return False
            want_v = int(version)
            with open(self._jsonl_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        d = json.loads(line)
                    except Exception:
                        continue
                    if (isinstance(d, dict)
                            and d.get("state_id") == state_id
                            and int(d.get("version", -1)) == want_v):
                        return True
            return False
        except Exception:
            return False

    def _load_from_db(self, state_id: str) -> Optional["SharedDecisionState"]:
        try:
            from cloud_server.data_bridge import load_latest_shared_state_snapshot
            row = load_latest_shared_state_snapshot(state_id)
            if row is None:
                return None
            state_json = row.get("state_json")
            if isinstance(state_json, str):
                state_dict = json.loads(state_json)
            elif isinstance(state_json, dict):
                state_dict = state_json
            else:
                state_dict = dict(row)
            from shared_state.models import SharedDecisionState
            snapshot = SharedDecisionState.from_dict(state_dict)
            if (snapshot.state_id != state_id or
                    ("state_version" in row and snapshot.version != int(row["state_version"]))):
                raise ValueError("Snapshot identity or version mismatch")
            return snapshot
        except (ValueError, TypeError, KeyError):
            raise
        except Exception:
            _logger.debug("DB load failed, falling back to JSONL: %s",
                          traceback.format_exc())
            return None

    def _load_from_jsonl(self, state_id: str) -> Optional["SharedDecisionState"]:
        try:
            if not os.path.isfile(self._jsonl_path):
                return None
            best: Optional[dict] = None
            best_version: int = -1
            conflict = False
            with open(self._jsonl_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        d = json.loads(line)
                    except Exception:
                        continue
                    if isinstance(d, dict) and d.get("state_id") == state_id:
                        version = int(d.get("version", -1))
                        if version > best_version:
                            best_version, best, conflict = version, d, False
                        elif version == best_version and d != best:
                            conflict = True
            if conflict:
                raise ValueError("Conflicting snapshot versions in local history")
            if best is None:
                return None
            from shared_state.models import SharedDecisionState
            return SharedDecisionState.from_dict(best)
        except (ValueError, TypeError, KeyError, OSError):
            raise
        except Exception:
            _logger.error("JSONL load failed for state_id=%s: %s",
                          state_id, traceback.format_exc())
            return None

    def find_state_by_session_or_task(
        self,
        session_id: Optional[str] = None,
        task_id: Optional[str] = None,
        machine_id: Optional[str] = None,
        plot_id: Optional[str] = None,
    ) -> Optional["SharedDecisionState"]:
        result = self._find_from_db(session_id, task_id, machine_id, plot_id)
        if result is None:
            result = self._find_from_jsonl(session_id, task_id, machine_id, plot_id)
        return self.load_latest_snapshot(result.state_id) if result is not None else None

    def find_state_id_by_context(
        self,
        session_id: Optional[str] = None,
        task_id: Optional[str] = None,
        machine_id: Optional[str] = None,
        plot_id: Optional[str] = None,
    ) -> Optional[str]:
        try:
            from cloud_server.data_bridge import find_shared_state_id_by_context
            resolved = find_shared_state_id_by_context(
                session_id=session_id,
                task_id=task_id,
                machine_id=machine_id,
                plot_id=plot_id,
            )
            if resolved:
                return str(resolved)
        except Exception:
            _logger.debug(
                "find_state_id_by_context DB lookup failed: %s",
                traceback.format_exc(),
            )
        try:
            resolved = self._resolve_state_id_from_link_jsonl(
                session_id, task_id, machine_id, plot_id
            )
            return str(resolved) if resolved else None
        except Exception:
            return None

    def save_unassociated_feedback(
        self,
        feedback: dict,
        received_at: Optional[str] = None,
        lookup_keys: Optional[dict] = None,
    ) -> bool:
        _unassoc_path = os.path.join(
            os.path.dirname(self._jsonl_path),
            "shared_state_unassociated_feedback.jsonl",
        )
        try:
            from shared_state.models import safe_json_value
            record = {
                "received_at": received_at or __import__("datetime").datetime.utcnow().strftime(
                    "%Y-%m-%dT%H:%M:%SZ"
                ),
                "lookup_keys": lookup_keys or {},
                "feedback": safe_json_value(feedback),
            }
            line = json.dumps(record, ensure_ascii=False)
            with self._jsonl_lock(_unassoc_path):
                with open(_unassoc_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            return True
        except Exception:
            _logger.error("save_unassociated_feedback failed: %s", traceback.format_exc())
            return False

    def _unassociated_path(self) -> str:
        return os.path.join(
            os.path.dirname(self._jsonl_path),
            "shared_state_unassociated_feedback.jsonl",
        )

    def load_unassociated_feedback(self) -> list:
        path = self._unassociated_path()
        records: list = []
        try:
            if not os.path.isfile(path):
                return records
            with self._jsonl_lock(path):
                with open(path, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            d = json.loads(line)
                        except Exception:
                            continue
                        if isinstance(d, dict):
                            records.append(d)
        except Exception:
            _logger.error(
                "load_unassociated_feedback failed: %s", traceback.format_exc()
            )
        return records

    def rewrite_unassociated_feedback(self, remaining_records: list) -> bool:
        path = self._unassociated_path()
        try:
            with self._jsonl_lock(path):
                tmp_path = path + ".tmp"
                with open(tmp_path, "w", encoding="utf-8") as f:
                    for rec in (remaining_records or []):
                        if not isinstance(rec, dict):
                            continue
                        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                os.replace(tmp_path, path)
            return True
        except Exception:
            _logger.error(
                "rewrite_unassociated_feedback failed: %s", traceback.format_exc()
            )
            return False

    def save_context_link(
        self,
        state_id: str,
        session_id: Optional[str] = None,
        task_id: Optional[str] = None,
        machine_id: Optional[str] = None,
        plot_id: Optional[str] = None,
        state_version: Optional[int] = None,
    ) -> bool:
        if not state_id:
            return False

        try:
            from cloud_server.data_bridge import save_shared_state_context_links
            if save_shared_state_context_links(
                state_id=state_id,
                source_session_id=session_id,
                task_id=task_id,
                machine_id=machine_id,
                plot_id=plot_id,
                state_version=state_version,
            ):
                return True
        except Exception:
            _logger.debug("DB context-link save failed, falling back to JSONL: %s",
                          traceback.format_exc())

        _link_path = os.path.join(
            os.path.dirname(self._jsonl_path),
            "shared_state_context_links.jsonl",
        )
        try:
            record = {
                "created_at": __import__("datetime").datetime.utcnow().strftime(
                    "%Y-%m-%dT%H:%M:%SZ"
                ),
                "state_id": str(state_id),
                "source_session_id": str(session_id) if session_id is not None else None,
                "task_id": str(task_id) if task_id is not None else None,
                "machine_id": str(machine_id) if machine_id is not None else None,
                "plot_id": str(plot_id) if plot_id is not None else None,
                "state_version": int(state_version) if state_version is not None else None,
            }
            line = json.dumps(record, ensure_ascii=False)
            with self._jsonl_lock(_link_path):
                with open(_link_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            return True
        except Exception:
            _logger.error("save_context_link JSONL fallback failed: %s",
                          traceback.format_exc())
            return False

    def _find_from_db(
        self,
        session_id: Optional[str],
        task_id: Optional[str],
        machine_id: Optional[str],
        plot_id: Optional[str],
    ) -> Optional["SharedDecisionState"]:
        try:
            from cloud_server.data_bridge import get_db_bridge

            resolved_state_id: Optional[str] = None
            try:
                from cloud_server.data_bridge import find_shared_state_id_by_context
                resolved_state_id = find_shared_state_id_by_context(
                    session_id=session_id,
                    task_id=task_id,
                    machine_id=machine_id,
                    plot_id=plot_id,
                )
            except Exception:
                resolved_state_id = None

            bridge = get_db_bridge()
            with bridge.get_connection() as conn:
                with conn.cursor() as cur:
                    if resolved_state_id:
                        cur.execute(
                            "SELECT state_json FROM shared_state_snapshots "
                            "WHERE state_id=%s "
                            "ORDER BY state_version DESC LIMIT 1",
                            (str(resolved_state_id),),
                        )
                    elif session_id:
                        cur.execute(
                            "SELECT state_json FROM shared_state_snapshots "
                            "WHERE source_session_id=%s "
                            "ORDER BY state_version DESC LIMIT 1",
                            (str(session_id),),
                        )
                    elif task_id or machine_id or plot_id:
                        search_term = str(task_id or machine_id or plot_id)
                        cur.execute(
                            "SELECT state_json FROM shared_state_snapshots "
                            "WHERE state_json LIKE %s "
                            "ORDER BY state_version DESC LIMIT 1",
                            (f"%{search_term}%",),
                        )
                    else:
                        return None
                    row = cur.fetchone()
                    if not row:
                        return None
                    raw = row.get("state_json")
                    if isinstance(raw, str):
                        import json as _j
                        state_dict = _j.loads(raw)
                    elif isinstance(raw, dict):
                        state_dict = raw
                    else:
                        return None
                    from shared_state.models import SharedDecisionState
                    return SharedDecisionState.from_dict(state_dict)
        except Exception:
            _logger.debug("DB find failed: %s", traceback.format_exc())
            return None

    def _find_from_jsonl(
        self,
        session_id: Optional[str],
        task_id: Optional[str],
        machine_id: Optional[str],
        plot_id: Optional[str],
    ) -> Optional["SharedDecisionState"]:
        try:
            if not os.path.isfile(self._jsonl_path):
                return None

            resolved_state_id = self._resolve_state_id_from_link_jsonl(
                session_id, task_id, machine_id, plot_id
            )

            best: Optional[dict] = None
            best_version: int = -1
            with open(self._jsonl_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        d = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(d, dict):
                        continue
                    match = False
                    if resolved_state_id and d.get("state_id") == str(resolved_state_id):
                        match = True
                    elif session_id and d.get("source_session_id") == str(session_id):
                        match = True
                    elif task_id and str(task_id) in json.dumps(d, ensure_ascii=False):
                        match = True
                    elif machine_id and str(machine_id) in json.dumps(d, ensure_ascii=False):
                        match = True
                    elif plot_id and str(plot_id) in json.dumps(d, ensure_ascii=False):
                        match = True
                    if match:
                        version = int(d.get("version", -1))
                        if version > best_version:
                            best_version = version
                            best = d
            if best is None:
                return None
            from shared_state.models import SharedDecisionState
            return SharedDecisionState.from_dict(best)
        except Exception:
            _logger.error("JSONL find failed: %s", traceback.format_exc())
            return None

    def _resolve_state_id_from_link_jsonl(
        self,
        session_id: Optional[str],
        task_id: Optional[str],
        machine_id: Optional[str],
        plot_id: Optional[str],
    ) -> Optional[str]:
        _link_path = os.path.join(
            os.path.dirname(self._jsonl_path),
            "shared_state_context_links.jsonl",
        )
        try:
            if not os.path.isfile(_link_path):
                return None
            by_session = by_task = by_mt = by_machine = by_plot = None
            with open(_link_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        r = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(r, dict):
                        continue
                    sid = r.get("state_id")
                    if not sid:
                        continue
                    if session_id and r.get("source_session_id") == str(session_id):
                        by_session = sid
                    if task_id and r.get("task_id") == str(task_id):
                        by_task = sid
                    if (machine_id and task_id
                            and r.get("machine_id") == str(machine_id)
                            and r.get("task_id") == str(task_id)):
                        by_mt = sid
                    if machine_id and r.get("machine_id") == str(machine_id):
                        by_machine = sid
                    if plot_id and r.get("plot_id") == str(plot_id):
                        by_plot = sid
            try:
                from scheduling.alns_channel import _strict_gate_enabled
                if _strict_gate_enabled():
                    return by_session or by_mt or by_task or by_machine or by_plot
            except Exception:
                pass
            return by_session or by_task or by_mt or by_machine or by_plot
        except Exception:
            _logger.debug("link JSONL resolve failed: %s", traceback.format_exc())
            return None
