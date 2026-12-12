from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List, Optional

_logger = logging.getLogger("scheduling.alns_channel")
if not _logger.handlers:
    _logger.addHandler(logging.NullHandler())


def read_alns_request(request_path: Optional[str]) -> Optional[Dict[str, Any]]:
    try:
        if not request_path or not os.path.isfile(request_path):
            return None
        with open(request_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        _logger.debug("read_alns_request failed for %s", request_path)
        return None


def _strict_gate_enabled() -> bool:
    try:
        val = str(os.environ.get("ALNS_STRICT_GATE", "")).strip().lower()
        if val in ("0", "false", "no", "off"):
            return False
        return True
    except Exception:
        return True


def request_gate_open(request: Optional[Dict[str, Any]]) -> bool:
    return bool(isinstance(request, dict) and request.get("schema") == "alns_request/v1"
                and request.get("shared_state_id") and type(request.get("state_version")) is int
                and request.get("gamma") == 1 and (request.get("constraints") or {}).get("action_set"))


def record_request_mr_snapshot(request: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(request, dict):
        return None
    try:
        snapshot = {
            "shared_state_id": request.get("shared_state_id"),
            "state_version": request.get("state_version"),
            "gamma": request.get("gamma"),
            "action_id": request.get("action_id"),
            "operation_type": request.get("operation_type"),
        }
        constraints = request.get("constraints")
        if isinstance(constraints, dict):
            snapshot["machine_state"] = constraints.get("machine_state")
            snapshot["material_state"] = constraints.get("material_state")
            snapshot["dimensions"] = {
                k: constraints.get(k)
                for k in (
                    "date_allowed", "environment_allowed", "resource_allowed",
                    "machine_allowed", "dependency_allowed", "timing_allowed",
                )
            }
        _logger.debug("ALNS request M/R snapshot: %s", snapshot)
        return snapshot
    except Exception:
        _logger.debug("record_request_mr_snapshot failed")
        return None


def derive_mr_prefilter(request: Optional[Dict[str, Any]]):
    try:
        if not isinstance(request, dict):
            return set(), set()
        constraints = request.get("constraints")
        from scheduling.resource_constraints import extract_mr_constraints
        return extract_mr_constraints(constraints)
    except Exception:
        return set(), set()


def write_alns_result(
    result_path: Optional[str],
    request: Optional[Dict[str, Any]],
    allocations: List[Dict[str, Any]],
    session_id: Optional[Any] = None,
    success: bool = True,
    horizon_fields=None,
) -> bool:
    if not result_path:
        return False
    try:
        req = request or {}
        merged: Dict[str, Any] = {}
        for alloc in (allocations or []):
            if isinstance(alloc, dict):
                try:
                    _deep_merge(merged, alloc)
                except Exception:
                    continue

        try:
            _stamp_task_ids(
                merged,
                req.get("operation_type"),
                session_id=(
                    str(session_id) if session_id is not None
                    else req.get("session_id")
                ),
                state_version=req.get("state_version"),
            )
        except Exception:
            pass

        _action_set = None
        try:
            _req_constraints = req.get("constraints")
            if isinstance(_req_constraints, dict):
                _aset = _req_constraints.get("action_set")
                if isinstance(_aset, (list, tuple)) and _aset:
                    _action_set = _json_safe(list(_aset))
        except Exception:
            _action_set = None

        payload = {
            "schema": "alns_result/v1",
            "session_id": (
                str(session_id) if session_id is not None
                else req.get("session_id")
            ),
            "shared_state_id": req.get("shared_state_id"),
            "state_version": req.get("state_version"),
            "gamma": req.get("gamma"),
            "action_id": req.get("action_id"),
            "operation_type": req.get("operation_type"),
            "action_set": _action_set,
            "goal": None,
            "success": bool(success),
            "allocation_result": _json_safe(merged),
            "horizon_fields": horizon_fields or {},
        }

        tmp_path = str(result_path) + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp_path, result_path)
        return True
    except Exception:
        _logger.debug("write_alns_result failed for %s", result_path)
        return False


def _deep_merge(dst: Dict[str, Any], src: Dict[str, Any]) -> Dict[str, Any]:
    for key, value in src.items():
        if (
            key in dst
            and isinstance(dst[key], dict)
            and isinstance(value, dict)
        ):
            _deep_merge(dst[key], value)
        else:
            dst[key] = value
    return dst


def _stamp_task_ids(
    merged: Dict[str, Any],
    operation_type: Optional[Any],
    session_id: Optional[Any] = None,
    state_version: Optional[Any] = None,
) -> None:
    op = str(operation_type) if operation_type is not None else "alns"
    sess = str(session_id) if session_id is not None else "0"
    ver = str(state_version) if state_version is not None else "0"
    if not isinstance(merged, dict):
        return
    for plot_key, tasks in merged.items():
        if not isinstance(tasks, dict):
            continue
        for task_type, task_info in tasks.items():
            if not isinstance(task_info, dict):
                continue
            if not task_info.get("task_id"):
                task_info["task_id"] = f"{op}:{sess}:{ver}:{plot_key}:{task_type}"
            task_info.setdefault("task_operation_type", op)
            task_info.setdefault("task_plot_id", plot_key)
            task_info.setdefault("task_type_name", task_type)
            task_info.setdefault("task_session_id", sess)
            task_info.setdefault("task_state_version", ver)


def _json_safe(obj: Any) -> Any:
    try:
        if isinstance(obj, dict):
            return {str(k): _json_safe(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [_json_safe(v) for v in obj]
        if isinstance(obj, (str, int, float, bool)) or obj is None:
            return obj
        return str(obj)
    except Exception:
        return None
