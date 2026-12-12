from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from shared_state.models import (
    ActionState,
    CropState,
    EvidenceState,
    HistoryState,
    MachineryState,
    MaterialState,
    MISSING,
    SharedDecisionState,
    SoilPlotState,
    StatePatch,
    StatePatchItem,
    StateRecord,
    WeatherState,
)


def _now_iso() -> str:
    return datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def _item(path: str, value: Any, source: str,
          timestamp: Optional[str] = None,
          reliability_flag: str = "unknown",
          dependency_tags: Optional[List[str]] = None,
          update_trigger: str = "agent_output") -> Optional[StatePatchItem]:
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
            update_trigger=update_trigger,
        ),
        provided=True,
        source=source,
        timestamp=timestamp or _now_iso(),
        reliability_flag=reliability_flag,
        dependency_tags=dependency_tags or [],
        update_trigger=update_trigger,
    )


_TASK_TYPE_CANON = {
    "tillage": "tillage", "fertilization": "fertilization", "sowing": "sowing",
    "pest_control": "pest_control", "harvest": "harvest", "irrigation": "irrigation",
    "旋耕起垄": "tillage", "旋耕": "tillage", "耕整": "tillage",
    "施肥": "fertilization",
    "播种": "sowing",
    "植保": "pest_control", "喷药": "pest_control", "打药": "pest_control",
    "收获": "harvest", "收割": "harvest",
    "灌溉": "irrigation",
}


def normalize_task_type(*candidates: Any) -> str:
    try:
        for c in candidates:
            if c is None:
                continue
            s = str(c).strip()
            if not s:
                continue
            if s in _TASK_TYPE_CANON:
                return _TASK_TYPE_CANON[s]
            for _cn, _canon in _TASK_TYPE_CANON.items():
                if not _cn.isascii() and s.startswith(_cn):
                    return _canon
        for c in candidates:
            if c is not None and str(c).strip():
                return str(c).strip()
        return "unknown"
    except Exception:
        return "unknown"


def _first_present(source_dict: Dict[str, Any], keys: List[str]) -> Any:
    if not isinstance(source_dict, dict):
        return None
    for k in keys:
        if k in source_dict and source_dict[k] is not None:
            return source_dict[k]
    return None


def _unwrap_state_record(v: Any) -> Any:
    try:
        if (
            isinstance(v, dict)
            and "value" in v
            and "source" in v
            and "timestamp" in v
        ):
            return v.get("value")
    except Exception:
        return v
    return v


_TRIGGER_ACTION = {
    "cancel": "reallocate",
    "refuel": "resource_intervention",
    "delay": "reschedule",
    "revise": "replan",
    "activate": "start_task",
    "complete": "activate_next",
    "monitor": "continue_monitoring",
    "observe": "none",
}

_EVENT_TYPE_TRIGGERS = {
    "cancel": "cancel", "abort": "cancel", "canceled": "cancel",
    "cancelled": "cancel", "task_cancel": "cancel",
    "delay": "delay", "delayed": "delay", "postpone": "delay",
    "postponed": "delay", "task_delay": "delay",
    "revise": "revise", "revised": "revise", "modify": "revise",
    "modified": "revise", "change": "revise", "task_revise": "revise",
    "activate": "activate", "activated": "activate", "start": "activate",
    "start_task": "activate", "task_activate": "activate",
    "complete": "complete", "completed": "complete", "task_complete": "complete",
    "monitor": "monitor", "progress": "monitor",
}

_REPLAN_TRIGGERS = ("cancel", "refuel", "delay", "revise", "activate")


