from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Set, Tuple

_logger = logging.getLogger("scheduling.resource_constraints")
if not _logger.handlers:
    _logger.addHandler(logging.NullHandler())

_AVAILABLE_STATUSES = ("空闲", "idle", "available", "待命")


def _unwrap(record: Any) -> Any:
    if record is None:
        return None
    try:
        if isinstance(record, dict) and "value" in record:
            return record.get("value")
        return record
    except Exception:
        return None


def _as_float(value: Any) -> Optional[float]:
    try:
        if isinstance(value, bool):
            return None
        return float(value)
    except Exception:
        return None


def _entry_identifiers(entry: Any) -> Set[str]:
    ids: Set[str] = set()
    try:
        if isinstance(entry, dict):
            for key in ("name1", "name", "machine_id", "ID", "id", "machine_name"):
                val = entry.get(key)
                if val is not None and str(val).strip():
                    ids.add(str(val).strip())
        else:
            for attr in ("name1", "ID", "machine_id"):
                if hasattr(entry, attr):
                    val = getattr(entry, attr)
                    if val is not None and str(val).strip():
                        ids.add(str(val).strip())
    except Exception:
        return ids
    return ids


def _iter_machine_entries(machine_status_value: Any) -> List[Any]:
    entries: List[Any] = []
    try:
        if machine_status_value is None:
            return entries
        if isinstance(machine_status_value, list):
            candidates = machine_status_value
        elif isinstance(machine_status_value, dict):
            candidates = []
            for v in machine_status_value.values():
                if isinstance(v, list):
                    candidates.extend(v)
                else:
                    candidates.append(v)
        else:
            return entries
        for c in candidates:
            if c is not None:
                entries.append(c)
    except Exception:
        return entries
    return entries


def _entry_is_unavailable(entry: Any) -> bool:
    try:
        if not isinstance(entry, dict):
            status = getattr(entry, "status", None)
            oil = getattr(entry, "oil_left", None)
            fault = getattr(entry, "error_report", None) or getattr(entry, "fault_info", None)
        else:
            status = entry.get("status")
            oil = entry.get("oil_left")
            if oil is None:
                oil = entry.get("fuel_level")
            if oil is None:
                oil = entry.get("oil_level")
            fault = entry.get("error_report") or entry.get("fault_info")

        if fault:
            return True
        if status is not None and str(status) not in _AVAILABLE_STATUSES:
            return True
        oil_f = _as_float(oil)
        reserve = (entry.get("safe_oil_threshold") if isinstance(entry, dict)
                   else getattr(entry, "safe_oil_threshold", None))
        if oil_f is not None and oil_f <= (_as_float(reserve) or 0):
            return True
        return False
    except Exception:
        return False


def build_identifier_alias_groups(machine_state: Any) -> Dict[str, Set[str]]:
    groups: Dict[str, Set[str]] = {}

    def _link(ids: Set[str]) -> None:
        if not ids:
            return
        merged: Set[str] = set(ids)
        for _id in ids:
            if _id in groups:
                merged |= groups[_id]
        for _id in merged:
            groups[_id] = merged

    try:
        if not isinstance(machine_state, dict) or not machine_state:
            return groups
        for field in ("machine_status", "machine_objects"):
            value = _unwrap(machine_state.get(field))
            for entry in _iter_machine_entries(value):
                _link(_entry_identifiers(entry))
        fb_value = _unwrap(machine_state.get("machine_feedback"))
        if isinstance(fb_value, dict):
            for fb_key, fb_rec in fb_value.items():
                ids: Set[str] = set()
                if fb_key is not None and str(fb_key).strip():
                    ids.add(str(fb_key).strip())
                ids |= _entry_identifiers(fb_rec)
                _link(ids)
    except Exception:
        return groups
    return groups


def collect_unavailable_machines(machine_state: Any) -> Set[str]:
    unavailable: Set[str] = set()
    try:
        if not isinstance(machine_state, dict) or not machine_state:
            return unavailable
        for field in ("machine_status", "machine_objects", "machine_feedback"):
            raw = machine_state.get(field)
            value = _unwrap(raw)
            for entry in _iter_machine_entries(value):
                if _entry_is_unavailable(entry):
                    unavailable |= _entry_identifiers(entry)
        if unavailable:
            alias_groups = build_identifier_alias_groups(machine_state)
            if alias_groups:
                expanded: Set[str] = set(unavailable)
                for _id in list(unavailable):
                    expanded |= alias_groups.get(_id, set())
                unavailable = expanded
    except Exception:
        return unavailable
    return unavailable


