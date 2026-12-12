"""D-MADE validity, read-only admission and dependency-guided revalidation."""
from collections import defaultdict, deque
from datetime import date, datetime, timezone
import hashlib
import json
import math

from shared_state.models import StateRecord, TaskValidationState


LABELS = {"monitor", "delay", "revise", "cancel", "activate"}
WEATHER = ("rainfall", "temperature", "humidity", "wind_speed")
MATURITY = ("leaf_yellowing_levels", "root_expansion_levels")
MANAGEMENT = ("soil_ph", "soil_temp", "soil_moisture", "nitrogen_content",
              "phosphorus_content", "potassium_content")


def required_fields(stage):
    return WEATHER + (MATURITY if stage == "作物采收" else MANAGEMENT)


ENTRY_FLAGS = ("dependency_allowed", "timing_allowed")
RESOURCE_FLAGS = ("machine_allowed", "resource_allowed")
STAGE_TASKS = {
    "耕整播种": {"tillage", "fertilization", "sowing"},
    "田间管理": {"fertilization", "pest_control", "irrigation"},
    "作物采收": {"harvest"},
}
RESOURCE_PATHS = ("M.machine_status", "M.machine_feedback", "M.machine_objects",
                  "R.warehouse_inventory", "R.fuel_status", "M.task_progress",
                  *("A." + name for name in RESOURCE_FLAGS))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     default=str).encode()).hexdigest()


def record_at(state, path):
    domain, _, field = path.partition(".")
    if field.startswith("raw."):
        raw = getattr(getattr(state, domain, None), "raw", {}).get(field[4:])
        return StateRecord.from_dict(raw) if isinstance(raw, dict) and "reliability_flag" in raw else raw
    return getattr(getattr(state, domain, None), field, None)


def timestamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def usable(record, when):
    if not isinstance(record, StateRecord) or record.value in (None, "", [], {}):
        return False
    if not isinstance(record.source, str) or record.source.strip() in ("", "unknown"):
        return False
    if record.reliability_flag not in (
        "normal", "corrected", "verified", "fitted", "observed", "reliable"
    ) or record.consistency != "consistent":
        return False
    try:
        acquired = timestamp(record.timestamp)
        available = timestamp(record.available_from) if record.available_from else acquired
        return available <= when and (record.valid_until is None or when <= timestamp(record.valid_until))
    except (TypeError, ValueError, AttributeError):
        return False


def sources_available(record, when):
    """Source dates describe evidence availability, not the time of a replay run."""
    rows = record.value if isinstance(record.value, list) else [record.value]
    for row in rows:
        if isinstance(row, dict) and "available_on" in row:
            if not row["available_on"]:
                return False
            try:
                if timestamp(row["available_on"]) > when:
                    return False
            except (TypeError, ValueError, AttributeError):
                return False
    return True


def input_paths(record):
    for tag in getattr(record, "dependency_tags", ()):
        if isinstance(tag, str) and "." in tag and tag.split(".", 1)[0] in {"W", "L", "C", "K", "A", "M", "R", "H"}:
            yield tag


def condition(state, rule, when, seen=()):
    path = rule["path"]
    record = record_at(state, path)
    if not usable(record, when) or (path == "K.query_sources" and not sources_available(record, when)):
        return False
    if path in seen or not all(condition(state, {"path": p}, when, (*seen, path))
                               for p in input_paths(record)):
        return False
    if "record_digest" in rule and digest(record.to_dict()) != rule["record_digest"]:
        return False
    if "equals" in rule:
        return type(record.value) is type(rule["equals"]) and record.value == rule["equals"]
    if "value_digest" in rule:
        return digest(record.value) == rule["value_digest"]
    return True


def completed_lags_met(state, candidate, when):
    """Eq. (4) for registered, already completed prerequisites. Lags are in hours."""
    history = state.H.raw.get("completed_actions", {})
    try:
        for key, lag in candidate.get("completed_lags", {}).items():
            finish = float(history[key])
            if not math.isfinite(finish) or not math.isfinite(lag) or lag < 0:
                return False
            if when.timestamp() < finish + 3600 * lag:
                return False
    except (AttributeError, KeyError, ValueError, TypeError, OverflowError):
        return False
    return True


