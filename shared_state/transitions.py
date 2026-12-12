from __future__ import annotations

import copy
import logging
import traceback
from datetime import datetime
from typing import Any, Dict, List, Optional

from shared_state.models import (
    MISSING,
    SharedDecisionState,
    StatePatch,
    StatePatchItem,
    TransitionEvent,
    StateRecord,
    safe_json_value,
)

_logger = logging.getLogger("shared_state.transitions")
if not _logger.handlers:
    _logger.addHandler(logging.NullHandler())


def _now_iso() -> str:
    return datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_provided(value: Any) -> bool:
    return value is not None and value is not MISSING


def _apply_patch_from_state_patch(state: SharedDecisionState,
                                   state_patch: StatePatch,
                                   ts: str) -> List[str]:
    changed: List[str] = []
    seen_paths: set = set()

    for item in state_patch.items:
        if not isinstance(item, StatePatchItem):
            continue
        if not item.is_provided():
            continue
        path = item.path
        if not path or path in seen_paths:
            continue
        seen_paths.add(path)

        parts = path.split(".", 2)
        symbol = parts[0].upper() if parts else ""
        field_name = parts[1] if len(parts) > 1 else None
        raw_key = parts[2] if len(parts) > 2 else None

        sub = getattr(state, symbol, None)
        if sub is None or field_name is None:
            continue

        value = item.value
        if field_name == "raw" and raw_key:
            sub.raw[raw_key] = safe_json_value(value)
            if symbol not in changed:
                changed.append(symbol)
        else:
            if not hasattr(sub, field_name):
                _logger.debug(
                    "apply_transition: skipping unknown path %s (no field %s on %s)",
                    path, field_name, symbol,
                )
                continue
            if isinstance(value, StateRecord):
                record = copy.copy(value)
            else:
                record = StateRecord(
                    value=value,
                    source=item.source or "transition",
                    timestamp=item.timestamp or ts,
                    reliability_flag=item.reliability_flag or "unknown",
                    dependency_tags=item.dependency_tags or [],
                    update_trigger=item.update_trigger or "mirror",
                )
            if record.available_from is None and (not isinstance(value, StateRecord)
                    or (item.timestamp == record.timestamp and item.source == record.source)):
                record.available_from = state.current_date
            setattr(sub, field_name, record)
            if symbol not in changed:
                changed.append(symbol)

    return changed


def _apply_patch(state: SharedDecisionState,
                 patch: Any,
                 ts: str) -> List[str]:
    if isinstance(patch, StatePatch):
        return _apply_patch_from_state_patch(state, patch, ts)

    if not isinstance(patch, dict):
        return []

    changed: List[str] = []
    for key, value in patch.items():
        if not isinstance(key, str) or "." not in key:
            continue
        if (
            key.startswith("_source_")
            or key.startswith("_flag_")
            or key.startswith("_tags_")
            or key.startswith("_trigger_")
        ):
            continue
        parts = key.split(".", 2)
        symbol = parts[0].upper()
        field_name = parts[1] if len(parts) > 1 else None
        raw_key = parts[2] if len(parts) > 2 else None

        sub = getattr(state, symbol, None)
        if sub is None or field_name is None:
            continue

        if field_name == "raw" and raw_key:
            if _is_provided(value):
                sub.raw[raw_key] = safe_json_value(value)
                if symbol not in changed:
                    changed.append(symbol)
        else:
            if _is_provided(value):
                if not hasattr(sub, field_name):
                    _logger.debug(
                        "apply_transition(legacy): skipping unknown key %s", key,
                    )
                    continue
                if isinstance(value, StateRecord):
                    record = copy.copy(value)
                else:
                    record = StateRecord(
                        value=value,
                        source=patch.get(f"_source_{key}", "transition"),
                        timestamp=ts,
                        reliability_flag=patch.get(f"_flag_{key}", "unknown"),
                        dependency_tags=patch.get(f"_tags_{key}") or [],
                        update_trigger=patch.get(f"_trigger_{key}", "mirror"),
                    )
                if record.available_from is None and not isinstance(value, StateRecord):
                    record.available_from = state.current_date
                setattr(sub, field_name, record)
                if symbol not in changed:
                    changed.append(symbol)

    return changed


def _apply_metadata_changes(state: SharedDecisionState,
                            metadata_changes: Optional[Dict[str, Any]]) -> List[str]:
    if not isinstance(metadata_changes, dict):
        return []
    changed = False

    cd = metadata_changes.get("current_date")
    if isinstance(cd, dict) and "new" in cd:
        new_val = cd.get("new")
        if new_val is not None and new_val != state.current_date:
            state.current_date = new_val
            changed = True

    st = metadata_changes.get("operation_stage")
    if isinstance(st, dict) and "new" in st:
        new_val = st.get("new")
        if new_val is not None and new_val != state.operation_stage:
            state.operation_stage = new_val
            changed = True

    ss = metadata_changes.get("source_session_id")
    if isinstance(ss, dict) and "new" in ss:
        new_val = ss.get("new")
        if new_val is not None and new_val != state.source_session_id:
            state.source_session_id = new_val
            changed = True

    return ["A"] if changed else []


def _event_has_payload(transition_event: TransitionEvent) -> bool:
    if transition_event is None:
        return False
    if _goal_is_structured_payload(transition_event.goal):
        return True
    if transition_event.external_input is not None:
        return True
    if transition_event.execution_feedback is not None:
        return True
    if transition_event.metadata_changes:
        return True
    if transition_event.changed_fields:
        return True
    return False


