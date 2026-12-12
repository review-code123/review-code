from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


def safe_json_value(value: Any) -> Any:
    try:
        from shared_state.models import safe_json_value as _sjv
        return _sjv(value)
    except Exception:
        try:
            import json
            json.dumps(value)
            return value
        except Exception:
            return str(value)


_LOW_RELIABILITY = ("anomaly", "unknown")

_FRESH_TRIGGERS = ("agent_output", "machine_feedback", "correction", "init")


AUTHORIZED_READ_FIELDS: Dict[str, Dict[str, List[str]]] = {
    "master": {
        "W": ["weather_info", "weather_data"],
        "L": ["plot_config", "environment_config", "soil_data"],
        "C": ["crop_info", "growth_stage", "maturity", "pest_disease"],
        "M": ["machine_status", "machine_feedback"],
        "R": ["warehouse_inventory", "fuel_status"],
        "A": ["operation_type", "work_status", "farm_result",
              "spray_decision", "harvest_decision"],
        "H": ["past_steps", "work_history"],
    },
    "farm": {
        "W": ["weather_info", "weather_data"],
        "L": ["plot_config", "environment_config"],
        "C": ["crop_info", "growth_stage", "maturity"],
        "A": ["operation_type", "work_status", "farm_result"],
        "H": ["past_steps", "work_history"],
    },
    "environment": {
        "A": ["operation_type"],
        "W": ["weather_info", "weather_data", "weather_tool_result"],
        "L": ["soil_data", "corrected_data", "plot_config", "environment_config"],
        "C": ["pest_disease", "fitted_spray_data"],
    },
    "query": {
        "A": ["operation_type"],
        "C": ["crop_info", "growth_stage", "pest_disease", "nutrition", "maturity"],
        "K": ["rag_sources", "db_history", "market_info", "query_sources"],
    },
    "decision": {
        "W": ["weather_info", "weather_data"],
        "C": ["crop_info", "growth_stage", "pest_disease", "maturity"],
        "K": ["query_report", "market_demand", "market_info", "weather_evidence"],
        "A": ["operation_type", "spray_decision", "harvest_decision"],
    },
    "prompt_generation": {
        "C": ["crop_info", "growth_stage", "maturity"],
        "A": ["spray_decision", "harvest_decision"],
        "K": ["query_report"],
    },
    "farming_decision": {
        "A": ["date_allowed", "environment_allowed", "dependency_allowed", "timing_allowed",
              "operation_type", "work_status"],
    },
}


AUTHORIZED_WRITE_FIELDS: Dict[str, Dict[str, List[str]]] = {
    "master": {
        "A": ["management_goal", "operation_type"],
    },
    "farm": {
        "A": ["operation_type", "work_status", "farm_result"],
    },
    "environment": {
        "L": ["soil_data", "corrected_data", "environment_config"],
        "C": ["pest_disease", "fitted_spray_data"],
    },
    "query": {
        "K": ["query_report", "market_demand", "market_info", "query_sources"],
    },
    "decision": {
        "A": ["spray_decision", "harvest_decision", "work_status", "operation_type"],
    },
    "prompt_generation": {
        "L": ["environment_config"],
        "C": ["fitted_spray_data", "fitted_harvest_data"],
    },
    "farming_decision": {
        "A": ["date_allowed", "environment_allowed", "resource_allowed",
              "machine_allowed", "dependency_allowed", "timing_allowed",
              "operation_type", "work_status"],
    },
}


@dataclass
class FieldRead:
    substate: str
    field: str
    value: Any = None
    source: str = "unknown"
    timestamp: Optional[str] = None
    reliability_flag: str = "unknown"
    dependency_tags: List[str] = field(default_factory=list)
    update_trigger: str = "mirror"
    present: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "substate": self.substate,
            "field": self.field,
            "present": self.present,
            "value": safe_json_value(self.value),
            "source": self.source,
            "timestamp": self.timestamp,
            "reliability_flag": self.reliability_flag,
            "dependency_tags": list(self.dependency_tags or []),
            "update_trigger": self.update_trigger,
        }