def _classify_feedback_trigger(feedback: Dict[str, Any]) -> Dict[str, Any]:
    def _make(trigger: str, reason: Optional[str] = None) -> Dict[str, Any]:
        rec: Dict[str, Any] = {
            "trigger": trigger,
            "replan": trigger in _REPLAN_TRIGGERS,
            "action": _TRIGGER_ACTION.get(trigger, "none"),
        }
        if reason is not None:
            rec["reason"] = reason
        return rec

    try:
        if not isinstance(feedback, dict) or not feedback:
            return _make("observe")

        error_report = feedback.get("error_report") or feedback.get("fault_info")
        if error_report:
            return _make("cancel", "fault_reported")

        if (feedback.get("fuel_low") or feedback.get("refuel_complete")
                or str(feedback.get("event_type", "")).lower() in (
                    "fuel_low", "refuel_complete")):
            return _make("refuel", "fuel_event")

        _evt = str(feedback.get("event_type", "")).strip().lower()
        if _evt in _EVENT_TYPE_TRIGGERS:
            _mapped = _EVENT_TYPE_TRIGGERS[_evt]
            return _make(_mapped, f"event_{_mapped}")

        if feedback.get("delayed") or feedback.get("delay"):
            return _make("delay", "delay_reported")
        if feedback.get("revised") or feedback.get("revise") or feedback.get("modified"):
            return _make("revise", "revision_requested")
        if feedback.get("activate") or feedback.get("activate_next"):
            return _make("activate", "activation_requested")

        task_complete = feedback.get("task_complete")
        progress = _first_present(feedback, ["progress", "task_progress"])
        if feedback.get("feedback_type") == "team_member_finished":
            return _make("monitor", "team_member_finished")
        if task_complete:
            return _make("complete", "task_complete")

        if progress is not None:
            return _make("monitor", "progress_update")

        return _make("observe")
    except Exception:
        return {"trigger": "observe", "replan": False, "action": "none"}


def _as_float(value: Any) -> float:
    try:
        return float(value)
    except Exception:
        return 0.0


def _record(value: Any, source: str,
            timestamp: Optional[str] = None,
            reliability_flag: str = "unknown",
            dependency_tags: Optional[List[str]] = None,
            update_trigger: str = "init") -> Optional[StateRecord]:
    if value is None:
        return None
    if isinstance(value, (dict, list)) and not value:
        return None
    return StateRecord(
        value=value,
        source=source,
        timestamp=timestamp or _now_iso(),
        reliability_flag=reliability_flag,
        dependency_tags=dependency_tags or [],
        update_trigger=update_trigger,
    )


def derive_operation_stage(operation_type: Any,
                           current_stage: Optional[str] = None) -> str:
    try:
        text = str(operation_type or "").strip().lower()
        if not text:
            return current_stage or "unknown"

        tillage_cn = ("耕整", "播种")
        tillage_en = ("till", "plow", "plough", "sow", "seed", "plant", "prepare")
        if any(k in text for k in tillage_cn) or any(k in text for k in tillage_en):
            return "耕整播种"

        field_cn = ("田间管理",)
        field_en = ("field manage", "field_manage", "manage", "spray", "irrigat", "fertil")
        if any(k in text for k in field_cn) or any(k in text for k in field_en):
            return "田间管理"

        harvest_cn = ("采收", "收获")
        harvest_en = ("harvest", "reap", "collect")
        if any(k in text for k in harvest_cn) or any(k in text for k in harvest_en):
            return "作物采收"

        return current_stage or "unknown"
    except Exception:
        return current_stage or "unknown"


