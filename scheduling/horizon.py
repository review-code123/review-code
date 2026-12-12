"""Adapt field tasks and the current machinery pool to a rolling ALNS search."""
from collections import Counter
from itertools import combinations
from math import inf, isfinite
from time import time
from functools import lru_cache

from scheduling.alns import Visit, realize
from scheduling.route_distance import calculate_route_distance, configured_origin


def material_amounts(requirements):
    amounts = {}
    for group, field in (("fertilizers", "fertilizer_consumption"),
                         ("pesticides", "pesticide_consumption")):
        for name, quantity in requirements.get(field, {}).items():
            amounts[(group, name)] = float(quantity)
    if "seed_consumption" in requirements:
        amounts[("seeds", "")] = float(requirements["seed_consumption"])
    return amounts


def stock_amounts(inventory):
    amounts = {}
    for group in ("fertilizers", "pesticides"):
        for name, qty in (inventory.get(group) or {}).items():
            if qty is not None and isfinite(float(qty)):
                amounts[(group, name)] = float(qty)
    if inventory.get("seeds") is not None and isfinite(float(inventory["seeds"])):
        amounts[("seeds", "")] = float(inventory["seeds"])
    return amounts


def machine_id(machine):
    return str(getattr(machine, "machine_id", None) or getattr(machine, "name1", ""))


def predecessor_key(plot, reference):
    """Allow a local task name or a cross-plot reference such as 2:tillage."""
    origin, separator, task = reference.partition(":")
    if not separator:
        return int(plot), reference
    if not origin.isdecimal() or int(origin) < 1 or not task or ":" in task:
        raise ValueError("Invalid predecessor reference")
    return int(origin), task


def rolling_status(status, previous, fixed, now):
    """Carry reservations and previous schedule references into this horizon's clock."""
    status = {plot: dict(info, tasks={t: dict(r) for t, r in info.get("tasks", {}).items()})
              for plot, info in (status or {}).items()}
    epoch = time()
    locked = {r.get("task_id") for r in fixed if r.get("task_id")}
    for row in [*previous, *fixed]:
        task_id = row.get("task_id")
        plot, task = int(row["plot_id"]), row["task_type"]
        if task not in status.get(plot, {}).get("tasks", {}) and task_id not in locked:
            continue
        tasks = status.setdefault(plot, {}).setdefault("tasks", {})
        entry = tasks.setdefault(task, {})
        if task_id in locked:
            entry.update(fixed=True, machine_id=row.get("machine_id"),
                         support_machine_ids=row.get("support_machine_ids", []),
                         material_requirements=row.get("material_requirements", {}))
        elif not entry.get("completed"):
            entry["previous_machine_id"] = str(row["machine_id"])
            if row.get("start_at") is not None:
                entry["previous_start"] = now + (row["start_at"] - epoch) / 3600
            if row.get("finish_at") is not None:
                entry.setdefault("due", now + (row["finish_at"] - epoch) / 3600)
    return status