@dataclass
class AgentReadSet:
    role: str
    read_version: int = -1
    reads: List[FieldRead] = field(default_factory=list)
    consumable: Dict[str, Any] = field(default_factory=dict)
    low_reliability_fields: List[str] = field(default_factory=list)
    missing_dependencies: List[str] = field(default_factory=list)
    version_current: bool = True
    check_passed: bool = True
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        _read_fields = [
            (f"{r.substate}.{r.field}" if r.substate else r.field)
            for r in self.reads
            if getattr(r, "present", False)
        ]
        _consumable = {k: safe_json_value(v) for k, v in (self.consumable or {}).items()}
        return {
            "role": self.role,
            "read_version": self.read_version,
            "version_current": self.version_current,
            "check_passed": self.check_passed,
            "reads": [r.to_dict() for r in self.reads],
            "read_fields": _read_fields,
            "consumable": _consumable,
            "values": _consumable,
            "low_reliability_fields": list(self.low_reliability_fields),
            "missing_dependencies": list(self.missing_dependencies),
            "notes": list(self.notes),
        }


def _resolve_state(manager_or_state: Any):
    try:
        if manager_or_state is None:
            return None
        st = getattr(manager_or_state, "shared_state", None)
        if st is not None:
            return st
        if hasattr(manager_or_state, "version") and hasattr(manager_or_state, "A"):
            return manager_or_state
    except Exception:
        return None
    return None


def _resolve_version(manager_or_state: Any, state: Any) -> int:
    try:
        v = getattr(manager_or_state, "version", None)
        if isinstance(v, int):
            return v
    except Exception:
        pass
    try:
        v = getattr(state, "version", None)
        if isinstance(v, int):
            return v
    except Exception:
        pass
    return -1


def _read_field(substate_obj: Any, field_name: str) -> Optional[FieldRead]:
    try:
        if substate_obj is None:
            return None
        record = getattr(substate_obj, field_name, None)
        if record is None:
            return None
        value = getattr(record, "value", None)
        return FieldRead(
            substate="",
            field=field_name,
            value=value,
            source=getattr(record, "source", "unknown") or "unknown",
            timestamp=getattr(record, "timestamp", None),
            reliability_flag=getattr(record, "reliability_flag", "unknown") or "unknown",
            dependency_tags=list(getattr(record, "dependency_tags", []) or []),
            update_trigger=getattr(record, "update_trigger", "mirror") or "mirror",
            present=True,
        )
    except Exception:
        return None


def _attempt_mr_consumption(state: Any, read_set: AgentReadSet) -> None:
    try:
        if not isinstance(state, dict) or read_set is None:
            return
        if str(read_set.role) != "farming_decision":
            return

        _backfill_map = {
            "R.warehouse_inventory": "warehouse_inventory",
            "R.fuel_status": "fuel_status",
            "M.machine_status": "machine_status",
            "M.machine_feedback": "machine_feedback",
            "A.operation_type": "operation_type",
            "A.work_status": "work_status",
        }

        def _is_empty(v: Any) -> bool:
            return v is None or v == "" or v == {} or v == []

        for fr in read_set.reads:
            key = f"{fr.substate}.{fr.field}"
            target = _backfill_map.get(key)
            if target is None:
                continue
            if fr.value is None:
                continue
            if _is_empty(state.get(target)):
                try:
                    state[target] = fr.value
                    read_set.notes.append(f"backfilled:{target}")
                except Exception:
                    continue
            else:
                try:
                    _old = state.get(target)
                    if _old == fr.value:
                        read_set.notes.append(f"typed_input_consistent:{target}")
                    else:
                        read_set.notes.append(f"typed_input_mismatch:{target}")
                        _strict = False
                        try:
                            from scheduling.alns_channel import _strict_gate_enabled
                            _strict = bool(_strict_gate_enabled())
                        except Exception:
                            _strict = False
                        if _strict:
                            state[target] = fr.value
                            read_set.notes.append(f"typed_input_reconciled:{target}")
                except Exception:
                    continue
    except Exception:
        try:
            read_set.notes.append("mr_consumption_error")
        except Exception:
            pass