def from_master_state(master_state: Dict[str, Any],
                      state_id: str = "") -> SharedDecisionState:
    ts = _now_iso()
    current_date: Optional[str] = master_state.get("current_date")
    operation_type: str = master_state.get("operation_type", "unknown")
    session_id = master_state.get("current_session_id")
    source_session_id = str(session_id) if session_id is not None else None

    operation_stage = derive_operation_stage(operation_type)

    shared = SharedDecisionState(
        state_id=state_id or f"session_{source_session_id or 'init'}",
        version=0,
        parent_version=None,
        current_date=current_date,
        operation_stage=operation_stage,
        source_session_id=source_session_id,
        last_operator="init",
        changed_fields=["W", "L", "C", "M", "R", "K", "A", "H"],
        created_at=ts,
    )

    _init_tags = ["init", operation_stage]

    work_status = master_state.get("work_status")
    if work_status:
        shared.A.work_status = _record(
            work_status, "MasterState.work_status", ts,
            reliability_flag="normal", dependency_tags=list(_init_tags),
        )

    if operation_type and operation_type != "unknown":
        shared.A.operation_type = _record(
            operation_type, "MasterState.operation_type", ts,
            reliability_flag="normal", dependency_tags=list(_init_tags),
        )

    past_steps = master_state.get("past_steps")
    if past_steps:
        shared.H.past_steps = _record(past_steps, "MasterState.past_steps", ts)

    execution_results = master_state.get("execution_results")
    if execution_results:
        shared.H.execution_results = _record(
            execution_results, "MasterState.execution_results", ts
        )


    environment_data = master_state.get("environment_data")
    if environment_data:
        shared.W.raw["environment_data"] = environment_data

    can_proceed = master_state.get("can_proceed_farming")
    if can_proceed is not None:
        shared.A.raw["can_proceed_farming"] = can_proceed

    suggested_work_date = master_state.get("suggested_work_date")
    if suggested_work_date:
        shared.A.raw["suggested_work_date"] = suggested_work_date

    is_work_date = master_state.get("is_work_date")
    if is_work_date is not None:
        shared.A.raw["is_work_date"] = is_work_date

    needs_preventive_spray = master_state.get("needs_preventive_spray")
    if needs_preventive_spray is not None:
        shared.A.raw["needs_preventive_spray"] = needs_preventive_spray

    preventive_spray_result = master_state.get("preventive_spray_result")
    if preventive_spray_result:
        shared.A.raw["preventive_spray_result"] = preventive_spray_result

    fitted_harvest_data = master_state.get("fitted_harvest_data")
    if fitted_harvest_data:
        shared.C.raw["fitted_harvest_data"] = fitted_harvest_data

    try:
        _seed_initial_machinery_material(shared, ts)
    except Exception:
        pass

    for domain in (shared.A, shared.M, shared.R, shared.H):
        for rec in vars(domain).values():
            if isinstance(rec, StateRecord):
                rec.available_from = shared.current_date
    return shared


def _seed_initial_machinery_material(shared: SharedDecisionState, ts: str) -> None:
    try:
        from farm_inputs.farm_resources_config import MACHINE_CAPACITY_CONFIG
        machine_cfg = dict(MACHINE_CAPACITY_CONFIG)
        if machine_cfg:
            shared.M.machine_status = _record(
                machine_cfg, "MACHINE_CAPACITY_CONFIG", ts,
                reliability_flag="normal",
                dependency_tags=["init", "machinery"],
            )
    except Exception:
        pass

    try:
        from farm_inputs.farm_resources_config import WAREHOUSE_INVENTORY_CONFIG
        wh_cfg = dict(WAREHOUSE_INVENTORY_CONFIG)
        if wh_cfg:
            inventory = {
                "fertilizers": wh_cfg.get("fertilizers"),
                "pesticides": wh_cfg.get("pesticides"),
                "seeds": wh_cfg.get("seeds"),
            }
            shared.R.raw["configured_inventory"] = inventory
            shared.R.warehouse_inventory = _record(
                inventory, "WAREHOUSE_INVENTORY_CONFIG", ts,
                reliability_flag="normal",
                dependency_tags=["init", "material"],
            )
    except Exception:
        pass


def apply_farm_result(farm_result: Dict[str, Any]) -> StatePatch:
    patch = StatePatch(update_type="action_update", source_agent="farm_agent")
    if not farm_result:
        return patch
    ts = _now_iso()

    _op = farm_result.get("operation_type", "") or ""
    _tags = ["farm_agent"] + ([_op] if _op else [])

    weather_info = farm_result.get("weather_info")
    if farm_result.get("weather_unavailable"):
        patch.items.append(StatePatchItem("W.weather_info", None, True, source="farm_agent.no_weather",
                                         timestamp=ts, dependency_tags=_tags, update_trigger="evidence_unavailable"))
        weather_info = None
    it = _item("W.weather_info", weather_info, "farm_agent.weather_info", ts,
               reliability_flag="normal", dependency_tags=list(_tags))
    if it:
        patch.items.append(it)

    crop_status = farm_result.get("crop_status_info") or farm_result.get("crop_status")
    it = _item("C.crop_info", crop_status, "farm_agent.crop_status_info", ts,
               reliability_flag="normal", dependency_tags=list(_tags))
    if it:
        patch.items.append(it)

    it = _item("A.farm_result", farm_result, "farm_agent", ts,
               reliability_flag="normal", dependency_tags=list(_tags))
    if it:
        patch.items.append(it)

    op_type = farm_result.get("operation_type", "")
    it = _item("A.operation_type", op_type if op_type else None, "farm_agent.operation_type", ts,
               reliability_flag="normal", dependency_tags=list(_tags))
    if it:
        patch.items.append(it)

    return patch