def _goal_is_structured_payload(goal: Any) -> bool:
    return isinstance(goal, dict) and bool(goal)


WRITE_DOMAINS = {"evidence": {"W", "L", "C", "K"}, "action": {"A"}, "execution": {"M", "R", "H"}}


def _apply_bounded(state, patch, event, ts):
    """A compound agent reply can contain inputs for several bounded operators."""
    if not isinstance(patch, StatePatch):
        paths = [k for k in patch if "." in k and not k.startswith("_")]
        if any(p.split(".")[0] not in WRITE_DOMAINS.get(event.operator_type, set()) for p in paths):
            raise ValueError("patch outside operator write domain")
        event.operator_writes = {event.operator_type: paths}
        return _apply_patch(state, patch, ts)
    remaining = [item for item in patch.items if item.is_provided()]
    groups = {}
    for operator, domains in WRITE_DOMAINS.items():
        group = [item for item in remaining if item.path.split(".")[0] in domains]
        if group:
            if operator != event.operator_type and not (
                event.operator_type == "composite" and event.transition_role == "canonical"
            ):
                raise ValueError("patch outside operator write domain")
            groups[operator] = group
    if sum(map(len, groups.values())) != len(remaining):
        raise ValueError("unregistered state domain")
    event.operator_writes = {op: [item.path for item in group] for op, group in groups.items()}
    changed = []
    for group in groups.values():
        changed.extend(_apply_patch_from_state_patch(state, StatePatch(items=group), ts))
    return changed


def apply_transition(
    current_state: SharedDecisionState,
    transition_event: TransitionEvent,
    patch: Optional[Any] = None,
) -> SharedDecisionState:
    try:
        next_state = copy.deepcopy(current_state)
        ts = _now_iso()

        if transition_event.operator_type not in WRITE_DOMAINS and not (
            transition_event.operator_type == "composite" and transition_event.transition_role == "canonical"
        ):
            raise ValueError("Only registered state operators can publish transitions")
        transition_event.operator_writes = {}
        meta_changed = _apply_metadata_changes(next_state, transition_event.metadata_changes)
        changed: List[str] = []
        if patch:
            changed = _apply_bounded(next_state, patch, transition_event, ts)

        for sym in meta_changed:
            if sym not in changed:
                changed.append(sym)

        real_data_change = bool(changed)
        has_payload = _event_has_payload(transition_event)

        if not real_data_change and not has_payload:
            return next_state

        existing_events: List[Dict] = []
        if next_state.H.transition_events and next_state.H.transition_events.value:
            ev_val = next_state.H.transition_events.value
            if isinstance(ev_val, list):
                existing_events = list(ev_val)

        # Only execution maintenance can publish derived judgments and history.
        execution = transition_event.operator_writes.setdefault("execution", [])
        if "candidates" in next_state.A.raw:
            from shared_state.executability import assess
            next_state.T = assess(next_state)
            # Candidate intent is the original proposal. Publish the effective labels
            # through the action operator without mutating the read-only guard.
            labels = {key: j["val"] for key, j in next_state.T.judgments.items()}
            old_labels = {key: j.get("val") for key, j in current_state.T.judgments.items()}
            if old_labels != labels or "A.raw.candidates" in transition_event.operator_writes.get("action", []):
                next_state.A.raw["decision_labels"] = labels
                transition_event.operator_writes.setdefault("action", []).append("A.raw.decision_labels")
                if "A" not in changed:
                    changed.append("A")
            if next_state.T.to_dict() != current_state.T.to_dict():
                changed.append("T")
                execution.append("T.judgments")
        execution.append("H.transition_events")
        if "H" not in changed:
            changed.append("H")
        transition_event.changed_fields = list(changed)
        existing_events.append(transition_event.to_dict())
        next_state.H.transition_events = StateRecord(
            value=existing_events,
            source=f"transitions.apply_transition/{transition_event.source_agent}",
            timestamp=ts,
            reliability_flag="unknown",
            dependency_tags=[],
        )

        next_state.parent_version = current_state.version
        next_state.version = current_state.version + 1
        next_state.last_operator = transition_event.operator_type
        next_state.changed_fields = changed
        next_state.created_at = ts

        return next_state

    except Exception:
        _logger.error(
            "apply_transition failed: %s",
            traceback.format_exc(),
        )
        return copy.deepcopy(current_state)


def build_transition_event(
    operator_type: str,
    source_agent: str,
    changed_fields: Optional[List[str]] = None,
    goal: Optional[str] = None,
    external_input: Optional[Any] = None,
    execution_feedback: Optional[Any] = None,
    source_session_id: Optional[str] = None,
    metadata_changes: Optional[Dict[str, Any]] = None,
    execution_path: str = "full",
    degradation: Optional[Dict[str, Any]] = None,
    logical_step_id: Optional[str] = None,
    transition_role: Optional[str] = None,
) -> TransitionEvent:
    _path = execution_path if execution_path in ("full", "degraded") else "full"
    if degradation:
        _path = "degraded"
    return TransitionEvent(
        goal=goal,
        external_input=external_input,
        execution_feedback=execution_feedback,
        operator_type=operator_type,
        source_agent=source_agent,
        source_session_id=source_session_id,
        event_time=_now_iso(),
        changed_fields=changed_fields or [],
        metadata_changes=metadata_changes,
        execution_path=_path,
        degradation=degradation or None,
        logical_step_id=logical_step_id,
        transition_role=transition_role,
    )