def build_read_set(
    manager_or_state: Any,
    role: str,
    expected_parent_version: Optional[int] = None,
    strict_check: bool = False,
    consume_on_read: bool = False,
) -> AgentReadSet:
    read_set = AgentReadSet(role=str(role))
    try:
        state = _resolve_state(manager_or_state)
        if state is None:
            read_set.notes.append("shared_state_unavailable")
            read_set.check_passed = not bool(strict_check)
            return read_set

        read_set.read_version = _resolve_version(manager_or_state, state)

        from datetime import datetime, timezone
        from shared_state.executability import condition, timestamp
        when = timestamp(state.current_date) if state.current_date else datetime.now(timezone.utc)
        authorized = AUTHORIZED_READ_FIELDS.get(str(role), {})
        for substate_letter, field_names in authorized.items():
            substate_obj = getattr(state, substate_letter, None)
            for field_name in field_names:
                fr = _read_field(substate_obj, field_name)
                if fr is None:
                    continue
                fr.substate = substate_letter
                read_set.reads.append(fr)

                key = f"{substate_letter}.{field_name}"
                if not fr.dependency_tags:
                    read_set.missing_dependencies.append(key)
                if not condition(state, {"path": key}, when):
                    read_set.low_reliability_fields.append(key)
                    fr.value = None
                elif strict_check and not fr.dependency_tags:
                    fr.value = None
                else:
                    read_set.consumable[key] = fr.value

        if expected_parent_version is not None and read_set.read_version >= 0:
            read_set.version_current = (
                read_set.read_version == int(expected_parent_version)
            )
            if not read_set.version_current:
                read_set.notes.append(
                    f"version_mismatch:read={read_set.read_version}"
                    f",expected=={expected_parent_version}"
                )

        if strict_check:
            read_set.check_passed = (
                bool(read_set.consumable) and read_set.version_current
            )
        else:
            read_set.check_passed = bool(read_set.reads) and read_set.version_current

        if not read_set.reads:
            read_set.notes.append("no_authorized_fields_present")

        if consume_on_read and str(role) == "farming_decision":
            try:
                _attempt_mr_consumption(state, read_set)
            except Exception:
                try:
                    read_set.notes.append("mr_consumption_error")
                except Exception:
                    pass

    except Exception:
        try:
            read_set.notes.append("build_read_set_error")
        except Exception:
            pass
        try:
            if strict_check:
                read_set.check_passed = False
        except Exception:
            pass
    return read_set


def attach_read_context(agent_input: Any, read_set: AgentReadSet) -> Any:
    try:
        if not isinstance(agent_input, dict) or read_set is None:
            return agent_input
        _records: Dict[str, Any] = {}
        for _fr in read_set.reads:
            try:
                _k = f"{_fr.substate}.{_fr.field}" if _fr.substate else _fr.field
                _records[_k] = {
                    "value": safe_json_value(_fr.value),
                    "source": _fr.source,
                    "timestamp": _fr.timestamp,
                    "reliability_flag": _fr.reliability_flag,
                    "dependency_tags": list(_fr.dependency_tags or []),
                    "update_trigger": _fr.update_trigger,
                }
            except Exception:
                continue
        agent_input["shared_state_read"] = {
            "role": read_set.role,
            "read_version": read_set.read_version,
            "version_current": read_set.version_current,
            "check_passed": read_set.check_passed,
            "values": dict(read_set.consumable),
            "records": _records,
            "low_reliability_fields": list(read_set.low_reliability_fields),
            "missing_dependencies": list(read_set.missing_dependencies),
        }
    except Exception:
        return agent_input
    return agent_input


def format_read_context_for_agent(shared_state_read: Any) -> str:
    try:
        if not isinstance(shared_state_read, dict) or not shared_state_read:
            return ""
        lines: List[str] = []
        role = shared_state_read.get("role")
        read_version = shared_state_read.get("read_version")
        check_passed = shared_state_read.get("check_passed")
        lines.append(
            f"\n共享状态读检(shared_state_read) 角色={role} 读取版本={read_version} "
            f"读检通过={check_passed}:"
        )
        values = shared_state_read.get("values")
        if isinstance(values, dict) and values:
            for _field, _val in values.items():
                _preview = str(_val)
                _MAX = 4000
                if len(_preview) > _MAX:
                    _dropped = len(_preview) - _MAX
                    _preview = _preview[:_MAX] + f"…[已截断{_dropped}字符,完整值见typed record]"
                lines.append(f"  - {_field}: {_preview}")
        records = shared_state_read.get("records")
        if isinstance(records, dict) and records:
            for _field, _meta in records.items():
                if not isinstance(_meta, dict):
                    continue
                _src = _meta.get("source")
                _ts = _meta.get("timestamp")
                _rel = _meta.get("reliability_flag")
                _tags = _meta.get("dependency_tags")
                lines.append(
                    f"    · {_field} 来源={_src} 时间={_ts} 可靠性={_rel} 依赖={_tags}"
                )
        low = shared_state_read.get("low_reliability_fields")
        if low:
            lines.append(f"  低可靠性字段(需谨慎采信): {list(low)}")
        missing = shared_state_read.get("missing_dependencies")
        if missing:
            lines.append(f"  缺失依赖字段: {list(missing)}")
        return "\n".join(lines)
    except Exception:
        return ""


