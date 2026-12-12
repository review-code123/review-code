from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from shared_state.models import (
    MISSING,
    StatePatch,
    StatePatchItem,
    StateRecord,
)


def _now_iso() -> str:
    return datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def _item(path: str, value: Any, source: str,
          timestamp: Optional[str] = None,
          reliability_flag: str = "unknown",
          dependency_tags: Optional[List[str]] = None) -> Optional[StatePatchItem]:
    if value is None:
        return None
    if isinstance(value, (dict, list)) and not value:
        return None
    return StatePatchItem(
        path=path,
        value=StateRecord(
            value=value,
            source=source,
            timestamp=timestamp or _now_iso(),
            reliability_flag=reliability_flag,
            dependency_tags=dependency_tags or [],
        ),
        provided=True,
        source=source,
        timestamp=timestamp or _now_iso(),
        reliability_flag=reliability_flag,
        dependency_tags=dependency_tags or [],
    )


def _flag_item(path: str, value: Any, source: str,
               timestamp: Optional[str] = None) -> Optional[StatePatchItem]:
    if value is None:
        return None
    return StatePatchItem(
        path=path,
        value=value,
        provided=True,
        source=source,
        timestamp=timestamp or _now_iso(),
    )


def update_action_state(action_data: Dict[str, Any]) -> StatePatch:
    patch = StatePatch(update_type="action_update", source_agent="operator.action")
    if not action_data:
        return patch
    ts = _now_iso()

    if "candidates" in action_data:
        patch.items.append(StatePatchItem(path="A.raw.candidates", value=action_data["candidates"],
                                         provided=True, source="mission_activation", timestamp=ts))
        for name, field in (("is_work_date", "date_allowed"), ("can_proceed_farming", "environment_allowed")):
            if not isinstance(action_data.get(name), bool):
                patch.items.append(StatePatchItem(path="A." + field, value=None, provided=True,
                                                 source="mission_activation", timestamp=ts))

    work_status = action_data.get("work_status")
    it = _item("A.work_status", work_status, "MasterState.work_status", ts,
               reliability_flag="normal", dependency_tags=["action"])
    if it:
        patch.items.append(it)

    op_type = action_data.get("operation_type")
    it = _item("A.operation_type", op_type, "MasterState.operation_type", ts,
               reliability_flag="normal", dependency_tags=["action"])
    if it:
        patch.items.append(it)

    action_label = action_data.get("action_label")
    it = _item("A.action_label", action_label, "ActionState.action_label", ts,
               reliability_flag="normal", dependency_tags=["action", "admissibility"])
    if it:
        patch.items.append(it)

    is_work_date = action_data.get("is_work_date")
    it = _item("A.date_allowed", is_work_date, "MasterState.is_work_date", ts,
               reliability_flag="normal", dependency_tags=["action", "admissibility"])
    if it:
        patch.items.append(it)

    can_proceed = action_data.get("can_proceed_farming")
    it = _item("A.environment_allowed", can_proceed, "MasterState.can_proceed_farming", ts,
               reliability_flag="normal", dependency_tags=["action", "admissibility"])
    if it:
        patch.items.append(it)

    adm = action_data.get("admissibility")
    adm_map = _admissibility_to_map(adm)

    for dim, path in (
        ("date_allowed", "A.date_allowed"),
        ("environment_allowed", "A.environment_allowed"),
        ("resource_allowed", "A.resource_allowed"),
        ("machine_allowed", "A.machine_allowed"),
        ("dependency_allowed", "A.dependency_allowed"),
        ("timing_allowed", "A.timing_allowed"),
    ):
        val = adm_map.get(dim)
        if "candidates" in action_data and dim in adm_map and type(val) is not bool:
            patch.items.append(StatePatchItem(path=path, value=None, provided=True,
                                             source="mission_activation", timestamp=ts,
                                             dependency_tags=["admissibility"]))
            continue
        it = _item(path, val, f"admissibility.{dim}", ts,
                   reliability_flag="normal", dependency_tags=["action", "admissibility"])
        if it:
            if not any(existing.path == path for existing in patch.items):
                patch.items.append(it)

    gamma = adm_map.get("gamma", action_data.get("admissibility_result"))
    it = _item("A.admissibility_result", gamma, "admissibility.gamma", ts,
               reliability_flag="normal", dependency_tags=["action", "admissibility"])
    if it:
        patch.items.append(it)

    reasons = adm_map.get("reasons") or action_data.get("admissibility_reason")
    it = _item("A.admissibility_reason", reasons, "admissibility.reasons", ts)
    if it:
        patch.items.append(it)

    source_fields = adm_map.get("source_fields")
    it = _item("A.admissibility_source_fields", source_fields,
               "admissibility.source_fields", ts)
    if it:
        patch.items.append(it)

    spray_decision = action_data.get("spray_decision")
    it = _item("A.spray_decision", spray_decision, "MasterState.spray_decision", ts,
               reliability_flag="normal", dependency_tags=["action", "decision"])
    if it:
        patch.items.append(it)

    harvest_decision = action_data.get("harvest_decision")
    it = _item("A.harvest_decision", harvest_decision, "MasterState.harvest_decision", ts,
               reliability_flag="normal", dependency_tags=["action", "decision"])
    if it:
        patch.items.append(it)

    return patch