def apply_environment_result(environment_result: Dict[str, Any],
                              corrected_data: Optional[Dict] = None) -> StatePatch:
    patch = StatePatch(update_type="evidence_update", source_agent="environment_agent")
    if not environment_result:
        return patch
    ts = _now_iso()

    _env_tags = ["environment_agent"]

    weather_data = environment_result.get("weather_data")
    it = _item("W.weather_data", weather_data, "environment_agent.weather_data", ts,
               reliability_flag="unknown" if isinstance(weather_data, dict) and
               ("raw" in weather_data or weather_data.get("success") is False) else "observed",
               dependency_tags=list(_env_tags))
    if it:
        patch.items.append(it)

    detection_result = environment_result.get("detection_result", {})
    if isinstance(detection_result, dict):
        if detection_result.get("has_anomalies") or detection_result.get("has_anomaly"):
            soil_flag = "anomaly"
        elif detection_result.get("is_corrected"):
            soil_flag = "corrected"
        else:
            soil_flag = "normal"
    else:
        soil_flag = "normal"

    soil_data = environment_result.get("soil_data")
    if isinstance(soil_data, dict):
        if soil_data.get("success") is False or "raw" in soil_data:
            soil_flag = "unknown"
        elif soil_data.get("inference_results") or soil_data.get("repair_results"):
            soil_flag = "fitted"
    it = _item("L.soil_data", soil_data, "environment_agent.soil_data", ts, soil_flag,
               dependency_tags=list(_env_tags))
    if it:
        patch.items.append(it)

    cd = corrected_data or environment_result.get("corrected_data")
    if cd:
        it = _item("L.corrected_data", cd, "environment_agent.corrected_data", ts,
                   "corrected", dependency_tags=["L.environment_config", "correction"], update_trigger="correction")
        if it:
            patch.items.append(it)
        it = _item("K.environment_correction", cd, "environment_agent.corrected_data", ts,
                   "corrected", update_trigger="correction")
        if it:
            patch.items.append(it)

    if detection_result:
        patch.items.append(StatePatchItem(
            path="L.raw.detection_result",
            value=detection_result,
            provided=True,
            source="environment_agent.detection_result",
            timestamp=ts,
        ))

    return patch


def apply_query_result(query_report: str,
                       query_result: Optional[Dict] = None) -> StatePatch:
    patch = StatePatch(update_type="evidence_update", source_agent="query_agent")
    if not query_report and not query_result:
        return patch
    ts = _now_iso()

    _q_tags = ["query_agent"]
    if query_result and query_result.get("evidence_unavailable"):
        for path in ("K.query_report", "K.query_sources", "K.market_demand", "K.market_info",
                     "K.rag_sources", "C.crop_info", "C.growth_stage", "C.pest_disease", "C.nutrition"):
            patch.items.append(StatePatchItem(path, None, True, source="query_agent.no_dated_evidence",
                                  timestamp=ts, dependency_tags=_q_tags, update_trigger="evidence_unavailable"))
        return patch
    if query_report:
        it = _item("K.query_report", query_report, "query_agent.query_report", ts,
                   reliability_flag="normal", dependency_tags=(
                       ["K.query_sources"] if (query_result or {}).get("query_sources") else list(_q_tags)))
        if it:
            patch.items.append(it)

    if query_result:
        exec_results = query_result.get("execution_results", [])
        rag_sources = []
        for er in exec_results:
            src = er.get("source") or er.get("sources")
            if src:
                rag_sources.append(src)
        if rag_sources:
            it = _item("K.rag_sources", rag_sources, "query_agent.rag_sources", ts,
                       reliability_flag="normal", dependency_tags=list(_q_tags))
            if it:
                patch.items.append(it)

        crop_info = query_result.get("crop_info")
        it = _item("C.crop_info", crop_info, "query_agent.crop_info", ts,
                   reliability_flag="normal", dependency_tags=list(_q_tags))
        if it:
            patch.items.append(it)

        growth_stage = query_result.get("growth_stage")
        it = _item("C.growth_stage", growth_stage, "query_agent.growth_stage", ts,
                   reliability_flag="normal", dependency_tags=list(_q_tags))
        if it:
            patch.items.append(it)

        disease_risks = query_result.get("disease_risks")
        it = _item("C.pest_disease", disease_risks, "query_agent.disease_risks", ts,
                   reliability_flag="normal", dependency_tags=list(_q_tags))
        if it:
            patch.items.append(it)

        nutrition_needs = query_result.get("nutrition_needs")
        it = _item("C.nutrition", nutrition_needs, "query_agent.nutrition_needs", ts,
                   reliability_flag="normal", dependency_tags=list(_q_tags))
        if it:
            patch.items.append(it)

        market_demand = query_result.get("market_demand")
        it = _item("K.market_info", market_demand, "query_agent.market_demand", ts,
                   reliability_flag="normal", dependency_tags=list(_q_tags))
        if it:
            patch.items.append(it)
        it = _item("K.market_demand", market_demand, "query_agent.market_demand", ts,
                   reliability_flag="normal", dependency_tags=list(_q_tags))
        if it:
            patch.items.append(it)

        query_sources = query_result.get("query_sources")
        it = _item("K.query_sources", query_sources, "query_agent.query_sources", ts,
                   reliability_flag="normal", dependency_tags=list(_q_tags))
        if it:
            patch.items.append(it)

    return patch