READ_SET_TRACE_KEY = "shared_state_read_sets"


def record_read_set(state: Any, read_set: AgentReadSet) -> Any:
    try:
        if not isinstance(state, dict) or read_set is None:
            return state
        trace = state.get(READ_SET_TRACE_KEY)
        if not isinstance(trace, list):
            trace = []
        trace.append(read_set.to_dict())
        state[READ_SET_TRACE_KEY] = trace
    except Exception:
        return state
    return state


def read_and_attach(
    manager_or_state: Any,
    role: str,
    agent_input: Any,
    state: Any = None,
    expected_parent_version: Optional[int] = None,
    strict_check: bool = False,
    consume_on_read: bool = False,
) -> Tuple[Any, AgentReadSet]:
    try:
        read_set = build_read_set(
            manager_or_state, role,
            expected_parent_version=expected_parent_version,
            strict_check=strict_check,
            consume_on_read=consume_on_read,
        )
        agent_input = attach_read_context(agent_input, read_set)
        if state is not None:
            record_read_set(state, read_set)
        return agent_input, read_set
    except Exception:
        _rs = AgentReadSet(role=str(role))
        try:
            _rs.notes.append("read_and_attach_error")
            if strict_check:
                _rs.check_passed = False
        except Exception:
            pass
        return agent_input, _rs


_WRITE_SOURCE_KEYS: Dict[str, Dict[str, str]] = {
    "master": {
        "A.management_goal": "management_goal_ref",
        "A.operation_type": "operation_type",
    },
    "farm": {
        "A.operation_type": "operation_type",
        "A.work_status": "work_status",
        "A.farm_result": "farm_result",
    },
    "environment": {
        "L.environment_config": "field_observations",
        "L.soil_data": "soil_data",
        "L.corrected_data": "corrected_data",
        "C.pest_disease": "pest_disease",
        "C.fitted_spray_data": "fitted_spray_data",
    },
    "query": {
        "K.query_report": "query_report",
        "K.market_demand": "market_demand",
        "K.market_info": "market_info",
        "K.query_sources": "query_sources",
    },
    "decision": {
        "A.spray_decision": "spray_decision",
        "A.harvest_decision": "harvest_decision",
        "A.work_status": "work_status",
        "A.operation_type": "operation_type",
    },
    "prompt_generation": {
        "L.environment_config": "field_observations",
        "C.fitted_spray_data": "fitted_spray_data",
        "C.fitted_harvest_data": "fitted_harvest_data",
    },
    "farming_decision": {
        "A.operation_type": "operation_type",
        "A.work_status": "work_status",
    },
}


_GLOBAL_WRITE_TARGETS: Dict[str, str] = {}
for _role_map in _WRITE_SOURCE_KEYS.values():
    for _target_path, _src_key in _role_map.items():
        _GLOBAL_WRITE_TARGETS.setdefault(_src_key, _target_path)
del _role_map, _target_path, _src_key


@dataclass
class FieldWrite:
    substate: str
    field: str
    value: Any = None
    authorized: bool = False
    present: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "substate": self.substate,
            "field": self.field,
            "authorized": self.authorized,
            "present": self.present,
        }


@dataclass
class AgentWriteSet:
    role: str
    parent_version: int = -1
    writes: List[FieldWrite] = field(default_factory=list)
    unauthorized_fields: List[str] = field(default_factory=list)
    newly_unauthorized_fields: List[str] = field(default_factory=list)
    version_consistent: bool = True
    check_passed: bool = True
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "role": self.role,
            "parent_version": self.parent_version,
            "version_consistent": self.version_consistent,
            "check_passed": self.check_passed,
            "writes": [w.to_dict() for w in self.writes],
            "unauthorized_fields": list(self.unauthorized_fields),
            "newly_unauthorized_fields": list(self.newly_unauthorized_fields),
            "notes": list(self.notes),
        }


WRITE_SET_TRACE_KEY = "shared_state_write_sets"


