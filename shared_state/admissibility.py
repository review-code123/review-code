from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

_logger = logging.getLogger("shared_state.admissibility")
if not _logger.handlers:
    _logger.addHandler(logging.NullHandler())


@dataclass
class AdmissibilityResult:
    action_id: str = ""
    gamma: Optional[int] = None
    date_allowed: Optional[bool] = None
    environment_allowed: Optional[bool] = None
    resource_allowed: Optional[bool] = None
    machine_allowed: Optional[bool] = None
    dependency_allowed: Optional[bool] = None
    timing_allowed: Optional[bool] = None
    existing_allowed: Optional[bool] = None
    existing_decision: Optional[str] = None
    decision_source: Optional[str] = None
    reasons: List[str] = field(default_factory=list)
    source_fields: List[str] = field(default_factory=list)
    created_at: str = field(
        default_factory=lambda: datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    )

    def to_dict(self) -> Dict:
        return dataclasses.asdict(self)


def evaluate_admissibility(
    action_id: str,
    existing_allowed: Optional[bool],
    existing_decision: Optional[str] = None,
    date_allowed: Optional[bool] = None,
    environment_allowed: Optional[bool] = None,
    resource_allowed: Optional[bool] = None,
    machine_allowed: Optional[bool] = None,
    dependency_allowed: Optional[bool] = None,
    timing_allowed: Optional[bool] = None,
    reasons: Optional[List[str]] = None,
    source_fields: Optional[List[str]] = None,
    decision_source: Optional[str] = None,
    require_conjunction: bool = True,
    strict_admission: bool = False,
) -> AdmissibilityResult:
    result = AdmissibilityResult(action_id=action_id or "")
    result.existing_allowed = existing_allowed
    result.existing_decision = str(existing_decision) if existing_decision is not None else None
    result.decision_source = decision_source
    result.date_allowed = date_allowed
    result.environment_allowed = environment_allowed
    result.resource_allowed = resource_allowed
    result.machine_allowed = machine_allowed
    result.dependency_allowed = dependency_allowed
    result.timing_allowed = timing_allowed
    result.reasons = list(reasons) if reasons else []
    result.source_fields = list(source_fields) if source_fields else []

    required = {"activation": existing_allowed, "date": date_allowed,
                "environment": environment_allowed, "dependency": dependency_allowed,
                "timing": timing_allowed}
    missing = [name for name, value in required.items() if value is not True]
    gamma = int(not missing)
    if missing:
        result.reasons.append("缺少或未满足准入条件：" + ", ".join(missing))

    result.gamma = gamma
    return result


def collect_existing_alns_constraints(
    state: Dict[str, Any],
    operation_type: Optional[str] = None,
    shared_state: Optional[Any] = None,
) -> Dict[str, Any]:
    constraints: Dict[str, Any] = {
        "operation_type": None,
        "current_date": None,
        "operation_stage": None,
        "date_allowed": None,
        "environment_allowed": None,
        "resource_allowed": None,
        "machine_allowed": None,
        "dependency_allowed": None,
        "timing_allowed": None,
        "existing_decision": None,
        "reasons": [],
        "source_fields": [],
        "machine_state": None,
        "material_state": None,
        "action_set": None,
    }
    try:
        if not isinstance(state, dict):
            return constraints

        constraints["operation_type"] = operation_type or state.get("operation_type")
        constraints["current_date"] = state.get("current_date")
        constraints["operation_stage"] = state.get("operation_stage")

        _date = state.get("is_work_date")
        _env = state.get("can_proceed_farming")
        constraints["date_allowed"] = _date if isinstance(_date, bool) else None
        constraints["environment_allowed"] = _env if isinstance(_env, bool) else None

        for key, field_name in (
            ("resource_allowed", "resource_allowed"),
            ("machine_allowed", "machine_allowed"),
            ("dependency_allowed", "dependency_allowed"),
            ("timing_allowed", "timing_allowed"),
        ):
            _val = state.get(field_name)
            if isinstance(_val, bool):
                constraints[key] = _val

        _decision = state.get("work_status")
        constraints["existing_decision"] = (
            str(_decision) if _decision is not None else None
        )

        _aset = state.get("round_action_set")
        if isinstance(_aset, (list, tuple)) and _aset:
            _norm_aset = []
            for _entry in _aset:
                if isinstance(_entry, dict) and _entry.get("task_type"):
                    _pid = _entry.get("plot_id")
                    _norm_aset.append({
                        "plot_id": _pid if _pid is not None else None,
                        "task_type": str(_entry.get("task_type")),
                    })
            if _norm_aset:
                constraints["action_set"] = _norm_aset

        _snap = state.get("admissibility_snapshot")
        if isinstance(_snap, dict):
            _reasons = _snap.get("reasons")
            if isinstance(_reasons, list):
                constraints["reasons"] = list(_reasons)
            _src = _snap.get("source_fields")
            if isinstance(_src, list):
                constraints["source_fields"] = list(_src)

        if shared_state is not None:
            from shared_state.executability import fixed_visits
            constraints["fixed_visits"] = fixed_visits(shared_state)
            try:
                _m = getattr(shared_state, "M", None)
                if _m is not None and hasattr(_m, "to_dict"):
                    constraints["machine_state"] = _m.to_dict()
            except Exception:
                constraints["machine_state"] = None
            try:
                _r = getattr(shared_state, "R", None)
                if _r is not None and hasattr(_r, "to_dict"):
                    constraints["material_state"] = _r.to_dict()
            except Exception:
                constraints["material_state"] = None
    except Exception:
        return constraints

    return constraints