def apply_decision_result(spray_decision: Optional[Dict],
                          harvest_decision: Optional[Dict]) -> StatePatch:
    patch = StatePatch(update_type="action_update", source_agent="decision_agent")
    if not spray_decision and not harvest_decision:
        return patch
    ts = _now_iso()

    _d_tags = ["decision_agent"]

    if spray_decision:
        it = _item("A.spray_decision", spray_decision, "decision_agent.spray_decision", ts,
                   reliability_flag="normal", dependency_tags=list(_d_tags))
        if it:
            patch.items.append(it)

    if harvest_decision:
        it = _item("A.harvest_decision", harvest_decision, "decision_agent.harvest_decision", ts,
                   reliability_flag="normal", dependency_tags=list(_d_tags))
        if it:
            patch.items.append(it)

    return patch


def apply_prompt_generation_result(fitted_harvest_data, fitted_spray_data=None, observations=None):
    patch = StatePatch(update_type="evidence_update", source_agent="prompt_generation_agent")
    if observations:
        patch.items.append(StatePatchItem("L.environment_config", observations, True,
            source="plot_environment_options", reliability_flag="observed",
            dependency_tags=["plot_measurements"], update_trigger="new_observation"))
    for name, estimates in (("fitted_harvest_data", fitted_harvest_data),
                            ("fitted_spray_data", fitted_spray_data)):
        if observations or estimates:
            patch.items.append(StatePatchItem("C." + name, estimates or None, True,
                source="prompt_generation_agent." + name,
                reliability_flag="fitted" if estimates else "unknown",
                dependency_tags=["L.environment_config"], update_trigger="data_matching"))
    return patch


def _iter_alns_assignments(alns_result: Any) -> List[Dict[str, Any]]:
    assignments: List[Dict[str, Any]] = []
    if not isinstance(alns_result, dict) or not alns_result:
        if isinstance(alns_result, list):
            for t in alns_result:
                if isinstance(t, dict):
                    assignments.append(dict(t))
        return assignments

    legacy = alns_result.get("task_list") or alns_result.get("tasks")
    if isinstance(legacy, list):
        for t in legacy:
            if isinstance(t, dict):
                assignments.append(dict(t))
        if assignments:
            return assignments

    for plot_id, plot_tasks in alns_result.items():
        if not isinstance(plot_tasks, dict):
            continue
        for task_type, task_info in plot_tasks.items():
            if not isinstance(task_info, dict):
                continue
            entry: Dict[str, Any] = {"plot_id": plot_id, "task_type": task_type}
            for k in (
                "task_id", "machine_id", "machine_type", "machine_name",
                "start_time", "completion_time", "work_time", "area",
                "task_name_cn", "fuel", "fuel_usage", "material", "material_usage",
                "material_requirements", "visit_tasks", "support_machine_ids", "predecessors",
                "team_reserve", "team_rates", "travel_hours", "route_known",
                "machine_predecessors", "team_fuel", "team_capacity", "start_at", "finish_at", "planning_date", "completed_predecessors", "fuel_available", "window_start", "window_end", "release_at", "expires_at",
            ):
                if k in task_info and task_info[k] is not None:
                    v = task_info[k]
                    if k == "machine_materials":
                        continue
                    entry[k] = v
            assignments.append(entry)
    return assignments


