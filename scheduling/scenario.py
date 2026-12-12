"""Build one horizon from the three existing agronomic scenario generators."""
from scheduling.resource_constraints import collect_unavailable_machines, filter_machine_pools, fleet_for_horizon


OBSERVATION_FIELDS = ("soil_ph", "soil_temp", "soil_moisture", "soil_hardness",
                      "nitrogen_content", "phosphorus_content", "potassium_content",
                      "rainfall", "temperature", "humidity", "wind_speed", "light_intensity",
                      "leaf_yellowing_levels", "root_expansion_levels")


def plan_scenario(env, request, areas, observations, machines, groups, check_conditions,
                  generate_tasks, allocator, task_names, positions, print_machines, stage):
    constraints = (request or {}).get("constraints", {})
    admitted = constraints.get("action_set", []) if request is not None else None
    allowed = None if admitted is None else {(str(a["plot_id"]), a["task_type"]) for a in admitted}
    machine_state = constraints.get("machine_state") or {}
    filter_machine_pools(machines, collect_unavailable_machines(machine_state), prune_total=True)
    available = {name: machines[key][1] for name, key in groups.items() if key in machines}
    available = fleet_for_horizon(available, machine_state, constraints.get("material_state") or {})
    print_machines(available, {name: machines[key][0] for name, key in groups.items() if key in machines})
    material_record = (constraints.get("material_state") or {}).get("warehouse_inventory") or {}
    inventory = material_record.get("value", {}) if request is not None else None
    fields, requirements, display = {}, {}, {}
    matched = {str(a["plot_id"]): a["field_values"] for a in admitted or [] if a.get("field_values")}
    env.plot_detections = {str(a["plot_id"]): a["plot_detection"] for a in admitted or []
                           if a["task_type"] == "pest_control" and a.get("plot_detection")}
    env.preventive_targets = {str(a["plot_id"]): a["target_disease"] for a in admitted or []
                              if a["task_type"] == "pest_control" and a.get("target_disease")}
    for plot, (area, observation) in enumerate(zip(areas, observations), 1):
        if allowed is not None and not any(p == str(plot) for p, _ in allowed):
            # Keep an empty plot in the monitor without creating tasks for it.
            fields[plot], requirements[plot], display[plot] = {"tasks": {}}, {}, {}
            continue
        if str(plot) in matched:
            values = matched[str(plot)]
            source = observation or (None,) * len(OBSERVATION_FIELDS)
            observation = tuple(values.get(k, v) for k, v in zip(OBSERVATION_FIELDS, source))
        if observation is None or not check_conditions(env, observation):
            continue
        generated = generate_tasks(env, observation, area, plot)
        tasks, material = generated if isinstance(generated, tuple) else (generated, {})
        rows = {}
        for task in tasks:
            for key, name in task_names.items():
                if task.name1.startswith(name):
                    rows[key] = {"required": True, "remaining_area": area}
        fields[plot] = {"tasks": rows}
        requirements[plot] = material
        display[plot] = {key: next(t.name1 for t in tasks if t.name1.startswith(task_names[key]))
                         for key in rows}
    options = {}
    if constraints.get("resources_permitted") is False:
        available = {}
    if stage == "tillage":
        options["plot_material_requirements"] = requirements
    if stage == "management":
        options["plot_soil_conditions"] = {p: {"material_requirements": r} for p, r in requirements.items()}
    from scheduling.horizon import rolling_status
    previous = (machine_state.get("task_assignment") or {}).get("value") or []
    status = rolling_status(fields, previous, constraints.get("fixed_visits", []), env.now)
    result = allocator(available, list(fields), [0, *areas], float(env.now), plot_positions=positions,
                       plot_completion_status=status, inventory=inventory, admitted=admitted, **options)
    for rows in result.values():
        for row in rows.values():
            row["planning_date"] = constraints.get("current_date")
    env.horizon_fields = {str(p): {"materials": requirements[p], "tasks": list(fields[p]["tasks"]),
                                       "area": areas[p - 1]} for p in fields}
    for plot in fields:
        pending = [name for key, name in display[plot].items() if allowed is None or (str(plot), key) in allowed]
        print(f"地块 {plot} 最终任务列表: [{', '.join(pending)}]")
    print("所有地块的农机具组合与物料需求汇总")
    for plot in fields:
        tasks = result.get(plot, {})
        assigned = list(dict.fromkeys(mid for row in tasks.values()
                                      for mid in [row["machine_id"], *row["support_machine_ids"]]))
        print(f"地块 {plot}（面积: {areas[plot - 1]:.2f}亩）分配农机具: [{', '.join(assigned)}]")
        req = requirements[plot]
        print("物料需求: " + ", ".join(str(req[k]) for k in ("fertilizer", "pesticide", "seeds") if k in req))
    print("农机具统一分配结果")
    for plot in fields:
        if plot not in result:
            print(f"地块 {plot} 等待分配")
            continue
        rows = result[plot].values()
        ids = list(dict.fromkeys(mid for row in rows for mid in [row["machine_id"], *row["support_machine_ids"]]))
        end = max(row["completion_time"] for row in rows)
        print(f"地块 {plot} 分配农机具: [{', '.join(ids)}],预计工作时间:{end - env.now:.2f}小时")
    return result