def collect_depleted_materials(material_state: Any) -> Set[str]:
    depleted: Set[str] = set()
    try:
        if not isinstance(material_state, dict) or not material_state:
            return depleted
        inventory = _unwrap(material_state.get("warehouse_inventory"))
        if not isinstance(inventory, dict):
            return depleted
        for group in ("fertilizers", "pesticides"):
            group_val = inventory.get(group)
            if isinstance(group_val, dict):
                for name, qty in group_val.items():
                    q = _as_float(qty)
                    if q is not None and q <= 0:
                        depleted.add(str(name))
        seeds = _as_float(inventory.get("seeds"))
        if seeds is not None and seeds <= 0:
            depleted.add("seeds")
    except Exception:
        return depleted
    return depleted


def filter_machine_pools(machines_dict: Dict[str, Any],
                         unavailable_ids: Set[str],
                         prune_total: bool = False) -> Dict[str, Any]:
    if not unavailable_ids or not isinstance(machines_dict, dict):
        return machines_dict
    try:
        for key, pool in list(machines_dict.items()):
            if not isinstance(pool, tuple) or len(pool) < 2:
                continue
            machines = pool[0]
            available = pool[1]
            rest = pool[2:]
            if not isinstance(available, list):
                continue
            filtered = [
                m for m in available
                if not (_entry_identifiers(m) & unavailable_ids)
            ]
            filtered_total = machines
            if prune_total and isinstance(machines, list):
                filtered_total = [
                    m for m in machines
                    if not (_entry_identifiers(m) & unavailable_ids)
                ]
            total_changed = (
                isinstance(filtered_total, list)
                and len(filtered_total) != len(machines)
            )
            if len(filtered) == len(available) and not total_changed:
                continue
            new_rest = list(rest)
            if new_rest and isinstance(new_rest[0], int):
                new_rest[0] = len(filtered)
            machines_dict[key] = (filtered_total, filtered, *new_rest)
    except Exception:
        return machines_dict
    return machines_dict


def apply_material_constraints(warehouse: Any, depleted: Set[str]) -> None:
    if not depleted or warehouse is None:
        return
    try:
        for name in depleted:
            if name == "seeds":
                try:
                    stock = warehouse.get_seed_stock() if hasattr(warehouse, "get_seed_stock") else None
                    if stock and hasattr(warehouse, "consume_seeds"):
                        warehouse.consume_seeds(stock)
                except Exception:
                    continue
                continue
            try:
                if hasattr(warehouse, "get_fertilizer_stock"):
                    stock = warehouse.get_fertilizer_stock(name)
                    if stock and stock > 0 and hasattr(warehouse, "consume_fertilizer"):
                        warehouse.consume_fertilizer(name, stock)
                        continue
            except Exception:
                pass
            try:
                if hasattr(warehouse, "get_pesticide_stock"):
                    stock = warehouse.get_pesticide_stock(name)
                    if stock and stock > 0 and hasattr(warehouse, "consume_pesticide"):
                        warehouse.consume_pesticide(name, stock)
            except Exception:
                continue
    except Exception:
        return


def extract_mr_constraints(alns_constraints: Any) -> Tuple[Set[str], Set[str]]:
    try:
        if not isinstance(alns_constraints, dict):
            return set(), set()
        unavailable = collect_unavailable_machines(alns_constraints.get("machine_state"))
        depleted = collect_depleted_materials(alns_constraints.get("material_state"))
        return unavailable, depleted
    except Exception:
        return set(), set()


def parse_action_set(alns_constraints: Any) -> Optional[List[Dict[str, Any]]]:
    try:
        if not isinstance(alns_constraints, dict):
            return None
        raw = alns_constraints.get("action_set")
        if not isinstance(raw, (list, tuple)) or not raw:
            return None
        parsed: List[Dict[str, Any]] = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            _tt = entry.get("task_type")
            if _tt is None or not str(_tt).strip():
                continue
            _pid = entry.get("plot_id")
            parsed.append({
                "plot_id": str(_pid) if _pid is not None else None,
                "task_type": str(_tt).strip(),
            })
        return parsed or None
    except Exception:
        return None


def action_set_allows(
    action_set: Optional[List[Dict[str, Any]]],
    plot_id: Any,
    task_type: Any,
    strict: bool = False,
) -> bool:
    try:
        if action_set is None:
            return True
        _tt = str(task_type).strip() if task_type is not None else ""
        if not _tt:
            return False
        _pid = str(plot_id) if plot_id is not None else None
        _task_level_ok = False
        _matched_task = False
        for entry in action_set:
            if not isinstance(entry, dict):
                continue
            if str(entry.get("task_type", "")).strip() != _tt:
                continue
            _matched_task = True
            _entry_pid = entry.get("plot_id")
            if _entry_pid is None:
                _task_level_ok = True
            elif _pid is not None and str(_entry_pid) == _pid:
                return True
        if not _matched_task:
            return False
        if _task_level_ok:
            return True
        return _pid is None
    except Exception:
        return not strict