def _compute_consumption_detail(
    assignments: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    try:
        if not assignments:
            return None
        fert_by_plot: Dict[Any, Dict[str, float]] = {}
        pest_by_plot: Dict[Any, Dict[str, float]] = {}
        seed_used_by_plot: Dict[Any, float] = {}
        by_plot_task: Dict[str, Dict[str, Any]] = {}

        def _plot_key_of(assignment: Dict[str, Any], fallback: Any) -> Any:
            return assignment.get("plot_idx", assignment.get("plot_id", fallback))

        for a in assignments:
            if not isinstance(a, dict):
                continue
            mreq = a.get("material_requirements")
            if not isinstance(mreq, dict):
                continue
            _plot_key = _plot_key_of(a, id(mreq))
            _task_type = normalize_task_type(
                a.get("task_type"), a.get("task_name_cn"), a.get("task_name")
            )
            _pt_key = f"{_plot_key}:{_task_type}"
            _pt_entry = by_plot_task.setdefault(_pt_key, {})
            fc = mreq.get("fertilizer_consumption")
            if isinstance(fc, dict):
                _slot = fert_by_plot.setdefault(_plot_key, {})
                for name, qty in fc.items():
                    try:
                        _q = float(qty)
                        _slot[name] = max(_slot.get(name, 0.0), _q)
                        _pt_entry.setdefault("fertilizers", {})[name] = _q
                    except (TypeError, ValueError):
                        continue
            pc = mreq.get("pesticide_consumption")
            if isinstance(pc, dict):
                _slot = pest_by_plot.setdefault(_plot_key, {})
                for name, qty in pc.items():
                    try:
                        _q = float(qty)
                        _slot[name] = max(_slot.get(name, 0.0), _q)
                        _pt_entry.setdefault("pesticides", {})[name] = _q
                    except (TypeError, ValueError):
                        continue
            sc = mreq.get("seed_consumption")
            if sc is not None:
                try:
                    seed_used_by_plot[_plot_key] = float(sc)
                    _pt_entry["seeds"] = float(sc)
                except (TypeError, ValueError):
                    pass
            if not _pt_entry:
                by_plot_task.pop(_pt_key, None)

        fert_used: Dict[str, float] = {}
        for _slot in fert_by_plot.values():
            for name, qty in _slot.items():
                fert_used[name] = fert_used.get(name, 0.0) + qty
        pest_used: Dict[str, float] = {}
        for _slot in pest_by_plot.values():
            for name, qty in _slot.items():
                pest_used[name] = pest_used.get(name, 0.0) + qty
        seed_used = sum(seed_used_by_plot.values())

        if not fert_used and not pest_used and seed_used <= 0.0:
            return None

        by_plot: Dict[str, Dict[str, Any]] = {}
        _plot_keys = set(fert_by_plot) | set(pest_by_plot) | set(seed_used_by_plot)
        for _pk in _plot_keys:
            _entry: Dict[str, Any] = {}
            if fert_by_plot.get(_pk):
                _entry["fertilizers"] = dict(fert_by_plot[_pk])
            if pest_by_plot.get(_pk):
                _entry["pesticides"] = dict(pest_by_plot[_pk])
            if _pk in seed_used_by_plot:
                _entry["seeds"] = seed_used_by_plot[_pk]
            if _entry:
                by_plot[str(_pk)] = _entry

        detail: Dict[str, Any] = {}
        if fert_used:
            detail["fertilizers"] = fert_used
        if pest_used:
            detail["pesticides"] = pest_used
        if seed_used > 0.0:
            detail["seeds"] = seed_used
        if by_plot:
            detail["by_plot"] = by_plot
        if by_plot_task:
            detail["by_plot_task"] = by_plot_task
        return detail or None
    except Exception:
        return None


def apply_alns_result(alns_result: Dict[str, Any],
                      session_id: Optional[str] = None,
                      existing_inventory: Optional[Dict[str, Any]] = None) -> StatePatch:
    patch = StatePatch(update_type="execution_update", source_agent="alns")
    ts = _now_iso()
    src_tag = f"alns/{session_id}" if session_id else "alns"

    _alns_tags = ["alns", "allocation"]

    assignments = _iter_alns_assignments(alns_result)

    def selection_field(path, value, tags):
        patch.items.append(StatePatchItem(path=path, value=value, provided=True,
            source=src_tag, timestamp=ts, reliability_flag="normal", dependency_tags=list(tags)))

    selection_field("M.task_assignment", assignments, _alns_tags)
    selection_field("M.alns_assignment", {"assignment_count": len(assignments),
                                          "assignments": assignments}, _alns_tags)
    for field, key in (("task_start_times", "start_time"), ("task_complete_times", "completion_time")):
        selection_field("M." + field, {f"{a['plot_id']}:{a['task_type']}": a[key]
                                      for a in assignments}, _alns_tags)
    selection_field("R.consumption_rate", {f"{a['plot_id']}:{a['task_type']}": a["fuel_usage"]
                    for a in assignments if "fuel_usage" in a}, ["alns", "material"])
    selection_field("R.raw.planned_consumption", _compute_consumption_detail(assignments) or {},
                    ["alns", "material"])

    it = _item("H.alns_task_history", assignments, f"{src_tag}.assignments", ts,
               reliability_flag="normal", dependency_tags=list(_alns_tags))
    if it:
        patch.items.append(it)

    return patch


def apply_machine_feedback(feedback: Dict[str, Any],
                           existing_fault_records: Optional[List] = None,
                           existing_feedback_history: Optional[List] = None,
                           existing_machine_feedback: Optional[Dict] = None,
                           existing_fuel_status: Optional[Dict] = None,
                           existing_alns_task_history: Optional[List] = None,
                           existing_replan_queue: Optional[List] = None) -> StatePatch:
    patch = StatePatch(update_type="execution_update", source_agent="websocket")
    if not feedback:
        return patch
    ts = feedback.get("update_time") or _now_iso()
    machine_id = feedback.get("machine_id", "unknown")

    _fb_tags = ["machine_feedback", str(machine_id)]

    feedback_container: Dict[str, Any] = {}
    if isinstance(existing_machine_feedback, dict) and existing_machine_feedback:
        _looks_flat = any(
            _k in existing_machine_feedback
            for _k in ("status", "oil_left", "fuel_level", "oil_level",
                       "error_report", "fault_info", "progress", "task_progress")
        )
        if _looks_flat:
            _prev_id = str(existing_machine_feedback.get("machine_id", "unknown"))
            feedback_container[_prev_id] = existing_machine_feedback
        else:
            feedback_container.update(existing_machine_feedback)
    last = dict(feedback_container.get(str(machine_id), {}))
    last.pop("task_complete", None)
    last.update(feedback)
    if feedback.get("task_complete"):
        last["current_task_id"] = None
        last.pop("task_id", None)
        last["status"] = feedback.get("status", "空闲")
    feedback_container[str(machine_id)] = last
    it = _item("M.machine_feedback", feedback_container, f"websocket.{machine_id}", ts,
               reliability_flag="normal", dependency_tags=list(_fb_tags),
               update_trigger="machine_feedback")
    if it:
        patch.items.append(it)

    progress = _first_present(feedback, ["progress", "task_progress"])
    current_pp = _first_present(feedback, ["current_path_point", "current_path_index"])
    total_pp = _first_present(feedback, ["total_path_points", "total_path_point"])
    if progress is not None or current_pp is not None or total_pp is not None:
        progress_record = {
            "machine_id": machine_id,
            "progress": progress,
            "current_path_point": current_pp,
            "total_path_points": total_pp,
        }
        it = _item("M.task_progress", progress_record,
                   f"websocket.{machine_id}.progress", ts,
                   reliability_flag="normal", dependency_tags=list(_fb_tags),
                   update_trigger="machine_feedback")
        if it:
            patch.items.append(it)

    fuel_val = _first_present(feedback, ["oil_left", "fuel_level", "oil_level"])
    if fuel_val is not None:
        fuel_container: Dict[str, Any] = {}
        if isinstance(existing_fuel_status, dict) and existing_fuel_status:
            if "fuel" in existing_fuel_status and "machine_id" in existing_fuel_status:
                _prev_id = str(existing_fuel_status.get("machine_id", "unknown"))
                fuel_container[_prev_id] = existing_fuel_status
            else:
                fuel_container.update(existing_fuel_status)
        fuel_container[str(machine_id)] = {
            "machine_id": machine_id,
            "fuel": fuel_val,
            "update_time": ts,
        }
        it = _item("R.fuel_status",
                   fuel_container,
                   f"websocket.{machine_id}.fuel", ts,
                   reliability_flag="normal", dependency_tags=["machine_feedback", "fuel", str(machine_id)],
                   update_trigger="machine_feedback")
        if it:
            patch.items.append(it)

    error_report = feedback.get("error_report") or feedback.get("fault_info")
    if error_report:
        existing_faults: List = list(existing_fault_records) if existing_fault_records else []
        existing_faults.append({"machine_id": machine_id, "fault": error_report, "ts": ts})
        it = _item("H.fault_records", existing_faults, f"websocket.{machine_id}.fault", ts,
                   reliability_flag="anomaly", dependency_tags=["machine_feedback", "fault", str(machine_id)],
                   update_trigger="machine_feedback")
        if it:
            patch.items.append(it)

    existing_fb: List = list(existing_feedback_history) if existing_feedback_history else []
    existing_fb.append({"machine_id": machine_id, "event": feedback, "ts": ts})
    it = _item("H.feedback_history", existing_fb, f"websocket.{machine_id}", ts,
               reliability_flag="normal", dependency_tags=list(_fb_tags),
               update_trigger="machine_feedback")
    if it:
        patch.items.append(it)

    task_complete = feedback.get("task_complete")
    if task_complete:
        _existing_history: List = []
        try:
            _eh = _unwrap_state_record(existing_alns_task_history)
            if isinstance(_eh, list):
                _existing_history = list(_eh)
        except Exception:
            _existing_history = []
        _existing_history.append(
            {"machine_id": machine_id, "event": task_complete, "ts": ts}
        )
        it = _item("H.alns_task_history",
                   _existing_history,
                   f"websocket.{machine_id}", ts,
                   reliability_flag="normal", dependency_tags=["machine_feedback", "task_complete", str(machine_id)],
                   update_trigger="machine_feedback")
        if it:
            patch.items.append(it)

    trigger = _classify_feedback_trigger(feedback)
    _fb_plot = _first_present(feedback, ["plot_id", "plotId", "plot_idx", "field_id"])
    _fb_task_id = _first_present(feedback, ["task_id", "taskId", "current_task_id"])
    _fb_task_type = normalize_task_type(
        feedback.get("task_type"), feedback.get("task_name_cn"),
        feedback.get("task_name"),
    )
    _fb_progress = _first_present(feedback, ["progress", "task_progress"])
    _fb_actual = _first_present(
        feedback, ["actual_consumption", "consumed_materials", "material_used"]
    )
    trigger_record = {
        "machine_id": machine_id, "ts": ts,
        "plot_id": _fb_plot, "task_id": _fb_task_id,
        "task_type": _fb_task_type, "progress": _fb_progress,
        **trigger,
    }
    if _fb_actual is not None:
        trigger_record["actual_consumption"] = _fb_actual
    it = _item("M.raw.feedback_trigger", trigger_record,
               f"websocket.{machine_id}.trigger", ts,
               reliability_flag="normal", dependency_tags=["machine_feedback", "trigger", str(machine_id)],
               update_trigger="machine_feedback")
    if it:
        patch.items.append(it)
    if trigger.get("replan"):
        _existing_queue = list(_unwrap_state_record(existing_replan_queue) or [])
        _new_entry = {
            "machine_id": machine_id, "reason": trigger.get("reason"),
            "ts": ts, "plot_id": _fb_plot, "task_id": _fb_task_id,
            "task_type": _fb_task_type, "progress": _fb_progress,
        }
        if _fb_actual is not None:
            _new_entry["actual_consumption"] = _fb_actual
        _existing_queue.append(_new_entry)
        it = _item("M.raw.feedback_replan_queue", _existing_queue,
                   f"websocket.{machine_id}.replan_queue", ts,
                   reliability_flag="normal",
                   dependency_tags=["machine_feedback", "replan", str(machine_id)],
                   update_trigger="machine_feedback")
        if it:
            patch.items.append(it)

    return patch