def _admissibility_to_map(adm: Any) -> Dict[str, Any]:
    if adm is None:
        return {}
    if isinstance(adm, dict):
        return adm
    to_dict = getattr(adm, "to_dict", None)
    if callable(to_dict):
        try:
            d = to_dict()
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    result: Dict[str, Any] = {}
    for attr in (
        "gamma", "date_allowed", "environment_allowed", "resource_allowed",
        "machine_allowed", "dependency_allowed", "timing_allowed",
        "reasons", "source_fields",
    ):
        if hasattr(adm, attr):
            result[attr] = getattr(adm, attr)
    return result


def update_evidence_state(evidence_data: Dict[str, Any]) -> StatePatch:
    patch = StatePatch(update_type="evidence_update", source_agent="operator.evidence")
    if not evidence_data:
        return patch
    ts = _now_iso()
    if "plot_detections" in evidence_data:
        from shared_state.models import StateRecord
        day = evidence_data["as_of"]
        values = evidence_data["plot_detections"]
        record = StateRecord(value=values, source="PD-TR", timestamp=ts, available_from=day,
                             valid_until=day + "T23:59:59.999999Z",
                             reliability_flag="observed" if values else "unknown",
                             update_trigger="plot_detections")
        patch.items.append(StatePatchItem(path="C.raw.plot_detections", value=record.to_dict(),
                                         provided=True, source="PD-TR", timestamp=ts))
    for key, observation in evidence_data.get("plot_operations", {}).items():
        patch.items.append(StatePatchItem(path="L.raw." + key, value=observation,
                                         provided=True, source="plot_operation_status", timestamp=ts))

    query_report = evidence_data.get("query_report")
    it = _item("K.query_report", query_report, "MasterState.query_report", ts,
               reliability_flag="normal", dependency_tags=["evidence", "query"])
    if it:
        patch.items.append(it)

    weather_data = evidence_data.get("weather_data")
    it = _item("W.weather_data", weather_data, "MasterState.weather_data", ts,
               reliability_flag="normal", dependency_tags=["evidence", "weather"])
    if it:
        patch.items.append(it)

    detection_result = evidence_data.get("detection_result")
    if detection_result:
        patch.items.append(StatePatchItem(
            path="W.raw.detection_result",
            value=detection_result,
            provided=True,
            source="MasterState.detection_result",
            timestamp=ts,
        ))

    anomaly_records = evidence_data.get("anomaly_records")
    it = _item("K.anomaly_records", anomaly_records, "MasterState.anomaly_records", ts,
               "anomaly")
    if it:
        patch.items.append(it)

    market_demand = evidence_data.get("market_demand")
    it = _item("K.market_demand", market_demand, "MasterState.market_demand", ts,
               reliability_flag="normal", dependency_tags=["evidence", "market"])
    if it:
        patch.items.append(it)

    query_sources = evidence_data.get("query_sources")
    it = _item("K.query_sources", query_sources, "MasterState.query_sources", ts,
               reliability_flag="normal", dependency_tags=["evidence", "query"])
    if it:
        patch.items.append(it)

    return patch


def update_execution_state(execution_data: Dict[str, Any]) -> StatePatch:
    patch = StatePatch(update_type="execution_update", source_agent="operator.execution")
    if not execution_data:
        return patch
    ts = _now_iso()


    work_history = execution_data.get("execution_results") or execution_data.get("work_history_list")
    it = _item("H.execution_results", work_history, "MasterState.execution_results", ts,
               reliability_flag="normal", dependency_tags=["execution", "history"])
    if it:
        patch.items.append(it)

    past_steps = execution_data.get("past_steps")
    it = _item("H.past_steps", past_steps, "MasterState.past_steps", ts,
               reliability_flag="normal", dependency_tags=["execution", "history"])
    if it:
        patch.items.append(it)

    alns_result = execution_data.get("alns_result")
    it = _item("M.alns_assignment", alns_result, "MasterState.alns_result", ts,
               reliability_flag="normal", dependency_tags=["execution", "alns"])
    if it:
        patch.items.append(it)

    return patch
