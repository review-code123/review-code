from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Union


def safe_json_value(obj: Any) -> Any:
    if obj is None:
        return None
    if isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, dict):
        return {str(k): safe_json_value(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [safe_json_value(item) for item in obj]
    if isinstance(obj, set):
        try:
            items = sorted(obj, key=str)
        except TypeError:
            items = list(obj)
        return [safe_json_value(item) for item in items]
    if isinstance(obj, (datetime,)):
        return obj.strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(obj, date):
        return obj.isoformat()
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return safe_json_value(dataclasses.asdict(obj))
    _machine_attrs = (
        "machine_id", "name1", "status", "oil_left",
        "oil_capacity", "current_position", "current_tasks",
    )
    if any(hasattr(obj, attr) for attr in _machine_attrs):
        result: Dict[str, Any] = {}
        for attr in _machine_attrs:
            if hasattr(obj, attr):
                result[attr] = safe_json_value(getattr(obj, attr))
        return result
    try:
        r = repr(obj)
        import re
        r = re.sub(r" at 0x[0-9a-fA-F]+", "", r)
        return r
    except Exception:
        return "<unserializable>"


def summarize_existing_value(
    obj: Any,
    max_str_len: int = 500,
    max_items: int = 20,
    max_keys: int = 30,
) -> Any:
    try:
        safe = safe_json_value(obj)
        return _trim_summary(safe, max_str_len, max_items, max_keys)
    except Exception:
        return "<unsummarizable>"


def _trim_summary(value: Any, max_str_len: int, max_items: int, max_keys: int) -> Any:
    if isinstance(value, str):
        if len(value) > max_str_len:
            return value[:max_str_len] + f"...(+{len(value) - max_str_len} chars)"
        return value
    if isinstance(value, list):
        trimmed = [
            _trim_summary(v, max_str_len, max_items, max_keys)
            for v in value[:max_items]
        ]
        if len(value) > max_items:
            trimmed.append(f"...(+{len(value) - max_items} more items)")
        return trimmed
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for i, (k, v) in enumerate(value.items()):
            if i >= max_keys:
                out["...(truncated)"] = f"+{len(value) - max_keys} more keys"
                break
            out[str(k)] = _trim_summary(v, max_str_len, max_items, max_keys)
        return out
    return value


@dataclass
class StateRecord:
    value: Any = None
    source: str = "unknown"
    timestamp: Optional[str] = None
    reliability_flag: str = "unknown"
    dependency_tags: List[str] = field(default_factory=list)
    update_trigger: str = "mirror"
    consistency: str = "consistent"
    valid_until: Optional[str] = None
    available_from: Optional[str] = None

    def to_dict(self) -> Dict:
        return {
            "value": safe_json_value(self.value),
            "source": self.source,
            "timestamp": self.timestamp,
            "reliability_flag": self.reliability_flag,
            "dependency_tags": self.dependency_tags,
            "update_trigger": self.update_trigger,
            "consistency": self.consistency,
            "valid_until": self.valid_until,
            "available_from": self.available_from,
        }

    @classmethod
    def from_dict(cls, d: Optional[Dict]) -> Optional["StateRecord"]:
        if not isinstance(d, dict):
            return None
        return cls(
            value=d.get("value"),
            source=d.get("source", "unknown"),
            consistency=d.get("consistency", "consistent"),
            valid_until=d.get("valid_until"),
            available_from=d.get("available_from"),
            timestamp=d.get("timestamp"),
            reliability_flag=d.get("reliability_flag", "unknown"),
            dependency_tags=d.get("dependency_tags") or [],
            update_trigger=d.get("update_trigger", "mirror"),
        )


@dataclass
class WeatherState:
    weather_info: Optional[StateRecord] = None
    weather_data: Optional[StateRecord] = None
    weather_tool_result: Optional[StateRecord] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict:
        return {
            "weather_info": self.weather_info.to_dict() if self.weather_info else None,
            "weather_data": self.weather_data.to_dict() if self.weather_data else None,
            "weather_tool_result": self.weather_tool_result.to_dict() if self.weather_tool_result else None,
            "raw": safe_json_value(self.raw),
        }

    @classmethod
    def from_dict(cls, d: Optional[Dict]) -> "WeatherState":
        if not isinstance(d, dict):
            return cls()
        obj = cls()
        obj.weather_info = StateRecord.from_dict(d.get("weather_info"))
        obj.weather_data = StateRecord.from_dict(d.get("weather_data"))
        obj.weather_tool_result = StateRecord.from_dict(d.get("weather_tool_result"))
        obj.raw = d.get("raw") or {}
        return obj


@dataclass
class SoilPlotState:
    soil_data: Optional[StateRecord] = None
    corrected_data: Optional[StateRecord] = None
    plot_config: Optional[StateRecord] = None
    environment_config: Optional[StateRecord] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict:
        return {
            "soil_data": self.soil_data.to_dict() if self.soil_data else None,
            "corrected_data": self.corrected_data.to_dict() if self.corrected_data else None,
            "plot_config": self.plot_config.to_dict() if self.plot_config else None,
            "environment_config": self.environment_config.to_dict() if self.environment_config else None,
            "raw": safe_json_value(self.raw),
        }

    @classmethod
    def from_dict(cls, d: Optional[Dict]) -> "SoilPlotState":
        if not isinstance(d, dict):
            return cls()
        obj = cls()
        obj.soil_data = StateRecord.from_dict(d.get("soil_data"))
        obj.corrected_data = StateRecord.from_dict(d.get("corrected_data"))
        obj.plot_config = StateRecord.from_dict(d.get("plot_config"))
        obj.environment_config = StateRecord.from_dict(d.get("environment_config"))
        obj.raw = d.get("raw") or {}
        return obj


@dataclass
class CropState:
    crop_info: Optional[StateRecord] = None
    growth_stage: Optional[StateRecord] = None
    pest_disease: Optional[StateRecord] = None
    nutrition: Optional[StateRecord] = None
    maturity: Optional[StateRecord] = None
    fitted_harvest_data: Optional[StateRecord] = None
    fitted_spray_data: Optional[StateRecord] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict:
        return {
            "crop_info": self.crop_info.to_dict() if self.crop_info else None,
            "growth_stage": self.growth_stage.to_dict() if self.growth_stage else None,
            "pest_disease": self.pest_disease.to_dict() if self.pest_disease else None,
            "nutrition": self.nutrition.to_dict() if self.nutrition else None,
            "maturity": self.maturity.to_dict() if self.maturity else None,
            "fitted_harvest_data": self.fitted_harvest_data.to_dict() if self.fitted_harvest_data else None,
            "fitted_spray_data": self.fitted_spray_data.to_dict() if self.fitted_spray_data else None,
            "raw": safe_json_value(self.raw),
        }

    @classmethod
    def from_dict(cls, d: Optional[Dict]) -> "CropState":
        if not isinstance(d, dict):
            return cls()
        obj = cls()
        obj.crop_info = StateRecord.from_dict(d.get("crop_info"))
        obj.growth_stage = StateRecord.from_dict(d.get("growth_stage"))
        obj.pest_disease = StateRecord.from_dict(d.get("pest_disease"))
        obj.nutrition = StateRecord.from_dict(d.get("nutrition"))
        obj.maturity = StateRecord.from_dict(d.get("maturity"))
        obj.fitted_harvest_data = StateRecord.from_dict(d.get("fitted_harvest_data"))
        obj.fitted_spray_data = StateRecord.from_dict(d.get("fitted_spray_data"))
        obj.raw = d.get("raw") or {}
        return obj


@dataclass
class MachineryState:
    machine_status: Optional[StateRecord] = None
    machine_objects: Optional[StateRecord] = None
    alns_assignment: Optional[StateRecord] = None
    machine_feedback: Optional[StateRecord] = None
    task_assignment: Optional[StateRecord] = None
    task_start_times: Optional[StateRecord] = None
    task_complete_times: Optional[StateRecord] = None
    task_progress: Optional[StateRecord] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict:
        return {
            "machine_status": self.machine_status.to_dict() if self.machine_status else None,
            "machine_objects": self.machine_objects.to_dict() if self.machine_objects else None,
            "alns_assignment": self.alns_assignment.to_dict() if self.alns_assignment else None,
            "machine_feedback": self.machine_feedback.to_dict() if self.machine_feedback else None,
            "task_assignment": self.task_assignment.to_dict() if self.task_assignment else None,
            "task_start_times": self.task_start_times.to_dict() if self.task_start_times else None,
            "task_complete_times": self.task_complete_times.to_dict() if self.task_complete_times else None,
            "task_progress": self.task_progress.to_dict() if self.task_progress else None,
            "raw": safe_json_value(self.raw),
        }

    @classmethod
    def from_dict(cls, d: Optional[Dict]) -> "MachineryState":
        if not isinstance(d, dict):
            return cls()
        obj = cls()
        obj.machine_status = StateRecord.from_dict(d.get("machine_status"))
        obj.machine_objects = StateRecord.from_dict(d.get("machine_objects"))
        obj.alns_assignment = StateRecord.from_dict(d.get("alns_assignment"))
        obj.machine_feedback = StateRecord.from_dict(d.get("machine_feedback"))
        obj.task_assignment = StateRecord.from_dict(d.get("task_assignment"))
        obj.task_start_times = StateRecord.from_dict(d.get("task_start_times"))
        obj.task_complete_times = StateRecord.from_dict(d.get("task_complete_times"))
        obj.task_progress = StateRecord.from_dict(d.get("task_progress"))
        obj.raw = d.get("raw") or {}
        return obj


@dataclass
class MaterialState:
    warehouse_inventory: Optional[StateRecord] = None
    consumption_rate: Optional[StateRecord] = None
    resource_query: Optional[StateRecord] = None
    fuel_status: Optional[StateRecord] = None
    supply_result: Optional[StateRecord] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict:
        return {
            "warehouse_inventory": self.warehouse_inventory.to_dict() if self.warehouse_inventory else None,
            "consumption_rate": self.consumption_rate.to_dict() if self.consumption_rate else None,
            "resource_query": self.resource_query.to_dict() if self.resource_query else None,
            "fuel_status": self.fuel_status.to_dict() if self.fuel_status else None,
            "supply_result": self.supply_result.to_dict() if self.supply_result else None,
            "raw": safe_json_value(self.raw),
        }

    @classmethod
    def from_dict(cls, d: Optional[Dict]) -> "MaterialState":
        if not isinstance(d, dict):
            return cls()
        obj = cls()
        obj.warehouse_inventory = StateRecord.from_dict(d.get("warehouse_inventory"))
        obj.consumption_rate = StateRecord.from_dict(d.get("consumption_rate"))
        obj.resource_query = StateRecord.from_dict(d.get("resource_query"))
        obj.fuel_status = StateRecord.from_dict(d.get("fuel_status"))
        obj.supply_result = StateRecord.from_dict(d.get("supply_result"))
        obj.raw = d.get("raw") or {}
        return obj


@dataclass
class EvidenceState:
    rag_sources: Optional[StateRecord] = None
    query_report: Optional[StateRecord] = None
    weather_evidence: Optional[StateRecord] = None
    db_history: Optional[StateRecord] = None
    market_info: Optional[StateRecord] = None
    anomaly_records: Optional[StateRecord] = None
    environment_correction: Optional[StateRecord] = None
    market_demand: Optional[StateRecord] = None
    query_sources: Optional[StateRecord] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict:
        return {
            "rag_sources": self.rag_sources.to_dict() if self.rag_sources else None,
            "query_report": self.query_report.to_dict() if self.query_report else None,
            "weather_evidence": self.weather_evidence.to_dict() if self.weather_evidence else None,
            "db_history": self.db_history.to_dict() if self.db_history else None,
            "market_info": self.market_info.to_dict() if self.market_info else None,
            "anomaly_records": self.anomaly_records.to_dict() if self.anomaly_records else None,
            "environment_correction": self.environment_correction.to_dict() if self.environment_correction else None,
            "market_demand": self.market_demand.to_dict() if self.market_demand else None,
            "query_sources": self.query_sources.to_dict() if self.query_sources else None,
            "raw": safe_json_value(self.raw),
        }

    @classmethod
    def from_dict(cls, d: Optional[Dict]) -> "EvidenceState":
        if not isinstance(d, dict):
            return cls()
        obj = cls()
        obj.rag_sources = StateRecord.from_dict(d.get("rag_sources"))
        obj.query_report = StateRecord.from_dict(d.get("query_report"))
        obj.weather_evidence = StateRecord.from_dict(d.get("weather_evidence"))
        obj.db_history = StateRecord.from_dict(d.get("db_history"))
        obj.market_info = StateRecord.from_dict(d.get("market_info"))
        obj.anomaly_records = StateRecord.from_dict(d.get("anomaly_records"))
        obj.environment_correction = StateRecord.from_dict(d.get("environment_correction"))
        obj.market_demand = StateRecord.from_dict(d.get("market_demand"))
        obj.query_sources = StateRecord.from_dict(d.get("query_sources"))
        obj.raw = d.get("raw") or {}
        return obj


@dataclass
class ActionState:
    farm_result: Optional[StateRecord] = None
    spray_decision: Optional[StateRecord] = None
    harvest_decision: Optional[StateRecord] = None
    work_status: Optional[StateRecord] = None
    operation_type: Optional[StateRecord] = None
    action_label: Optional[StateRecord] = None
    date_allowed: Optional[StateRecord] = None
    environment_allowed: Optional[StateRecord] = None
    resource_allowed: Optional[StateRecord] = None
    machine_allowed: Optional[StateRecord] = None
    dependency_allowed: Optional[StateRecord] = None
    timing_allowed: Optional[StateRecord] = None
    admissibility_result: Optional[StateRecord] = None
    admissibility_reason: Optional[StateRecord] = None
    admissibility_source_fields: Optional[StateRecord] = None
    management_goal: Optional[StateRecord] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict:
        return {
            "farm_result": self.farm_result.to_dict() if self.farm_result else None,
            "spray_decision": self.spray_decision.to_dict() if self.spray_decision else None,
            "harvest_decision": self.harvest_decision.to_dict() if self.harvest_decision else None,
            "work_status": self.work_status.to_dict() if self.work_status else None,
            "operation_type": self.operation_type.to_dict() if self.operation_type else None,
            "action_label": self.action_label.to_dict() if self.action_label else None,
            "date_allowed": self.date_allowed.to_dict() if self.date_allowed else None,
            "environment_allowed": self.environment_allowed.to_dict() if self.environment_allowed else None,
            "resource_allowed": self.resource_allowed.to_dict() if self.resource_allowed else None,
            "machine_allowed": self.machine_allowed.to_dict() if self.machine_allowed else None,
            "dependency_allowed": self.dependency_allowed.to_dict() if self.dependency_allowed else None,
            "timing_allowed": self.timing_allowed.to_dict() if self.timing_allowed else None,
            "admissibility_result": self.admissibility_result.to_dict() if self.admissibility_result else None,
            "admissibility_reason": self.admissibility_reason.to_dict() if self.admissibility_reason else None,
            "admissibility_source_fields": self.admissibility_source_fields.to_dict() if self.admissibility_source_fields else None,
            "management_goal": self.management_goal.to_dict() if self.management_goal else None,
            "raw": safe_json_value(self.raw),
        }

    @classmethod
    def from_dict(cls, d: Optional[Dict]) -> "ActionState":
        if not isinstance(d, dict):
            return cls()
        obj = cls()
        obj.farm_result = StateRecord.from_dict(d.get("farm_result"))
        obj.spray_decision = StateRecord.from_dict(d.get("spray_decision"))
        obj.harvest_decision = StateRecord.from_dict(d.get("harvest_decision"))
        obj.work_status = StateRecord.from_dict(d.get("work_status"))
        obj.operation_type = StateRecord.from_dict(d.get("operation_type"))
        obj.action_label = StateRecord.from_dict(d.get("action_label"))
        obj.date_allowed = StateRecord.from_dict(d.get("date_allowed"))
        obj.environment_allowed = StateRecord.from_dict(d.get("environment_allowed"))
        obj.resource_allowed = StateRecord.from_dict(d.get("resource_allowed"))
        obj.machine_allowed = StateRecord.from_dict(d.get("machine_allowed"))
        obj.dependency_allowed = StateRecord.from_dict(d.get("dependency_allowed"))
        obj.timing_allowed = StateRecord.from_dict(d.get("timing_allowed"))
        obj.admissibility_result = StateRecord.from_dict(d.get("admissibility_result"))
        obj.admissibility_reason = StateRecord.from_dict(d.get("admissibility_reason"))
        obj.admissibility_source_fields = StateRecord.from_dict(d.get("admissibility_source_fields"))
        obj.management_goal = StateRecord.from_dict(d.get("management_goal"))
        obj.raw = d.get("raw") or {}
        return obj


@dataclass
class HistoryState:
    past_steps: Optional[StateRecord] = None
    execution_results: Optional[StateRecord] = None
    sessions: Optional[StateRecord] = None
    logs: Optional[StateRecord] = None
    work_history: Optional[StateRecord] = None
    alns_task_history: Optional[StateRecord] = None
    transition_events: Optional[StateRecord] = None
    fault_records: Optional[StateRecord] = None
    feedback_history: Optional[StateRecord] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict:
        return {
            "past_steps": self.past_steps.to_dict() if self.past_steps else None,
            "execution_results": self.execution_results.to_dict() if self.execution_results else None,
            "sessions": self.sessions.to_dict() if self.sessions else None,
            "logs": self.logs.to_dict() if self.logs else None,
            "work_history": self.work_history.to_dict() if self.work_history else None,
            "alns_task_history": self.alns_task_history.to_dict() if self.alns_task_history else None,
            "transition_events": self.transition_events.to_dict() if self.transition_events else None,
            "fault_records": self.fault_records.to_dict() if self.fault_records else None,
            "feedback_history": self.feedback_history.to_dict() if self.feedback_history else None,
            "raw": safe_json_value(self.raw),
        }

    @classmethod
    def from_dict(cls, d: Optional[Dict]) -> "HistoryState":
        if not isinstance(d, dict):
            return cls()
        obj = cls()
        obj.past_steps = StateRecord.from_dict(d.get("past_steps"))
        obj.execution_results = StateRecord.from_dict(d.get("execution_results"))
        obj.sessions = StateRecord.from_dict(d.get("sessions"))
        obj.logs = StateRecord.from_dict(d.get("logs"))
        obj.work_history = StateRecord.from_dict(d.get("work_history"))
        obj.alns_task_history = StateRecord.from_dict(d.get("alns_task_history"))
        obj.transition_events = StateRecord.from_dict(d.get("transition_events"))
        obj.fault_records = StateRecord.from_dict(d.get("fault_records"))
        obj.feedback_history = StateRecord.from_dict(d.get("feedback_history"))
        obj.raw = d.get("raw") or {}
        return obj


@dataclass
class TaskValidationState:
    judgments: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    inputs: Dict[str, str] = field(default_factory=dict)
    reassessed: List[str] = field(default_factory=list)

    def to_dict(self):
        return {"judgments": self.judgments, "inputs": self.inputs, "reassessed": self.reassessed}

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        return cls(data.get("judgments", {}), data.get("inputs", {}), data.get("reassessed", []))


@dataclass
class SharedDecisionState:
    W: WeatherState = field(default_factory=WeatherState)
    L: SoilPlotState = field(default_factory=SoilPlotState)
    C: CropState = field(default_factory=CropState)
    M: MachineryState = field(default_factory=MachineryState)
    R: MaterialState = field(default_factory=MaterialState)
    K: EvidenceState = field(default_factory=EvidenceState)
    A: ActionState = field(default_factory=ActionState)
    H: HistoryState = field(default_factory=HistoryState)
    T: TaskValidationState = field(default_factory=TaskValidationState)

    state_id: str = ""
    version: int = 0
    parent_version: Optional[int] = None
    current_date: Optional[str] = None
    operation_stage: str = "unknown"
    source_session_id: Optional[str] = None
    last_operator: str = "init"
    changed_fields: List[str] = field(default_factory=list)
    created_at: str = field(
        default_factory=lambda: datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    )

    def to_dict(self) -> Dict:
        return {
            "state_id": self.state_id,
            "version": self.version,
            "parent_version": self.parent_version,
            "current_date": self.current_date,
            "operation_stage": self.operation_stage,
            "source_session_id": self.source_session_id,
            "last_operator": self.last_operator,
            "changed_fields": self.changed_fields,
            "created_at": self.created_at,
            "W": self.W.to_dict(),
            "L": self.L.to_dict(),
            "C": self.C.to_dict(),
            "M": self.M.to_dict(),
            "R": self.R.to_dict(),
            "K": self.K.to_dict(),
            "A": self.A.to_dict(),
            "H": self.H.to_dict(),
            "T": self.T.to_dict(),
        }

    @classmethod
    def from_dict(cls, d: Dict) -> "SharedDecisionState":
        if not isinstance(d, dict):
            return cls()

        if isinstance(d.get("state_json"), str):
            import json as _json
            try:
                d = _json.loads(d["state_json"])
            except Exception:
                pass

        obj = cls(
            state_id=d.get("state_id", ""),
            version=d.get("version", 0),
            parent_version=d.get("parent_version"),
            current_date=d.get("current_date"),
            operation_stage=d.get("operation_stage", "unknown"),
            source_session_id=d.get("source_session_id"),
            last_operator=d.get("last_operator", "restored"),
            changed_fields=d.get("changed_fields") or [],
            created_at=d.get("created_at") or datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        obj.W = WeatherState.from_dict(d.get("W"))
        obj.L = SoilPlotState.from_dict(d.get("L"))
        obj.C = CropState.from_dict(d.get("C"))
        obj.M = MachineryState.from_dict(d.get("M"))
        obj.R = MaterialState.from_dict(d.get("R"))
        obj.K = EvidenceState.from_dict(d.get("K"))
        obj.A = ActionState.from_dict(d.get("A"))
        obj.H = HistoryState.from_dict(d.get("H"))
        obj.T = TaskValidationState.from_dict(d.get("T"))
        return obj


class _Missing:
    _instance = None
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance
    def __repr__(self):
        return "MISSING"

MISSING = _Missing()


@dataclass
class StatePatchItem:
    path: str = ""
    value: Any = None
    provided: Any = field(default_factory=lambda: MISSING)
    source: str = "unknown"
    timestamp: Optional[str] = None
    reliability_flag: str = "unknown"
    dependency_tags: List[str] = field(default_factory=list)
    update_trigger: str = "mirror"

    def is_provided(self) -> bool:
        return self.provided is not MISSING


@dataclass
class StatePatch:
    items: List[StatePatchItem] = field(default_factory=list)
    update_type: str = "evidence_update"
    source_agent: str = "unknown"

    def to_flat_dict(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        for item in self.items:
            if item.is_provided():
                result[item.path] = item.value
                result[f"_source_{item.path}"] = item.source
                result[f"_flag_{item.path}"] = item.reliability_flag
                result[f"_tags_{item.path}"] = item.dependency_tags
                result[f"_trigger_{item.path}"] = item.update_trigger
        return result

    def changed_symbols(self) -> List[str]:
        seen: List[str] = []
        for item in self.items:
            if not item.is_provided():
                continue
            parts = item.path.split(".", 1)
            sym = parts[0].upper() if parts else ""
            if sym and sym not in seen:
                seen.append(sym)
        return seen


@dataclass
class TransitionEvent:
    goal: Optional[Union[str, Dict[str, Any]]] = None
    external_input: Optional[Any] = None
    execution_feedback: Optional[Any] = None
    operator_type: str = "evidence"
    source_agent: str = "unknown"
    source_session_id: Optional[str] = None
    event_time: str = field(
        default_factory=lambda: datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    changed_fields: List[str] = field(default_factory=list)
    metadata_changes: Optional[Dict[str, Any]] = None
    execution_path: str = "full"
    degradation: Optional[Dict[str, Any]] = None
    logical_step_id: Optional[str] = None
    transition_role: Optional[str] = None
    operator_writes: Dict[str, List[str]] = field(default_factory=dict)

    def to_dict(self) -> Dict:
        _d = {
            "goal": self.goal,
            "external_input": safe_json_value(self.external_input),
            "execution_feedback": safe_json_value(self.execution_feedback),
            "operator_type": self.operator_type,
            "source_agent": self.source_agent,
            "source_session_id": self.source_session_id,
            "event_time": self.event_time,
            "changed_fields": self.changed_fields,
            "metadata_changes": safe_json_value(self.metadata_changes) if self.metadata_changes else None,
            "execution_path": self.execution_path,
            "degradation": safe_json_value(self.degradation) if self.degradation else None,
        }
        if self.logical_step_id is not None:
            _d["logical_step_id"] = self.logical_step_id
        if self.transition_role is not None:
            _d["transition_role"] = self.transition_role
        if self.operator_writes:
            _d["operator_writes"] = self.operator_writes
        return _d

    @classmethod
    def from_dict(cls, d: Optional[Dict]) -> Optional["TransitionEvent"]:
        if not isinstance(d, dict):
            return None
        return cls(
            goal=d.get("goal"),
            external_input=d.get("external_input"),
            execution_feedback=d.get("execution_feedback"),
            operator_type=d.get("operator_type", "evidence"),
            source_agent=d.get("source_agent", "unknown"),
            source_session_id=d.get("source_session_id"),
            event_time=d.get("event_time") or datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            changed_fields=d.get("changed_fields") or [],
            metadata_changes=d.get("metadata_changes"),
            execution_path=d.get("execution_path") or "full",
            degradation=d.get("degradation"),
            logical_step_id=d.get("logical_step_id"),
            transition_role=d.get("transition_role"),
            operator_writes=d.get("operator_writes") or {},
        )


@dataclass
class TransitionContext:
    step_name: Optional[str] = None
    step_description: Optional[str] = None
    step_result: Optional[Any] = None
    operation_type: Optional[str] = None
    current_date: Optional[str] = None
    source_session_id: Optional[str] = None
    shared_state_id: Optional[str] = None
    original_goal_ref: Optional[str] = None
    alns_state_version_ref: Optional[int] = None
    admissibility_snapshot: Optional[Dict[str, Any]] = None
    logical_step_id: Optional[str] = None

    def to_dict(self) -> Dict:
        _d = {
            "step_name": self.step_name,
            "step_description": self.step_description,
            "step_result": summarize_existing_value(self.step_result)
            if self.step_result is not None else None,
            "operation_type": self.operation_type,
            "current_date": self.current_date,
            "source_session_id": self.source_session_id,
            "shared_state_id": self.shared_state_id,
            "original_goal_ref": self.original_goal_ref,
            "alns_state_version_ref": self.alns_state_version_ref,
            "admissibility_snapshot": safe_json_value(self.admissibility_snapshot)
            if self.admissibility_snapshot else None,
        }
        if self.logical_step_id is not None:
            _d["logical_step_id"] = self.logical_step_id
        return _d