def operation_day_allowed(candidate, day):
    window = candidate.get("operation_window")
    if window is None:
        return True
    if not isinstance(window, dict) or not {"start", "end"}.intersection(window):
        return False
    try:
        return (("start" not in window or date.fromisoformat(window["start"]) <= day)
                and ("end" not in window or day <= date.fromisoformat(window["end"])))
    except (TypeError, ValueError):
        return False


def rules_valid(rules):
    return isinstance(rules, (tuple, list)) and bool(rules) and all(
        isinstance(r, dict) and isinstance(r.get("path"), str) and "." in r["path"]
        for r in rules)


def admission(state, candidate, label, when):
    from shared_state.adapters import derive_operation_stage
    if label != "activate" or not rules_valid(candidate.get("entry")) or not rules_valid(candidate.get("support")):
        return False
    rules = [rule for rule in candidate.get("entry", []) if rule["path"] not in RESOURCE_PATHS]
    key = f"{candidate.get('date')}|{candidate.get('plot_id')}:{candidate.get('task_type')}"
    if (key in state.H.raw.get("completed_actions", {})
            or candidate.get("plot_id") is None or not candidate.get("task_type")
            or not candidate.get("support") or not rules
            or not completed_lags_met(state, candidate, when)
            or candidate.get("date") != state.current_date):
        return False

    operation = candidate.get("operation")
    if operation and candidate["task_type"] not in STAGE_TASKS.get(derive_operation_stage(operation), ()):
        return False
    if "plot_detection" in candidate:
        path = "C.raw.plot_detections"
        detections = record_at(state, path)
        if (not condition(state, {"path": path}, when) or detections.source != "PD-TR"
                or not isinstance(detections.value, dict)
                or detections.value.get(str(candidate["plot_id"])) != candidate["plot_detection"]):
            return False
    if "field_values" in candidate:
        values = candidate["field_values"]
        plot = str(candidate["plot_id"])
        harvest = candidate["task_type"] == "harvest"
        fitted_path = "C.fitted_harvest_data" if harvest else "C.fitted_spray_data"
        fields = required_fields("作物采收" if harvest else "田间管理")
        if (not isinstance(values, dict) or set(values) != set(fields)
                or not condition(state, {"path": "L.environment_config"}, when)):
            return False
        observations = state.L.environment_config.value
        if not isinstance(observations, dict) or not isinstance(observations.get(plot), dict):
            return False
        for name, value in values.items():
            expected = observations[plot].get(name)
            if expected is None:
                fitted = record_at(state, fitted_path)
                if (not condition(state, {"path": fitted_path}, when)
                        or fitted.reliability_flag != "fitted" or not isinstance(fitted.value, dict)
                        or not isinstance(fitted.value.get(plot), dict)):
                    return False
                estimate = fitted.value[plot].get(name)
                if (not isinstance(estimate, dict) or estimate.get("as_of") != candidate["date"]
                        or estimate.get("reliability") != "fitted" or not estimate.get("provenance")):
                    return False
                expected = estimate.get("value")
            if (type(value) not in (int, float) or not math.isfinite(value)
                    or type(expected) not in (int, float) or expected != value):
                return False
        if harvest and any(values[k] < 2 for k in MATURITY):
            return False
    try:
        if not operation_day_allowed(candidate, date.fromisoformat(candidate["date"])):
            return False
    except (ValueError, TypeError, KeyError):
        return False
    for flag in (*ENTRY_FLAGS, "date_allowed", "environment_allowed"):
        path = "A." + flag
        if record_at(state, path) is not None and not condition(state, {"path": path, "equals": True}, when):
            return False
    return all(condition(state, rule, when) for rule in rules)


def selected_and_fixed(state):
    selected = (state.M.task_assignment.value or []) if state.M.task_assignment else []
    visits = {}
    for row in [*selected, *state.M.raw.get("fixed_visits", [])]:
        task_id = row.get("task_id")
        if not task_id or (task_id in visits and visits[task_id] != row):
            raise ValueError("Missing or conflicting assignment identity")
        visits[task_id] = row
    return list(visits.values())


