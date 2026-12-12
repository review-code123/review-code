"""Bind a terminal command to a selected visit in the latest persisted D-MADE state."""
from datetime import datetime, timedelta
from math import isfinite, isclose

from shared_state.executability import assess, selected_and_fixed, operation_day_allowed


def valid_route(command):
    """The terminal follows a sequence of WGS84 longitude/latitude pairs."""
    def valid_point(point):
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            return False
        x, y = point
        return (type(x) in (float, int) and type(y) in (float, int)
                and -180 <= x <= 180 and -90 <= y <= 90 and (x != 0 or y != 0))
    target = command.get("plot_position_gps")
    path = command.get("path_points_gps")
    return (isinstance(target, dict) and valid_point([target.get("lon"), target.get("lat")])
            and isinstance(path, list) and len(path) >= 2 and all(valid_point(p) for p in path)
            and any(p != path[0] for p in path[1:]))


def matches_terminal(row, machine_id, fuel, profile):
    """Check the newly read terminal profile against the rates used by ALNS."""
    from scheduling.resource_constraints import configured_rates, MACHINE_KINDS
    mid = str(machine_id)
    rates = row["team_rates"][mid]
    reserve = row["team_reserve"][mid]
    if profile is not None:
        expected = row["machine_type"] if mid == str(row["machine_id"]) else "运输车"
        kind = profile.get("machine_type")
        if not kind or MACHINE_KINDS.get(kind, kind) != expected:
            return False
        if any(not isclose(value, rates[key], rel_tol=1e-6) for key, value in configured_rates(profile).items()):
            return False
        if profile.get("safe_oil_threshold") is not None:
            threshold = float(profile["safe_oil_threshold"])
            if not isfinite(threshold) or threshold < 0:
                return False
            reserve = max(reserve, threshold)
        if profile.get("oil_capacity") is not None:
            capacity = float(profile["oil_capacity"])
            if not isfinite(capacity) or capacity <= 0 or fuel is None or fuel > capacity:
                return False
    return fuel is None or isfinite(fuel) and fuel >= row["team_fuel"][mid] + reserve


def command_status(state, machine_id, command, *, release=False, now=None, terminal_fuel=None, profile=None):
    try:
        return _command_status(state, machine_id, command, release, now, terminal_fuel, profile)
    except (TypeError, ValueError, OverflowError, IndexError, KeyError, AttributeError):
        return "stale"


def _command_status(state, machine_id, command, release, now, terminal_fuel, profile):
    if state is None or state.state_id != command.get("shared_state_id"):
        return "stale"
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()
    judgments = assess(state, when=now, full=release).judgments
    rows = selected_and_fixed(state)
    task_id, plot = command.get("task_id"), str(command.get("plot_id"))
    row = next((r for r in rows if r.get("task_id") == task_id and str(r["plot_id"]) == plot), None)
    if not row or not task_id:
        return "stale"
    requested = command.get("task_type")
    requested = [requested] if isinstance(requested, str) else requested
    if (not requested or not row.get("visit_tasks") or row["task_type"] != row["visit_tasks"][0]
            or len(requested) != len(row["visit_tasks"]) or set(requested) != set(row["visit_tasks"])
            or str(machine_id) not in (str(row["machine_id"]), *map(str, row.get("support_machine_ids", [])))):
        return "stale"
    if not all(judgments.get(f"{plot}:{task}", {}).get("rea") for task in requested):
        return "stale"
    completed = state.H.raw.get("completed_visits", {})
    received = state.H.raw.get("visit_receipts", {}).get(task_id, {}).get("received", ())
    if task_id in completed or str(machine_id) in received:
        return "stale"
    feedback = state.M.machine_feedback.value if state.M.machine_feedback else {}
    terminal = feedback.get(str(machine_id), {})
    if (terminal.get("current_task_id") == task_id or terminal.get("task_id") == task_id
            or terminal.get("error_report") or terminal.get("fault_info")
            or terminal.get("status") in ("故障", "离线", "暂停", "低油量", "加油中")):
        return "stale"
    if release:
        # Never authorize an earlier day's snapshot with a new wall clock.
        if row.get("release_at", 0) > now.timestamp():
            return "wait"
        if row.get("expires_at") is not None and now.timestamp() > row["expires_at"]:
            return "stale"
        predecessors = list(row.get("predecessors", ()))
        predecessors.extend((p, t, 0) for p, t in row.get("machine_predecessors", ()))
        for p, task, lag in predecessors:
            if not isfinite(lag) or lag < 0:
                return "stale"
            key = f"{p}:{task}"
            if key in row.get("completed_predecessors", {}):
                actual = state.H.raw.get("completed_actions", {}).get(f"{state.current_date}|{key}")
                if actual is None and lag > 0:
                    return "wait"
                if actual is not None and (not isfinite(actual) or now.timestamp() < actual + 3600 * lag):
                    return "wait"
                continue
            pred = next((r for r in rows if str(r["plot_id"]) == str(p) and r["task_type"] == task), None)
            stamp = completed.get(pred["task_id"]) if pred else None
            if stamp is None or not isfinite(stamp) or now.timestamp() < stamp + 3600 * lag:
                return "wait"
        day = now.date()
        if day.isoformat() != state.current_date:
            return "stale"
        for task in requested:
            candidate = state.A.raw["candidates"].get(f"{plot}:{task}", {})
            if not operation_day_allowed(candidate, day):
                return "stale"
            window = candidate.get("operation_window")
            if window and "end" in window:
                remaining = (row["finish_at"] - row["release_at"])
                if not operation_day_allowed(candidate, (now + timedelta(seconds=remaining)).date()):
                    return "stale"
        if row.get("route_known") is not True or not valid_route(command):
            return "stale"
        if not matches_terminal(row, machine_id, terminal_fuel, profile):
            return "stale"
        area = command.get("plot_area")
        if type(area) not in (int, float) or not isfinite(area) or area <= 0:
            return "stale"
        field = state.M.raw.get("horizon_fields", {}).get(plot, {})
        if not isclose(area, float(field.get("area", row["area"])), rel_tol=1e-5, abs_tol=1e-5):
            return "stale"
    return "ready"


def current_command_status(machine_id, command, *, release=False, terminal_fuel=None, profile=None):
    from shared_state.persistence import SharedStatePersistence
    state_id = command.get("shared_state_id")
    if not state_id:
        return "stale"
    try:
        store = SharedStatePersistence()
        latest = store.load_latest_snapshot(state_id)
        verdict = command_status(latest, machine_id, command, release=release,
                                 terminal_fuel=terminal_fuel, profile=profile)
        if release and verdict == "ready":
            current = store.load_latest_snapshot(state_id)
            if current is None:
                return "stale"
            if current.version != latest.version:
                return "wait"
            if current.to_dict() != latest.to_dict():
                return "stale"
        return verdict
    except (OSError, TypeError, ValueError, KeyError):
        return "stale"
