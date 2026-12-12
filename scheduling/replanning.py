"""Replan admitted actions against the most recent commitments and available stock."""

def _load_master_run_context() -> dict:
    import os as _os
    import json as _json
    ctx = {
        "operation_type": None,
        "session_id": None,
        "state_version": None,
        "shared_state_id": None,
    }
    try:
        _ma_state_file = _os.path.join(
            _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
            "Agents",
            "master_agent_state.json",
        )
        if _os.path.exists(_ma_state_file):
            with open(_ma_state_file, "r", encoding="utf-8") as _f:
                _ma = _json.load(_f)
            ctx["operation_type"] = (
                _ma.get("operation_type") or _ma.get("plan_operation_type")
            )
            ctx["session_id"] = _ma.get("current_session_id")
            ctx["state_version"] = _ma.get("shared_state_version")
            ctx["shared_state_id"] = _ma.get("shared_state_id")
    except Exception:
        pass
    return ctx


def _stamp_allocation_task_ids(allocation_result: dict,
                                  run_context: dict) -> None:
    try:
        if not isinstance(allocation_result, dict) or not allocation_result:
            return
        op = str(run_context.get("operation_type") or "alns")
        sess = str(run_context.get("session_id")
                   if run_context.get("session_id") is not None else "0")
        ver = str(run_context.get("state_version")
                  if run_context.get("state_version") is not None else "0")
        for plot_key, tasks in allocation_result.items():
            if not isinstance(tasks, dict):
                continue
            for task_type, task_info in tasks.items():
                if not isinstance(task_info, dict):
                    continue
                if not task_info.get("task_id"):
                    task_info["task_id"] = f"{op}:{sess}:{ver}:{plot_key}:{task_type}"
                task_info.setdefault("operation_type", op)
                task_info.setdefault("task_operation_type", op)
                task_info.setdefault("task_plot_id", plot_key)
                task_info.setdefault("task_type_name", task_type)
                task_info.setdefault("task_session_id", sess)
                task_info.setdefault("task_state_version", ver)
    except Exception:
        return


def replan_horizon(allocator, **kwargs):
    """Use the same admitted actions, prescriptions and stock as mission planning."""
    from scheduling.resource_constraints import fleet_for_horizon
    from scheduling.horizon import rolling_status
    from shared_state.executability import assess, fixed_visits, resources_permitted, timestamp
    from shared_state.manager import SharedStateManager
    from shared_state.persistence import SharedStatePersistence
    context = _load_master_run_context()
    state_id = context.get("shared_state_id")
    if not state_id:
        return {}
    persistence = SharedStatePersistence()
    ss = persistence.load_latest_snapshot(state_id)
    if ss is None:
        return {}
    fields = ss.M.raw.get("horizon_fields", {})
    judgments = assess(ss).judgments
    candidates = ss.A.raw.get("candidates", {})
    admitted = [a for key, a in candidates.items() if judgments[key]["adm"]
                and a["task_type"] in fields.get(str(a["plot_id"]), {}).get("tasks", ())]
    kwargs["available_machines"] = fleet_for_horizon(
        kwargs["available_machines"], ss.M.to_dict(), ss.R.to_dict())
    prescriptions = {int(p): info["materials"] for p, info in fields.items()}
    if allocator.__name__ == "get_tillage_allocation_result":
        kwargs["plot_material_requirements"] = prescriptions
    elif allocator.__name__ == "get_guan_allocation_result":
        soil = dict(kwargs.get("plot_soil_conditions") or {})
        for plot, material in prescriptions.items():
            soil[plot] = dict(soil.get(plot, {}), material_requirements=material)
        kwargs["plot_soil_conditions"] = soil
    inventory = ss.R.warehouse_inventory
    kwargs["plot_completion_status"] = rolling_status(kwargs.get("plot_completion_status"),
        ss.M.task_assignment.value if ss.M.task_assignment else [], fixed_visits(ss), kwargs.get("current_time", 0))
    result = {}
    if resources_permitted(ss, timestamp(ss.current_date)):
        result = allocator(**kwargs, admitted=admitted, inventory=inventory.value if inventory else {})
    for rows in result.values():
        for row in rows.values():
            row["planning_date"] = ss.current_date
    context["state_version"] = ss.version
    _stamp_allocation_task_ids(result, context)
    manager = SharedStateManager(initial_master_state={}, state_id=ss.state_id,
                                 persistence=persistence, _restored_state=ss)
    if not manager.record_alns_result(result, session_id=context["session_id"], expected_version=ss.version):
        return {}
    for rows in result.values():
        for row in rows.values():
            row["shared_state_id"] = ss.state_id
    # The terminal has one active destination per machine. Later visits remain in
    # the persisted plan until completion triggers the next rolling horizon.
    return {plot: ready for plot, rows in result.items()
            if (ready := {task: row for task, row in rows.items() if not row["machine_predecessors"]})}