def build_write_set(
    manager_or_state: Any,
    role: str,
    produced: Any,
    expected_parent_version: Optional[int] = None,
    strict_check: bool = False,
    pre_step_snapshot: Optional[Dict[str, Any]] = None,
) -> AgentWriteSet:
    write_set = AgentWriteSet(role=str(role))
    try:
        state = _resolve_state(manager_or_state)
        write_set.parent_version = _resolve_version(manager_or_state, state)

        if not isinstance(produced, dict):
            write_set.notes.append("no_produced_state")
            return write_set

        authorized = AUTHORIZED_WRITE_FIELDS.get(str(role), {})
        source_keys = _WRITE_SOURCE_KEYS.get(str(role), {})

        def _is_empty(v: Any) -> bool:
            return v is None or v == "" or v == {} or v == []

        for substate_letter, field_names in authorized.items():
            for field_name in field_names:
                key = f"{substate_letter}.{field_name}"
                src = source_keys.get(key)
                if src is None:
                    continue
                value = produced.get(src)
                fw = FieldWrite(
                    substate=substate_letter,
                    field=field_name,
                    value=value,
                    authorized=True,
                    present=not _is_empty(value),
                )
                write_set.writes.append(fw)

        _newly_unauthorized: List[str] = []
        try:
            _authorized_paths = {
                f"{s}.{f}"
                for s, fields in authorized.items()
                for f in fields
            }
            _has_snapshot = isinstance(pre_step_snapshot, dict)
            for _src_key, _target_path in _GLOBAL_WRITE_TARGETS.items():
                if _target_path in _authorized_paths:
                    continue
                _val = produced.get(_src_key)
                if _is_empty(_val):
                    continue
                _is_new = False
                if _has_snapshot:
                    _prev = pre_step_snapshot.get(_src_key)
                    if _is_empty(_prev) or _prev != _val:
                        _is_new = True
                if _target_path not in write_set.unauthorized_fields:
                    write_set.unauthorized_fields.append(_target_path)
                    _parts = _target_path.split(".", 1)
                    write_set.writes.append(FieldWrite(
                        substate=_parts[0] if _parts else "",
                        field=_parts[1] if len(_parts) > 1 else _target_path,
                        value=_val,
                        authorized=False,
                        present=True,
                    ))
                if _is_new and _target_path not in _newly_unauthorized:
                    _newly_unauthorized.append(_target_path)
            if write_set.unauthorized_fields:
                write_set.notes.append(
                    "unauthorized_write:" + ",".join(write_set.unauthorized_fields)
                )
            if _newly_unauthorized:
                write_set.newly_unauthorized_fields = list(_newly_unauthorized)
                write_set.notes.append(
                    "newly_unauthorized_write:" + ",".join(_newly_unauthorized)
                )
        except Exception:
            pass

        if expected_parent_version is not None and write_set.parent_version >= 0:
            write_set.version_consistent = (
                write_set.parent_version == int(expected_parent_version)
            )
            if not write_set.version_consistent:
                write_set.notes.append(
                    f"version_mismatch:current={write_set.parent_version}"
                    f",expected=={expected_parent_version}"
                )

        _authorized_present = any(
            w.present and w.authorized for w in write_set.writes
        )
        if role == "query" and (produced.get("query_result") or {}).get("evidence_unavailable"):
            # The adapter emits only explicit invalidations, never a positive report.
            _authorized_present = True
            write_set.notes.append("invalidate_unavailable_evidence")
        if not _authorized_present:
            write_set.notes.append("no_authorized_writes_present")

        if strict_check:
            write_set.check_passed = (
                write_set.version_consistent
                and _authorized_present
                and not write_set.newly_unauthorized_fields
            )
        else:
            write_set.check_passed = write_set.version_consistent
    except Exception:
        try:
            write_set.check_passed = False
            write_set.notes.append("build_write_set_error")
        except Exception:
            pass
    return write_set


def record_write_set(state: Any, write_set: AgentWriteSet) -> Any:
    try:
        if not isinstance(state, dict) or write_set is None:
            return state
        trace = state.get(WRITE_SET_TRACE_KEY)
        if not isinstance(trace, list):
            trace = []
        trace.append(write_set.to_dict())
        state[WRITE_SET_TRACE_KEY] = trace
    except Exception:
        return state
    return state


def validate_and_record_write(
    manager_or_state: Any,
    role: str,
    produced: Any,
    state: Any = None,
    expected_parent_version: Optional[int] = None,
    strict_check: bool = False,
    pre_step_snapshot: Optional[Dict[str, Any]] = None,
) -> AgentWriteSet:
    try:
        write_set = build_write_set(
            manager_or_state, role, produced,
            expected_parent_version=expected_parent_version,
            strict_check=strict_check,
            pre_step_snapshot=pre_step_snapshot,
        )
        target = state if state is not None else (
            produced if isinstance(produced, dict) else None
        )
        if target is not None:
            record_write_set(target, write_set)
        return write_set
    except Exception:
        return AgentWriteSet(role=str(role), check_passed=False, notes=["write_validation_error"])