def fixed_visits(state):
    """An acknowledged visit reserves its whole team and bundle through completion."""
    rows = selected_and_fixed(state)
    done = state.H.raw.get("completed_visits", {})
    fixed = {r.get("task_id") for r in state.M.raw.get("fixed_visits", []) if r.get("task_id")}
    fixed.update(set(state.H.raw.get("visit_receipts", {})) - set(done))
    feedback = state.M.machine_feedback.value if state.M.machine_feedback else {}
    for r in rows:
        for mid in [r.get("machine_id"), *r.get("support_machine_ids", [])]:
            if not mid:
                continue
            entry = feedback.get(str(mid), {})
            task_id = entry.get("current_task_id") or entry.get("task_id")
            if task_id == r["task_id"] and not entry.get("task_complete"):
                fixed.add(task_id)
    groups = {(str(r.get("plot_id")), r.get("machine_id"), r.get("start_at"), tuple(r.get("visit_tasks", ())))
              for r in rows if r.get("task_id") in fixed and r.get("task_id") not in done}
    return [r for r in rows if r.get("task_id") not in done and
            (str(r.get("plot_id")), r.get("machine_id"), r.get("start_at"), tuple(r.get("visit_tasks", ()))) in groups]


def resources_permitted(state, when):
    return all(record_at(state, "A." + flag) is None or
               condition(state, {"path": "A." + flag, "equals": True}, when)
               for flag in RESOURCE_FLAGS)