MACHINE_KINDS = {
    "cfs_machine": "旋耕起垄施肥播种一体机", "cf_machine": "旋耕起垄施肥一体机",
    "fs_machine": "施肥播种一体机", "cultivator_machine": "旋耕起垄机",
    "fertilizer_machine": "施肥机", "seeder_machine": "播种机",
    "harvester_machine": "带存储装置收获机", "harvester_n_machine": "收获机",
    "zb_machine": "植保机", "wrj_machine": "无人机", "yun_machine": "运输车",
}


def configured_rates(profile):
    rates = {k: float(profile[k]) for k in ("work_speed", "work_fuel", "road_speed", "road_fuel")
             if profile.get(k) is not None}
    speeds = [float(x) for x in profile.get("work_speed_range") or [] if x is not None]
    if speeds:
        rates["work_speed"] = min(speeds)
    return rates


def operating_rates(machine, config):
    """Prefer measured machine parameters. A zero consumption rate is meaningful."""
    rates = configured_rates(config)
    for key in ("work_speed", "work_fuel", "road_speed", "road_fuel"):
        attr = "work_Fuel" if key == "work_fuel" else key
        value = getattr(machine, attr, None)
        if value is not None:
            rates[key] = float(value)
        elif key not in rates:
            rates[key] = float("nan")
    return rates


def machine_profiles(raw):
    """Expand capacity rows or a per-machine status snapshot into an ID index."""
    value = _unwrap(raw)
    profiles = {}
    if isinstance(value, dict):
        for kind, row in value.items():
            if not isinstance(row, dict):
                continue
            if kind in MACHINE_KINDS and "capacity" in row:
                for index in range(1, int(row["capacity"]) + 1):
                    profile = dict(row, machine_type=kind, machine_id=f"{kind}{index}")
                    profiles[profile["machine_id"]] = profile
                    profiles[f"{row.get('name') or MACHINE_KINDS[kind]}{index}"] = profile
            elif "machine_id" not in row:
                profiles[str(kind)] = row
    for row in _iter_machine_entries(value):
        if isinstance(row, dict) and row.get("machine_id"):
            profiles[str(row["machine_id"])] = row
            for alias in ("name1", "machine_name"):
                if row.get(alias):
                    profiles[str(row[alias])] = row
    return profiles


def fleet_for_horizon(available, machine_state, material_state):
    """Use the same device readings for the initial horizon and replanning."""
    from copy import copy
    from scheduling.horizon import machine_id
    from scheduling.route_distance import configured_origin
    profiles = machine_profiles(machine_state.get("machine_status"))
    feedback = _unwrap(machine_state.get("machine_feedback")) or {}
    fuel = _unwrap(material_state.get("fuel_status")) or {}
    blocked = collect_unavailable_machines(machine_state)
    pools = {}
    for kind, machines in available.items():
        kind = MACHINE_KINDS.get(kind, kind)
        pool = pools.setdefault(kind, [])
        for original in machines:
            machine = copy(original)
            mid = machine_id(machine)
            profile = profiles.get(mid, {})
            canonical = str(profile.get("machine_id") or mid)
            if ((machine_state.get("machine_status") is not None and mid not in profiles)
                    or mid in blocked or canonical in blocked):
                continue
            info = feedback.get(canonical, feedback.get(mid, {}))
            if info and _entry_is_unavailable(info):
                continue
            observed = info.get("machine_type") or profile.get("machine_type")
            if observed and MACHINE_KINDS.get(observed, observed) != kind:
                continue
            if canonical != mid and (canonical in feedback or mid not in feedback):
                machine.machine_id = canonical
                mid = canonical
            for key, value in configured_rates(profile).items():
                setattr(machine, "work_Fuel" if key == "work_fuel" else key, value)
            for key in ("oil_capacity", "safe_oil_threshold"):
                if profile.get(key) is not None:
                    setattr(machine, key, float(profile[key]))
            reading = fuel.get(mid, {}).get("fuel")
            if reading is None:
                reading = info.get("fuel_level", profile.get("oil_left", profile.get("fuel_level")))
            if reading is not None:
                machine.oil_left = float(reading)
            if getattr(machine, "oil_capacity", None) is not None and getattr(machine, "oil_left", None) is not None:
                machine.oil_left = min(machine.oil_left, machine.oil_capacity)
            if info.get("position"):
                machine.current_position = configured_origin(info["position"])
                machine.unmapped_fix = machine.current_position is None
            pool.append(machine)
    return pools