def schedule_fields(available, plots, areas, now, positions, status, tasks_for,
                    capabilities, parameters, distance, names, material_for, *,
                    inventory=None, admitted=None, iterations=25_000):
    from farm_inputs.farm_resources_config import WAREHOUSE_INVENTORY_CONFIG
    budget = stock_amounts(WAREHOUSE_INVENTORY_CONFIG if inventory is None else inventory)
    allowed = None if admitted is None else {
        (str(a["plot_id"]), a["task_type"]) for a in admitted
    }
    status = status or {}
    if admitted:
        from copy import deepcopy
        status = {p: {"tasks": deepcopy(info.get("tasks", {}))} for p, info in status.items()}
        supplied = set(status)
        for action in admitted:
            plot = int(action["plot_id"])
            tasks = status.setdefault(plot, {"tasks": {}})["tasks"]
            if plot in supplied and action["task_type"] not in tasks:
                continue
            row = tasks.setdefault(action["task_type"], {"required": True})
            for field in ("window_start", "window_end", "due"):
                if field in action:
                    combine = max if field == "window_start" else min
                    row[field] = combine(row.get(field, action[field]), action[field])
            for pred, lag in action.get("predecessors", {}).items():
                rules = row.setdefault("predecessors", {})
                rules[pred] = max(rules.get(pred, 0), lag)
    occupied, completed = set(), {}
    for plot, info in status.items():
        for task, row in info.get("tasks", {}).items():
            if row.get("completed"):
                end = row.get("end_time")
                completed[plot, task] = now if end is None else end
            elif row.get("in_progress") or row.get("assigned") or row.get("fixed"):
                obj = row.get("machine_materials")
                mid = row.get("machine_id") or machine_id(obj)
                occupied.add(str(mid))
                occupied.update(map(str, row.get("support_machine_ids", [])))
                for k, q in material_amounts(row.get("material_requirements") or {}).items():
                    budget[k] = budget.get(k, 0) - q

    def point(value):
        if (isinstance(value, (list, tuple)) and len(value) == 2
                and all(isinstance(x, (int, float)) and isfinite(x) for x in value)):
            return tuple(value)
        return None

    @lru_cache(maxsize=None)
    def route_km(origin, destination):
        return calculate_route_distance(origin, destination, distance)[0] / 1000

    visits, details, routes, energy = [], {}, {}, {}
    depot = configured_origin()
    located = {}
    reserves = {}
    limits = {}
    for kind, machines in available.items():
        for m in machines:
            mid = machine_id(m)
            try:
                params = {k: float(value) for k, value in parameters(m).items()}
                if kind == "运输车" and not isfinite(params["work_speed"]):
                    params["work_speed"] = 0.0
                fuel = float(getattr(m, "oil_left", 0) or 0)
                reserve = float(getattr(m, "safe_oil_threshold", 0) or 0)
                capacity = float(getattr(m, "oil_capacity", fuel) or 0)
            except (TypeError, ValueError, IndexError, OverflowError):
                continue
            if (not mid or not all(isfinite(v) and v >= 0 for v in params.values())
                    or params["road_speed"] <= 0 or kind != "运输车" and params["work_speed"] <= 0):
                continue
            if (not isfinite(fuel) or fuel <= 0 or getattr(m, "error_report", None)
                    or getattr(m, "status", "空闲") not in ("空闲", "idle", "available", "待命")):
                continue
            rates = params["work_fuel"], params["road_fuel"]
            if (not all(isfinite(x) and x >= 0 for x in (*rates, reserve, capacity))
                    or min(fuel, capacity) <= reserve):
                continue
            reserves[mid] = reserve
            limits[mid] = dict(work_speed=float(params["work_speed"]), work_fuel=rates[0],
                               road_fuel=rates[1], road_speed=float(params["road_speed"]))
            energy[mid] = (*rates, min(fuel, capacity) - reserve)
            for dest in plots:
                for source in (None, *plots):
                    origin = (positions or {}).get(source) if source is not None else getattr(m, "current_position", None)
                    if source is None and origin is None and not getattr(m, "unmapped_fix", False):
                        origin = depot
                    origin = point(origin)
                    target = point((positions or {}).get(dest))
                    located[mid, source, dest] = origin is not None and target is not None
                    km = route_km(tuple(origin) if origin else None, tuple(target) if target else None)
                    routes[mid, source, dest] = km / params["road_speed"]
    for plot in sorted(set(plots)):
        if not 0 <= plot < len(areas) or areas[plot] <= 0:
            continue
        rows = status.get(plot, {}).get("tasks", {})
        required, materials = tasks_for(plot, areas[plot])
        if "tasks" in status.get(plot, {}):
            required = [t for t, row in rows.items() if row.get("required") and t in names]
        pending = [t for t in required if not any(rows.get(t, {}).get(k)
                   for k in ("completed", "in_progress", "assigned", "fixed"))
                   and (allowed is None or (str(plot), t) in allowed)]
        for kind, machines in available.items():
            if kind == "运输车":
                continue
            compatible = [t for t in pending if t in capabilities(kind)]
            for machine in machines if compatible else ():
                mid = machine_id(machine)
                if mid not in energy or mid in occupied:
                    continue
                params = limits[mid]
                travel = routes[mid, None, plot]
                for size in range(1, len(compatible) + 1):
                    for bundle in combinations(compatible, size):
                        areas_by_task = {t: rows.get(t, {}).get("remaining_area", areas[plot]) for t in bundle}
                        if any(not isinstance(a, (int, float)) or not isfinite(a) or a <= 0 or a > areas[plot] + 1e-7
                               for a in areas_by_task.values()):
                            continue
                        area = max(areas_by_task.values())
                        duration = area / params["work_speed"]
                        if duration * params["work_fuel"] > energy[mid][2]:
                            continue
                        demand, previous, preds = Counter(), [], {}
                        scoped = {}
                        for t in bundle:
                            row = rows.get(t, {})
                            scoped[t] = material_for(t, materials, plot, areas_by_task[t])
                            if scoped[t] is None:
                                break
                            amounts = material_amounts(scoped[t])
                            if t in ("fertilization", "sowing", "pest_control") and (
                                    not amounts or any(not isfinite(q) or q <= 0 for q in amounts.values())):
                                break
                            demand.update(amounts)
                            previous.append(row.get("previous_machine_id"))
                            before = dict(row.get("predecessors", {}))
                            if "tillage" in names and t in ("fertilization", "sowing"):
                                for earlier in ("tillage", "fertilization")[:1 if t == "fertilization" else 2]:
                                    if earlier in required:
                                        before.setdefault(earlier, 0)
                            for reference, lag in before.items():
                                predecessor = predecessor_key(plot, reference)
                                if predecessor[0] != plot or predecessor[1] not in bundle or lag > 0:
                                    preds[predecessor] = max(lag, preds.get(predecessor, 0))
                        else:
                            supports = available.get("运输车", []) if kind == "收获机" else [None]
                            for support in supports:
                                team = (mid,)
                                if support is not None:
                                    sid = machine_id(support)
                                    if sid not in energy or sid == mid:
                                        continue
                                    team += (sid,)
                                v = Visit(plot, bundle, team, duration, travel,
                                          max(rows.get(t, {}).get("window_start", now) for t in bundle),
                                          min(rows.get(t, {}).get("window_end", now + 24) for t in bundle),
                                          min(rows.get(t, {}).get("due", inf) for t in bundle),
                                          tuple(demand.items()), tuple(preds.items()),
                                          sum(p is not None and p != mid for p in previous),
                                          tuple(rows[t]["previous_start"] for t in bundle
                                                if "previous_start" in rows.get(t, {})))
                                visits.append(v)
                                details[v] = (machine, kind, scoped, areas_by_task)
    result = {}
    epoch = time()
    previous = {}
    for v, start, end in realize(visits, budget, now, completed, occupied, iterations,
                                 routes=routes, energy=energy):
        machine, kind, scoped, areas_by_task = details[v]
        machine_predecessors = [previous[m] for m in v.machines if m in previous]
        legs = {m: routes[m, previous[m][0] if m in previous else None, v.plot] for m in v.machines}
        route_known = all(located[m, previous[m][0] if m in previous else None, v.plot] for m in v.machines)
        fuel_needs = {m: energy[m][0] * v.duration + energy[m][1] * legs[m] for m in v.machines}
        previous.update(dict.fromkeys(v.machines, (v.plot, v.tasks[0])))
        for task in v.tasks:
            info = dict(machine_materials=machine, machine_id=v.machines[0], machine_type=kind,
                        machine_name=getattr(machine, "name1", v.machines[0]), start_time=start,
                        completion_time=end, work_time=v.duration, area=areas_by_task[task],
                        task_type=task, task_name_cn=names[task], fuel_usage=fuel_needs[v.machines[0]],
                        team_fuel=fuel_needs, team_capacity={m: energy[m][2] for m in v.machines},
                        team_reserve={m: reserves[m] for m in v.machines},
                        team_rates={m: limits[m] for m in v.machines},
                        travel_hours=legs, route_known=route_known,
                        machine_predecessors=machine_predecessors,
                        start_at=epoch + 3600 * (start - now), finish_at=epoch + 3600 * (end - now),
                        support_machine_ids=list(v.machines[1:]), visit_tasks=list(v.tasks),
                        predecessors=[[p, t, lag] for (p, t), lag in v.predecessors],
                        completed_predecessors={f"{p}:{t}": completed[p, t] for (p, t), _ in v.predecessors
                                                if (p, t) in completed},
                        release_at=epoch + 3600 * max(0, start - max(legs.values()) - now),
                        expires_at=epoch + 3600 * (v.latest - v.duration - max(legs.values()) - now) if isfinite(v.latest) else None,
                        fuel_available=float(machine.oil_left), window_start=v.earliest,
                        window_end=v.latest if isfinite(v.latest) else None,
                        material_requirements=scoped[task])
            result.setdefault(v.plot, {})[task] = info
    return result