def valid_joint_assignment(state, assignments, judgments, when):
    """Check a selected batch, including shared stock and machine occupancy."""
    from scheduling.horizon import material_amounts, predecessor_key, stock_amounts
    from scheduling.resource_constraints import (
        collect_unavailable_machines, configured_rates, MACHINE_KINDS, machine_profiles,
    )
    from scheduling.tillage_algorithm import get_all_task_types_for_machine_type
    from scheduling.guan_algorithm import get_all_task_types_for_guan_machine_type
    if not assignments:
        return False
    if not resources_permitted(state, when):
        return False
    for path in ("M.machine_status", "M.machine_feedback", "M.machine_objects", "R.fuel_status"):
        if record_at(state, path) is not None and not condition(state, {"path": path}, when):
            return False
    machine_state = state.M.to_dict()
    unavailable = collect_unavailable_machines(machine_state)
    profiles = machine_profiles(machine_state.get("machine_status"))
    fields = state.M.raw.get("horizon_fields", {})
    fuel_readings = state.R.fuel_status.value if state.R.fuel_status else {}
    inventory = state.R.warehouse_inventory
    budget = stock_amounts(inventory.value) if condition(state, {"path": "R.warehouse_inventory"}, when) else {}
    booked, visits, finish, fuel_used = defaultdict(list), {}, {}, defaultdict(float)
    fixed = fixed_visits(state)
    feedback = state.M.machine_feedback.value if state.M.machine_feedback else {}
    selected_ids = {r["task_id"] for r in assignments}
    if (len(selected_ids) != len(assignments) or not all(selected_ids)
            or selected_ids.intersection(state.H.raw.get("completed_visits", {}))):
        return False
    fixed_ids = {r["task_id"] for r in fixed}
    reserved = defaultdict(set)
    for r in fixed:
        key = (str(r["plot_id"]), r["task_type"])
        for mid in [str(r["machine_id"]), *map(str, r.get("support_machine_ids", []))]:
            reserved[mid].add(key)
            equipment = feedback.get(mid, {})
            if r["task_id"] in selected_ids and (equipment.get("error_report") or equipment.get("fault_info")
                    or equipment.get("status") in ("故障", "离线", "暂停", "低油量", "加油中")):
                return False
        for item, amount in material_amounts(r["material_requirements"]).items():
            budget[item] = budget.get(item, 0) - amount
        finish[":".join(key)] = r["completion_time"]
    if any(q < 0 for q in budget.values()):
        return False
    assignments = [r for r in assignments if r.get("task_id") not in fixed_ids]
    for row in assignments:
        key = f"{row['plot_id']}:{row['task_type']}"
        if not judgments.get(key, {}).get("adm") or key in finish:
            return False
        start, end = row["start_time"], row["completion_time"]
        if not all(math.isfinite(v) for v in (start, end)) or end <= start:
            return False
        duration = end - start
        if not math.isclose(duration, row["work_time"], abs_tol=1e-8):
            return False
        if not math.isclose(row["finish_at"] - row["start_at"], duration * 3600, abs_tol=1e-5):
            return False
        if not math.isfinite(row["release_at"]) or row["release_at"] > row["start_at"]:
            return False
        if row.get("expires_at") is not None and (
                not math.isfinite(row["expires_at"]) or row["expires_at"] < row["release_at"]):
            return False
        if start < row["window_start"] or (row.get("window_end") is not None and end > row["window_end"]):
            return False
        plot = str(row["plot_id"])
        tasks = tuple(sorted(row["visit_tasks"]))
        team = (str(row["machine_id"]), *map(str, row.get("support_machine_ids", [])))
        kind = row["machine_type"]
        if "harvest" in tasks:
            if tasks != ("harvest",) or (kind, len(team)) not in (("带存储装置收获机", 1), ("收获机", 2)):
                return False
        elif (len(team) != 1 or not set(tasks).issubset(
                set(get_all_task_types_for_machine_type(kind)) | set(get_all_task_types_for_guan_machine_type(kind)))):
            return False
        mandatory = {"sowing": "seed_consumption", "fertilization": "fertilizer_consumption",
                     "pest_control": "pesticide_consumption"}.get(row["task_type"])
        quantities = material_amounts(row.get("material_requirements", {}))
        if mandatory and (not row.get("material_requirements", {}).get(mandatory)
                          or not quantities or any(v <= 0 for v in quantities.values())):
            return False
        field_info = fields.get(plot, {})
        if fields and (not field_info or row["task_type"] not in field_info.get("tasks", ())):
            return False
        if field_info.get("area") is not None and row["area"] > float(field_info["area"]) + 1e-7:
            return False
        prescribed = field_info.get("materials") or {}
        if mandatory and mandatory in prescribed and row["material_requirements"][mandatory] != prescribed[mandatory]:
            return False
        visit = (plot, tasks, team, start, end)
        if not math.isfinite(row["area"]) or row["area"] <= 0:
            return False
        if row["area"] > row["team_rates"][team[0]]["work_speed"] * duration + 1e-7:
            return False
        if (row["task_type"] not in tasks or len(set(tasks)) != len(tasks)
                or len(set(team)) != len(team) or not all(team)):
            return False
        planned_after = {(str(p), t) for p, t in row.get("machine_predecessors", [])}
        for mid in team:
            if mid in reserved:
                if not reserved[mid].intersection(planned_after):
                    return False
            elif mid in unavailable:
                return False
        if visit not in visits:
            for mid in team:
                if any(start < stop and begin < end for begin, stop in booked[mid]):
                    return False
                booked[mid].append((start, end))
                profile = profiles.get(mid)
                if machine_state.get("machine_status") is not None and profile is None:
                    return False
                profile = profile or {}
                live = feedback.get(str(profile.get("machine_id") or mid), feedback.get(mid, {}))
                for item in (profile, live):
                    status = item.get("status")
                    busy = mid in reserved and status in ("作业中", "移动中", "working", "moving")
                    if (item.get("error_report") or item.get("fault_info")
                            or not busy and status not in (None, "空闲", "idle", "available", "待命")):
                        return False
                expected_kind = kind if mid == team[0] else "运输车"
                for data in (profile, live):
                    reported = data.get("machine_type")
                    if reported and MACHINE_KINDS.get(reported, reported) != expected_kind:
                        return False
                reserve = max(row["team_reserve"][mid], float(profile.get("safe_oil_threshold") or 0))
                available = row["team_capacity"][mid]
                if not math.isfinite(reserve) or reserve < 0 or not math.isfinite(available):
                    return False
                reading = fuel_readings.get(mid, {}) if isinstance(fuel_readings, dict) else {}
                for level in (profile.get("oil_capacity"), profile.get("oil_left"), profile.get("fuel_level"),
                              live.get("fuel_level"), reading.get("fuel")):
                    if level is not None:
                        if not math.isfinite(float(level)):
                            return False
                        available = min(available, float(level) - reserve)
                rates = row["team_rates"][mid]
                leg = row["travel_hours"][mid]
                used = row["team_fuel"][mid]
                if (not math.isfinite(leg) or leg < 0 or rates["road_speed"] <= 0
                        or rates["work_speed"] <= 0 and mid == team[0]):
                    return False
                configured = configured_rates(profile)
                for field in ("work_fuel", "road_fuel", "work_speed", "road_speed"):
                    if not math.isfinite(rates[field]) or rates[field] < 0:
                        return False
                    if field in configured and not math.isclose(configured[field], rates[field], rel_tol=1e-6):
                        return False
                if not math.isclose(used, duration * rates["work_fuel"] + leg * rates["road_fuel"], abs_tol=1e-7):
                    return False
                fuel_used[mid] += used
                if not math.isfinite(available) or not 0 <= used <= fuel_used[mid] <= available:
                    return False
        visits.setdefault(visit, set()).add(row["task_type"])
        finish[key] = end
        for item, amount in quantities.items():
            if not math.isfinite(amount) or amount < 0 or budget.get(item, 0) < amount:
                return False
            budget[item] -= amount
    if any(set(v[1]) != covered for v, covered in visits.items()):
        return False
    for row in assignments:
        candidate = state.A.raw["candidates"][f"{row['plot_id']}:{row['task_type']}"]
        if (row["start_time"] < candidate.get("window_start", -math.inf)
                or row["completion_time"] > candidate.get("window_end", math.inf)):
            return False
        predecessors = list(row.get("predecessors", []))
        for ref, lag in candidate.get("predecessors", {}).items():
            origin, task = predecessor_key(row["plot_id"], ref)
            if not math.isfinite(lag) or lag < 0:
                return False
            if str(origin) == str(row["plot_id"]) and task in row["visit_tasks"] and lag == 0:
                continue
            if not any(str(p) == str(origin) and t == task and delay >= lag
                       for p, t, delay in predecessors):
                return False
        predecessors.extend((p, t, 0) for p, t in row.get("machine_predecessors", []))
        for plot, task, lag in predecessors:
            if not math.isfinite(lag) or lag < 0:
                return False
            key = f"{plot}:{task}"
            if key in finish and key in row.get("completed_predecessors", {}):
                return False
            end = finish.get(key, row.get("completed_predecessors", {}).get(key))
            if end is None:
                done = state.H.raw.get("completed_visits", {})
                end = next((r["completion_time"] for r in selected_and_fixed(state)
                            if r.get("task_id") in done and str(r["plot_id"]) == str(plot)
                            and r["task_type"] == task), None)
            if end is None or not math.isfinite(end) or row["start_time"] < end + lag:
                return False
    return True


def assess(state, *, full=False, when=None):
    """Compare complete input records, traverse their consumers and reuse other judgments."""
    when = when or timestamp(state.current_date or datetime.now(timezone.utc).isoformat())
    candidates = state.A.raw.get("candidates", {})
    previous = state.T
    edges, inputs, records = defaultdict(set), {}, {}

    def register(path, consumer):
        edges[path].add(consumer)
        if path in records:
            return
        record = record_at(state, path)
        records[path] = record
        value = record.to_dict() if isinstance(record, StateRecord) else record
        eligible = usable(record, when)
        if eligible and path == "K.query_sources":
            eligible = sources_available(record, when)
        inputs[path] = digest([value, eligible])
        for tag in input_paths(record):
            register(tag, path)

    inputs["epoch"] = digest(state.current_date)
    for key, candidate in candidates.items():
        val, adm, rea = ("val/" + key, "adm/" + key, "rea/" + key)
        admission_fields = {"entry", "operation_window", "completed_lags", "field_values", "plot_detection"}
        assignment_fields = {"predecessors", "window_start", "window_end", "due"}
        inputs["candidate/" + key] = digest({k: v for k, v in candidate.items()
                                            if k not in admission_fields | assignment_fields})
        inputs["conditions/" + key] = digest({k: candidate[k] for k in admission_fields if k in candidate})
        inputs["timing/" + key] = digest({k: candidate[k] for k in assignment_fields if k in candidate})
        edges["candidate/" + key].add(val)
        edges["conditions/" + key].add(adm)
        edges["timing/" + key].add("joint")
        edges["epoch"].add(adm)
        register("H.raw.completed_actions", adm)
        if candidate.get("completed_lags"):
            clock = "lag/" + key
            inputs[clock] = digest(completed_lags_met(state, candidate, when))
            edges[clock].add(adm)
        edges[val].add(adm)
        edges[adm].add("joint")
        edges["joint"].add(rea)
        for path in candidate.get("context_inputs", {}):
            register(path, val)
        if rules_valid(candidate.get("support")):
            for rule in candidate["support"]:
                register(rule["path"], val)
        if "plot_detection" in candidate:
            register("C.raw.plot_detections", adm)
        if "field_values" in candidate:
            register("L.environment_config", adm)
            register("C.fitted_harvest_data" if candidate.get("task_type") == "harvest"
                     else "C.fitted_spray_data", adm)
        for flag in (*ENTRY_FLAGS, "date_allowed", "environment_allowed"):
            register("A." + flag, adm)
        for rule in candidate["entry"] if rules_valid(candidate.get("entry")) else ():
            if rule["path"] not in RESOURCE_PATHS:
                register(rule["path"], adm)
    for path in (*RESOURCE_PATHS, "M.task_assignment", "M.raw.fixed_visits", "M.raw.horizon_fields",
                 "H.raw.completed_visits", "H.raw.visit_receipts"):
        register(path, "joint")

    changes = {k for k in inputs.keys() | previous.inputs.keys()
               if inputs.get(k) != previous.inputs.get(k)}
    queue = deque(changes)
    affected = set(changes)
    while queue:
        for dest in edges[queue.popleft()] - affected:
            affected.add(dest)
            queue.append(dest)
    all_checks = full or not previous.inputs or previous.judgments.keys() != candidates.keys()
    judgments, checked = {}, []
    for key, c in candidates.items():
        old = previous.judgments.get(key, {})
        judgment = judgments[key] = dict(old)
        complete = (c.get("dependencies_complete") is True and rules_valid(c.get("support"))
                    and rules_valid(c.get("entry")))
        force = all_checks or not complete or not {"val", "adm", "rea"}.issubset(old)
        if force or "val/" + key in affected:
            label = c.get("intent")
            context = c.get("context_inputs", {})
            if label != "cancel" and any(
                    not condition(state, {"path": path}, when) or digest(records[path].to_dict()) != signature
                    for path, signature in context.items()):
                label = "revise"
            if not isinstance(label, str) or label not in LABELS or (
                    label != "cancel" and (not rules_valid(c.get("support")) or
                    not set(c.get("required_support", ())).issubset(r["path"] for r in c["support"]) or
                    not all(condition(state, rule, when) for rule in c["support"]))):
                label = "revise"
            judgment["val"] = label
            checked.append("val/" + key)
        if force or "adm/" + key in affected:
            judgment["adm"] = admission(state, c, judgment["val"], when)
            checked.append("adm/" + key)
    if candidates and (all_checks or "joint" in affected or checked):
        try:
            rows = selected_and_fixed(state)
            done = state.H.raw.get("completed_visits", {})
            active = [row for row in rows if row.get("task_id") not in done]
            selection = state.M.task_assignment
            valid = (not active or (
                (not selection or not selection.value or condition(state, {"path": "M.task_assignment"}, when))
                and valid_joint_assignment(state, active, judgments, when)))
        except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
            valid = False
        keys = {f"{r['plot_id']}:{r['task_type']}" for r in active} if valid else set()
        for key in judgments:
            judgments[key]["rea"] = judgments[key]["adm"] and key in keys
            checked.append("rea/" + key)
    return TaskValidationState(judgments, inputs, checked)
