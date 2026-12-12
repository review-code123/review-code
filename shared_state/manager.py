from __future__ import annotations

import logging
import traceback
from datetime import datetime
from typing import Any, Dict, List, Optional

from shared_state.models import (
    SharedDecisionState,
    StatePatch,
    StatePatchItem,
    safe_json_value,
    summarize_existing_value,
)
from shared_state.adapters import (
    apply_decision_result,
    apply_environment_result,
    apply_farm_result,
    apply_machine_feedback,
    apply_alns_result,
    apply_prompt_generation_result,
    apply_query_result,
    derive_operation_stage,
    from_master_state,
    _iter_alns_assignments,
)
from shared_state.operators import (
    update_action_state,
    update_evidence_state,
    update_execution_state,
)
from shared_state.transitions import apply_transition, build_transition_event

_logger = logging.getLogger("shared_state.manager")
if not _logger.handlers:
    _logger.addHandler(logging.NullHandler())


def _merge_patches(*patches: StatePatch) -> StatePatch:
    merged = StatePatch(update_type="evidence_update", source_agent="manager.merge")
    for p in patches:
        if p and p.items:
            merged.items.extend(p.items)
            if p.update_type and p.update_type != "evidence_update":
                merged.update_type = p.update_type
    return merged


def _now_iso() -> str:
    return datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


class SharedStateManager:
    def __init__(
        self,
        initial_master_state: Dict[str, Any],
        state_id: str = "",
        persistence: Optional[Any] = None,
        _restored_state: Optional[SharedDecisionState] = None,
        owns_state: bool = True,
    ):
        if _restored_state is not None:
            self._state = _restored_state
        else:
            self._state = from_master_state(initial_master_state, state_id=state_id)
        self._persistence = persistence
        self.owns_state: bool = bool(owns_state)
        try:
            _sid = str(self._state.state_id or "")
            if not state_id or _sid in ("", "session_init"):
                self.owns_state = False
        except Exception:
            _logger.debug(
                "SharedStateManager.__init__ owns_state coercion failed: %s",
                traceback.format_exc(),
            )
        self._last_saved_version: int = -1

        self.runtime_session_id: Optional[str] = None
        self.runtime_shared_state_id: str = self._state.state_id
        self.runtime_goal: Optional[str] = None
        self.last_alns_state_version: Optional[int] = None
        self._consumed_replan_keys: set = set()
        try:
            if self._state.H is not None and isinstance(self._state.H.raw, dict):
                _persisted_keys = self._state.H.raw.get("consumed_replan_keys")
                if isinstance(_persisted_keys, (list, tuple, set)):
                    for _k in _persisted_keys:
                        if _k is not None:
                            if isinstance(_k, dict) and "key" in _k:
                                self._consumed_replan_keys.add(str(_k["key"]))
                            else:
                                self._consumed_replan_keys.add(str(_k))
        except Exception:
            _logger.debug(
                "SharedStateManager.__init__ consumed_replan_keys seed failed: %s",
                traceback.format_exc(),
            )
        try:
            _persisted_ref = None
            if self._state.M is not None and isinstance(self._state.M.raw, dict):
                _persisted_ref = self._state.M.raw.get("alns_state_version_ref")
            if _persisted_ref is not None:
                self.last_alns_state_version = int(_persisted_ref)
        except Exception:
            _logger.debug(
                "SharedStateManager.__init__ last_alns_state_version seed "
                "failed: %s",
                traceback.format_exc(),
            )
        self.pending_gamma: Optional[int] = None
        self.pending_gamma_action_id: Optional[str] = None
        self._session_aliases: set = set()
        self._pending_replay_event: Optional[Any] = None
        self._pending_replay_patch: Optional[Any] = None
        self._pending_replay_parent: Optional[int] = None
        self._persist_failed: bool = False
        self._persist_failed_version: int = -1


    @classmethod
    def restore_or_create(
        cls,
        state_id: str,
        initial_master_state: Dict[str, Any],
        persistence: Optional[Any] = None,
        is_continuation: bool = False,
        new_date: Optional[str] = None,
    ) -> "SharedStateManager":
        restored: Optional[SharedDecisionState] = None

        if is_continuation and persistence is not None and state_id:
            try:
                restored = persistence.load_latest_snapshot(state_id)
            except Exception:
                _logger.error(
                    "restore_or_create: failed to load snapshot for state_id=%s: %s",
                    state_id,
                    traceback.format_exc(),
                )

        if restored is not None:
            _logger.debug(
                "restore_or_create: restored state_id=%s version=%d",
                state_id, restored.version,
            )
            mgr = cls(
                initial_master_state={},
                state_id=state_id,
                persistence=persistence,
                _restored_state=restored,
            )
            op_type = initial_master_state.get("operation_type", "")
            derived_stage = derive_operation_stage(op_type, restored.operation_stage)
            new_stage = derived_stage if derived_stage != restored.operation_stage else None

            session_id = initial_master_state.get("current_session_id")
            source_session_id = str(session_id) if session_id is not None else None

            if new_date or new_stage or (source_session_id and source_session_id != restored.source_session_id):
                mgr.update_date_and_stage(
                    new_date=new_date if new_date and new_date != restored.current_date else None,
                    new_stage=new_stage if new_stage and new_stage != restored.operation_stage else None,
                    session_id=source_session_id,
                )
            return mgr

        return cls(
            initial_master_state=initial_master_state,
            state_id=state_id,
            persistence=persistence,
        )


    @property
    def shared_state(self) -> SharedDecisionState:
        return self._state

    @property
    def version(self) -> int:
        return self._state.version

    def reload_latest_snapshot(self) -> bool:
        try:
            _sid = getattr(self._state, "state_id", None) or getattr(
                self, "runtime_shared_state_id", None
            )
            if self._persistence is None or not _sid:
                return False
            latest = self._persistence.load_latest_snapshot(str(_sid))
            if latest is None:
                return False
            if getattr(latest, "version", -1) <= getattr(self._state, "version", -1):
                return False
            self._state = latest
            try:
                if self._state.H is not None and isinstance(self._state.H.raw, dict):
                    _pk = self._state.H.raw.get("consumed_replan_keys")
                    if isinstance(_pk, (list, tuple, set)):
                        for _k in _pk:
                            if _k is not None:
                                if isinstance(_k, dict) and "key" in _k:
                                    self._consumed_replan_keys.add(str(_k["key"]))
                                else:
                                    self._consumed_replan_keys.add(str(_k))
            except Exception:
                pass
            return True
        except Exception:
            _logger.debug(
                "reload_latest_snapshot failed: %s", traceback.format_exc()
            )
            return False

    def read_pending_feedback_triggers(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "trigger": None,
            "replan": False,
            "reason": None,
            "machine_id": None,
            "replan_flag": None,
            "plot_id": None,
            "task_id": None,
            "task_type": None,
            "progress": None,
            "actual_consumption": None,
        }
        def _unwrap(v):
            if (
                isinstance(v, dict)
                and "value" in v
                and "source" in v
                and "timestamp" in v
            ):
                return v.get("value")
            return v
        try:
            if self._state is None:
                return result
            _a = getattr(self._state, "A", None)
            if _a is not None and isinstance(getattr(_a, "raw", None), dict):
                _trig = _unwrap(self._state.M.raw.get("feedback_trigger") or _a.raw.get("feedback_trigger"))
                if isinstance(_trig, dict):
                    result["trigger"] = _trig.get("trigger")
                    result["replan"] = bool(_trig.get("replan"))
                    result["reason"] = _trig.get("reason")
                    result["machine_id"] = _trig.get("machine_id")
                    result["plot_id"] = _trig.get("plot_id")
                    result["task_id"] = _trig.get("task_id")
                    result["task_type"] = _trig.get("task_type")
                    result["progress"] = _trig.get("progress")
                    result["actual_consumption"] = _trig.get("actual_consumption")
            _m = getattr(self._state, "M", None)
            if _m is not None and isinstance(getattr(_m, "raw", None), dict):
                _queue = _unwrap(_m.raw.get("feedback_replan_queue"))
                if isinstance(_queue, list) and len(_queue) > 0:
                    _flag = _queue[0]
                elif _unwrap(_m.raw.get("feedback_replan_flag")) is not None:
                    _flag = _unwrap(_m.raw.get("feedback_replan_flag"))
                else:
                    _flag = None

                if isinstance(_flag, dict):
                    result["replan_flag"] = _flag
                    result["replan"] = True
                    if result["reason"] is None:
                        result["reason"] = _flag.get("reason")
                    if result["machine_id"] is None:
                        result["machine_id"] = _flag.get("machine_id")
                    if result["plot_id"] is None:
                        result["plot_id"] = _flag.get("plot_id")
                    if result["task_id"] is None:
                        result["task_id"] = _flag.get("task_id")
                    if result["task_type"] is None:
                        result["task_type"] = _flag.get("task_type")
                    if result["progress"] is None:
                        result["progress"] = _flag.get("progress")
                    if result["actual_consumption"] is None:
                        result["actual_consumption"] = _flag.get("actual_consumption")
        except Exception:
            return result
        return result


    def is_replan_feedback_consumed(self, replan_key: str) -> bool:
        try:
            if not replan_key:
                return False
            return str(replan_key) in self._consumed_replan_keys
        except Exception:
            return False

    def mark_replan_feedback_consumed(self, replan_key: str) -> None:
        try:
            if not replan_key:
                return
            self._consumed_replan_keys.add(str(replan_key))
            if len(self._consumed_replan_keys) > 256:
                to_drop = sorted(self._consumed_replan_keys)[:128]
                for k in to_drop:
                    self._consumed_replan_keys.discard(k)
        except Exception:
            _logger.debug(
                "SharedStateManager.mark_replan_feedback_consumed failed: %s",
                traceback.format_exc(),
            )

    def clear_consumed_replan_flag(
        self,
        replan_key: str,
        machine_id: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> None:
        try:
            if not replan_key or self._state is None:
                return
            from shared_state.models import StatePatch, StatePatchItem

            existing_consumed = self._state.H.raw.get("consumed_replan_keys")
            if not isinstance(existing_consumed, list):
                existing_consumed = []
            else:
                existing_consumed = list(existing_consumed)
            consumed_entry = {
                "key": str(replan_key),
                "ts": _now_iso(),
                "machine_id": machine_id,
                "reason": reason,
            }
            existing_consumed.append(consumed_entry)

            _raw_queue = self._state.M.raw.get("feedback_replan_queue")
            if (
                isinstance(_raw_queue, dict)
                and "value" in _raw_queue
                and "source" in _raw_queue
                and "timestamp" in _raw_queue
            ):
                existing_queue = _raw_queue.get("value")
            else:
                existing_queue = _raw_queue
            new_queue = None
            if isinstance(existing_queue, list):
                new_queue = list(existing_queue)
                _removed = False
                for _idx, _entry in enumerate(new_queue):
                    if not isinstance(_entry, dict):
                        continue
                    _mid = _entry.get("machine_id") or ""
                    _ets = _entry.get("ts") or ""
                    _ekey = f"{_mid}:{_ets}" if _ets else \
                        f"{_mid}:{_entry.get('reason') or ''}"
                    if str(_ekey) == str(replan_key):
                        new_queue.pop(_idx)
                        _removed = True
                        break
                if not _removed and new_queue:
                    new_queue.pop(0)

            patch_items = [
                StatePatchItem(
                    path="H.raw.consumed_replan_keys",
                    value=existing_consumed,
                    provided=True,
                    source="replan_consumption",
                ),
                StatePatchItem(
                    path="M.raw.feedback_replan_flag",
                    value=None,
                    provided=True,
                    source="replan_consumption",
                ),
            ]
            if new_queue is not None:
                patch_items.append(
                    StatePatchItem(
                        path="M.raw.feedback_replan_queue",
                        value=new_queue,
                        provided=True,
                        source="replan_consumption",
                    )
                )
            patch = StatePatch(
                items=patch_items,
                update_type="execution_update",
                source_agent="clear_consumed_replan_flag",
            )

            event = build_transition_event(
                operator_type="execution",
                source_agent="replan_consumption",
                changed_fields=[
                    "H.raw.consumed_replan_keys",
                    "M.raw.feedback_replan_flag",
                    "M.raw.feedback_replan_queue",
                ],
                goal={
                    "kind": "clear_consumed_replan_flag",
                    "consumed_key": str(replan_key),
                },
                external_input={
                    "kind": "replan_flag_consumption",
                    "consumed_key": str(replan_key),
                },
                execution_feedback={
                    "consumed_key": str(replan_key),
                    "remaining_queue_len": (
                        len(new_queue) if isinstance(new_queue, list) else None
                    ),
                },
            )
            self._apply_and_track(event, patch)
            self.save()
        except Exception:
            _logger.debug(
                "SharedStateManager.clear_consumed_replan_flag failed: %s",
                traceback.format_exc(),
            )

    def bind_runtime_context(
        self,
        session_id: Optional[str] = None,
        shared_state_id: Optional[str] = None,
        goal: Optional[str] = None,
    ) -> None:
        try:
            if session_id is not None:
                self.runtime_session_id = str(session_id)
                register_manager(str(session_id), self)
                self._session_aliases.add(str(session_id))
            if shared_state_id:
                self.runtime_shared_state_id = str(shared_state_id)
            if goal is not None:
                self.runtime_goal = str(goal)
        except Exception:
            _logger.error(
                "SharedStateManager.bind_runtime_context failed: %s",
                traceback.format_exc(),
            )

    def bind_pending_gamma(
        self,
        gamma: Optional[int],
        action_id: Optional[str] = None,
    ) -> None:
        try:
            self.pending_gamma = gamma
            self.pending_gamma_action_id = action_id
        except Exception:
            _logger.error(
                "SharedStateManager.bind_pending_gamma failed: %s",
                traceback.format_exc(),
            )

    def clear_pending_gamma(self) -> None:
        try:
            self.pending_gamma = None
            self.pending_gamma_action_id = None
        except Exception:
            _logger.debug(
                "SharedStateManager.clear_pending_gamma failed: %s",
                traceback.format_exc(),
            )

    def matches_context(
        self,
        shared_state_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> bool:
        try:
            if shared_state_id:
                return str(self._state.state_id) == str(shared_state_id)
            if session_id is not None:
                sid = str(session_id)
                if self.runtime_session_id and self.runtime_session_id == sid:
                    return True
                if self._state.source_session_id and str(self._state.source_session_id) == sid:
                    return True
                return sid in self._session_aliases
            return False
        except Exception:
            _logger.error(
                "SharedStateManager.matches_context failed: %s",
                traceback.format_exc(),
            )
            return False

    def sync(self, agent_name: str, master_state: Dict[str, Any],
             transition_context: Optional[Any] = None) -> bool:
        return self.sync_master_step(agent_name, master_state, transition_context)


    def sync_master_step(self, agent_name: str, master_state: Dict[str, Any],
                         transition_context: Optional[Any] = None) -> bool:
        try:
            if not self._guard_persist_fork():
                return False
            self._do_sync(agent_name, master_state, transition_context)
            return not self._persist_failed
        except Exception:
            _logger.error(
                "SharedStateManager.sync_master_step failed for agent=%s: %s",
                agent_name,
                traceback.format_exc(),
            )
            return False

    def record_inventory_configuration(self, configured):
        """Apply changed warehouse counts without restoring stock consumed on other tasks."""
        from copy import deepcopy
        from scheduling.horizon import stock_amounts
        current_counts = stock_amounts(configured)
        for _ in range(3):
            self.reload_latest_snapshot()
            before = self.shared_state
            record = before.R.warehouse_inventory
            stock = deepcopy(record.value) if record else {}
            old = stock_amounts(before.R.raw.get("configured_inventory", stock))
            changed = {k for k in old.keys() | current_counts.keys() if old.get(k) != current_counts.get(k)}
            if not changed:
                return True
            for group, name in changed:
                if group == "seeds":
                    stock[group] = current_counts.get((group, name), 0)
                else:
                    values = stock.setdefault(group, {})
                    if (group, name) in current_counts:
                        values[name] = current_counts[group, name]
                    else:
                        values.pop(name, None)
            patch = StatePatch(items=[
                StatePatchItem("R.warehouse_inventory", stock, True, source="warehouse_inventory",
                               reliability_flag="observed", dependency_tags=["inventory"], update_trigger="stock_edit"),
                StatePatchItem("R.raw.configured_inventory", configured, True, source="warehouse_inventory")])
            event = build_transition_event("execution", "warehouse_inventory")
            candidate = apply_transition(before, event, patch)
            if candidate.version != before.version + 1:
                return False
            saved = self._persistence.save_snapshot_conditional(candidate, before.version)
            if saved == "saved":
                self._state = candidate
                self._last_saved_version = candidate.version
                return True
            if saved != "version_conflict":
                break
        return False

    def record_alns_result(
        self, alns_result: Dict[str, Any], session_id: Optional[str] = None,
        current_goal: Optional[str] = None, horizon_fields=None, expected_version=None,
    ) -> bool:
        try:
            from shared_state.executability import assess, fixed_visits, timestamp, valid_joint_assignment
            self.reload_latest_snapshot()
            if not self._guard_persist_fork() or (expected_version is not None and expected_version != self.version):
                return False
            assignments = _iter_alns_assignments(alns_result)
            if assignments:
                operation = str((alns_result or {}).get("operation_type", "alns")) if isinstance(alns_result, dict) else "alns"
                session = str(session_id) if session_id is not None else "0"
                for row in assignments:
                    if not row.get("task_id"):
                        row["task_id"] = f"{operation}:{session}:{self.version}:{row.get('plot_id')}:{row.get('task_type')}"
            before = self.shared_state
            validation_state = before
            if horizon_fields is not None:
                from copy import deepcopy
                validation_state = deepcopy(before)
                validation_state.M.raw["horizon_fields"] = horizon_fields
            if assignments and {r.get("task_id") for r in assignments}.intersection(
                    r["task_id"] for r in fixed_visits(before)):
                return False
            if assignments and not valid_joint_assignment(validation_state, assignments, assess(before).judgments,
                                                        timestamp(before.current_date)):
                return False
            adapter_input = {"task_list": assignments} if assignments else alns_result
            adapter_patch = apply_alns_result(adapter_input, session_id)
            adapter_patch.items.append(StatePatchItem(path="M.raw.fixed_visits", value=fixed_visits(before),
                                                     source="alns", provided=True))
            if horizon_fields is not None:
                adapter_patch.items.append(StatePatchItem(path="M.raw.horizon_fields", value=horizon_fields,
                                                         source="alns", provided=True))
            op_patch = update_execution_state({
                "session_id": session_id or "",
            })
            merged = _merge_patches(adapter_patch, op_patch)
            merged.update_type = "execution_update"
            merged.source_agent = "alns"

            _alns_version = self._state.version + 1
            merged.items.append(StatePatchItem(
                path="M.raw.alns_state_version_ref",
                value=_alns_version,
                provided=_alns_version,
                source="alns",
            ))

            feedback_summary = {
                "step": "alns_allocation",
                "task_count": len(assignments),
                "plot_ids": sorted({str(a.get("plot_id")) for a in assignments
                                    if a.get("plot_id") is not None}),
                "machine_ids": sorted({str(mid) for a in assignments
                                       for mid in (a.get("machine_id"), *a.get("support_machine_ids", []))
                                       if mid is not None}),
                "allocation": summarize_existing_value(alns_result),
                "allocation_full": safe_json_value(assignments),
            }

            event = build_transition_event(
                operator_type="execution",
                source_agent="alns",
                goal=current_goal or "alns_allocation",
                execution_feedback=feedback_summary,
                source_session_id=session_id or "",
                metadata_changes=self._session_metadata_change(session_id),
            )
            selected = apply_transition(before, event, merged)
            if selected.version != before.version + 1 or not all(
                    selected.T.judgments[f"{a['plot_id']}:{a['task_type']}"]["rea"] for a in assignments):
                return False
            outcome = self._persistence.save_snapshot_conditional(selected, before.version)
            if outcome != "saved":
                self.reload_latest_snapshot()
                return False
            self._state = selected
            self._last_saved_version = selected.version
            self.last_alns_state_version = selected.version
            self._save_context_link(session_id, {"task_list": assignments})
            return True
        except Exception:
            _logger.error(
                "SharedStateManager.record_alns_result failed: %s",
                traceback.format_exc(),
            )
            return False

    def sync_alns_result(
        self,
        alns_result: Dict[str, Any],
        session_id: Optional[str] = None,
    ) -> None:
        self.record_alns_result(alns_result, session_id)

    def _completion_receipt(self, feedback):
        """Resolve one machine's report against an outstanding visit, including its support team."""
        from shared_state.executability import selected_and_fixed
        completion = feedback.get("task_complete")
        if completion is None:
            return None
        if not isinstance(completion, dict) or not completion.get("task_id"):
            raise ValueError("Completion requires a task ID")
        task_id = completion.get("task_id")
        mid = str(feedback.get("machine_id"))
        receipts = self._state.H.raw.get("visit_receipts", {})
        existing = receipts.get(task_id, {})
        row = next((r for r in selected_and_fixed(self._state) if r.get("task_id") == task_id), None)
        if not row and not existing:
            raise ValueError("Unknown visit")
        team = existing.get("team") or [str(row["machine_id"]), *map(str, row.get("support_machine_ids", []))]
        plot = existing["plot_id"] if existing else row["plot_id"]
        tasks = existing["tasks"] if existing else row["visit_tasks"]
        supplied = completion.get("task_type")
        if isinstance(supplied, str):
            supplied = [supplied]
        if (mid not in team or str(completion.get("machine_id", mid)) != mid
                or str(completion.get("plot_id", plot)) != str(plot)
                or (supplied is not None and set(supplied) != set(tasks))
                or float(completion.get("progress", 100)) != 100):
            raise ValueError("Completion does not match the selected visit")
        received = set(existing.get("received", ()))
        if mid in received or task_id in self._state.H.raw.get("completed_visits", {}):
            return "duplicate", receipts, None
        received.add(mid)
        receipt = dict(team=team, plot_id=plot, tasks=tasks, received=sorted(received))
        updated = {**receipts, task_id: receipt}
        if received != set(team):
            return "partial", updated, None
        if not row:
            raise ValueError("Assignment unavailable")
        return "complete", updated, row

    def _build_machine_feedback_patch(
        self,
        feedback: Dict[str, Any],
        session_id: Optional[str] = None,
    ) -> StatePatch:
        from cloud_server.protocol import accepts_execution_mode
        if not accepts_execution_mode(feedback):
            raise ValueError("Execution mode mismatch")
        fault_records_val = None
        feedback_history_val = None
        machine_feedback_val = None
        if self._state.H.fault_records and self._state.H.fault_records.value:
            fault_records_val = self._state.H.fault_records.value
        if self._state.H.feedback_history and self._state.H.feedback_history.value:
            feedback_history_val = self._state.H.feedback_history.value
        if self._state.M.machine_feedback and self._state.M.machine_feedback.value:
            machine_feedback_val = self._state.M.machine_feedback.value
        fuel_status_val = None
        if self._state.R.fuel_status and self._state.R.fuel_status.value:
            fuel_status_val = self._state.R.fuel_status.value
        alns_task_history_val = None
        if self._state.H.alns_task_history and self._state.H.alns_task_history.value:
            alns_task_history_val = self._state.H.alns_task_history.value

        receipt = self._completion_receipt(feedback)
        if receipt:
            completion = feedback["task_complete"]
            feedback = dict(feedback)
            for field in ("task_id", "plot_id", "task_type", "progress", "actual_consumption"):
                if field in completion:
                    feedback[field] = completion[field]
            if receipt[0] == "partial":
                feedback["feedback_type"] = "team_member_finished"
        adapter_patch = apply_machine_feedback(
            feedback,
            existing_fault_records=fault_records_val,
            existing_feedback_history=feedback_history_val,
            existing_machine_feedback=machine_feedback_val,
            existing_fuel_status=fuel_status_val,
            existing_alns_task_history=alns_task_history_val,
            existing_replan_queue=self._state.M.raw.get("feedback_replan_queue"),
        )
        completion = feedback.get("task_complete")
        if isinstance(completion, dict):
            from shared_state.executability import selected_and_fixed
            from datetime import timezone
            from scheduling.horizon import material_amounts, stock_amounts
            from collections import Counter
            from math import isfinite
            from copy import deepcopy
            rows = selected_and_fixed(self._state)
            done = dict(self._state.H.raw.get("completed_visits", {}))
            outcome, receipts, matched = receipt
            adapter_patch.items.append(StatePatchItem(path="H.raw.visit_receipts", value=receipts, provided=True))
            if outcome == "complete":
                inventory = self._state.R.warehouse_inventory
                stock = deepcopy(inventory.value) if inventory else {}
                stamp = datetime.now(timezone.utc).timestamp()
                actions = dict(self._state.H.raw.get("completed_actions", {}))
                consumption = Counter()
                for row in rows:
                    if (row.get("start_at") != matched.get("start_at") or row.get("task_id") in done
                            or row["plot_id"] != matched["plot_id"] or row["machine_id"] != matched["machine_id"]
                            or row["task_type"] not in matched["visit_tasks"]):
                        continue
                    done[row["task_id"]] = stamp
                    date = row.get("planning_date") or self._state.current_date
                    actions[f"{date}|{row['plot_id']}:{row['task_type']}"] = stamp
                    consumption.update(material_amounts(row["material_requirements"]))
                actual = completion.get("actual_consumption", feedback.get("actual_consumption"))
                if actual is not None:
                    if not isinstance(actual, dict):
                        raise ValueError("Invalid consumption report")
                    known = {"seeds", "fertilizers", "pesticides", "seed_consumption",
                             "fertilizer_consumption", "pesticide_consumption"}
                    if not set(actual).issubset(known):
                        raise ValueError("Unrecognized consumption unit")
                    for value in actual.values():
                        values = value.values() if isinstance(value, dict) else [value]
                        if any(type(n) not in (int, float) or not isfinite(n) or n < 0 for n in values):
                            raise ValueError("Invalid consumption amount")
                    amounts = {**stock_amounts(actual), **material_amounts(actual)}
                    for item, qty in amounts.items():
                        if item not in consumption or not isfinite(qty) or qty < 0:
                            raise ValueError("Invalid consumption for the selected visit")
                        consumption[item] = qty
                for (group, name), qty in consumption.items():
                    if group == "seeds" and stock.get(group) is not None:
                        stock[group] = max(0.0, stock[group] - qty)
                    elif name in (stock.get(group) or {}):
                        stock[group][name] = max(0.0, stock[group][name] - qty)
                adapter_patch.items.append(StatePatchItem(path="H.raw.completed_visits", value=done, provided=True))
                adapter_patch.items.append(StatePatchItem(path="H.raw.completed_actions", value=actions, provided=True))
                if stock and stock != inventory.value:
                    adapter_patch.items.append(StatePatchItem(path="R.warehouse_inventory", value=stock, provided=True,
                                              source="completed_visit", reliability_flag="normal",
                                              dependency_tags=["inventory"], update_trigger="machine_feedback"))
        op_patch = update_execution_state({"session_id": session_id or ""})
        merged = _merge_patches(adapter_patch, op_patch)
        merged.update_type = "execution_update"
        merged.source_agent = "websocket"
        return merged

    def _build_machine_feedback_o(
        self,
        feedback: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        try:
            if not isinstance(feedback, dict) or not feedback:
                return None
            return {
                "step": "machine_feedback",
                "machine_id": feedback.get("machine_id")
                or feedback.get("machineId")
                or feedback.get("agent_id"),
                "feedback": summarize_existing_value(feedback),
            }
        except Exception:
            _logger.debug(
                "SharedStateManager._build_machine_feedback_o failed: %s",
                traceback.format_exc(),
            )
            return None

    def record_machine_feedback(
        self,
        feedback: Dict[str, Any],
        session_id: Optional[str] = None,
    ) -> bool:
        try:
            from cloud_server.protocol import accepts_execution_mode
            if not accepts_execution_mode(feedback) or not self._guard_persist_fork():
                return False
            if getattr(self._persistence, "save_snapshot_conditional", None) is not None:
                return self._apply_machine_feedback_with_retry(feedback, session_id) in ("saved", "duplicate")
            receipt = self._completion_receipt(feedback)
            if receipt and receipt[0] == "duplicate":
                return True
            merged = self._build_machine_feedback_patch(feedback, session_id)

            event = build_transition_event(
                operator_type="execution",
                source_agent="websocket.machine_feedback",
                goal="machine_feedback",
                execution_feedback=self._build_machine_feedback_o(feedback),
                source_session_id=session_id or "",
                metadata_changes=self._session_metadata_change(session_id),
            )
            self._state = apply_transition(self._state, event, merged)
            self.save()
            return not self._persist_failed
        except Exception:
            _logger.error(
                "SharedStateManager.record_machine_feedback failed: %s",
                traceback.format_exc(),
            )
            return False

    def sync_machine_feedback(
        self,
        feedback: Dict[str, Any],
        session_id: Optional[str] = None,
    ) -> None:
        self.record_machine_feedback(feedback, session_id)


    def _extract_context_keys(
        self,
        payload: Optional[Dict[str, Any]],
        session_id: Optional[str] = None,
    ) -> Dict[str, Optional[str]]:
        keys: Dict[str, Optional[str]] = {
            "session_id": session_id,
            "task_id": None,
            "machine_id": None,
            "plot_id": None,
        }
        try:
            if isinstance(payload, dict):
                sources: List[Dict[str, Any]] = [payload]
                for _nested_key in ("task_info", "current_task", "task_complete"):
                    _nested = payload.get(_nested_key)
                    if isinstance(_nested, dict):
                        sources.append(_nested)

                def _first(*names: str) -> Optional[Any]:
                    for src in sources:
                        for n in names:
                            v = src.get(n)
                            if v is not None:
                                return v
                    return None

                task_id = _first("task_id", "taskId", "current_task_id")
                machine_id = _first("machine_id", "machineId", "agent_id")
                plot_id = _first("plot_id", "plotId", "current_plot_id", "field_id")
                sid = _first("session_id", "source_session_id")

                if task_id is not None:
                    keys["task_id"] = str(task_id)
                if machine_id is not None:
                    keys["machine_id"] = str(machine_id)
                if plot_id is not None:
                    keys["plot_id"] = str(plot_id)
                if keys["session_id"] is None and sid is not None:
                    keys["session_id"] = str(sid)
        except Exception:
            _logger.error(
                "SharedStateManager._extract_context_keys failed: %s",
                traceback.format_exc(),
            )
        return keys

    def _call_context_saver(
        self,
        saver: Any,
        state_id: str,
        keys: Dict[str, Optional[str]],
        state_version: Optional[int],
    ) -> None:
        try:
            saver(
                state_id=state_id,
                session_id=keys.get("session_id"),
                task_id=keys.get("task_id"),
                machine_id=keys.get("machine_id"),
                plot_id=keys.get("plot_id"),
                state_version=state_version,
            )
        except TypeError:
            try:
                saver(
                    state_id=state_id,
                    session_id=keys.get("session_id"),
                    task_id=keys.get("task_id"),
                    machine_id=keys.get("machine_id"),
                    plot_id=keys.get("plot_id"),
                )
            except Exception:
                _logger.error(
                    "SharedStateManager._call_context_saver (legacy) failed: %s",
                    traceback.format_exc(),
                )
        except Exception:
            _logger.error(
                "SharedStateManager._call_context_saver failed: %s",
                traceback.format_exc(),
            )

    def _save_context_link(
        self,
        session_id: Optional[str],
        payload: Optional[Dict[str, Any]],
    ) -> None:
        if self._persistence is None:
            return
        try:
            state_id = self._state.state_id
            if not state_id:
                return

            saver = getattr(self._persistence, "save_context_link", None)
            if saver is None:
                return

            state_version = self._state.version
            top_keys = self._extract_context_keys(payload, session_id)
            if any(top_keys.values()):
                self._call_context_saver(
                    saver, state_id, top_keys, state_version,
                )

            if isinstance(payload, dict):
                assignments = _iter_alns_assignments(payload)
                for a in assignments:
                    if not isinstance(a, dict):
                        continue
                    t_keys = self._extract_context_keys(a, session_id)
                    if t_keys.get("plot_id") is None and a.get("plot_id") is not None:
                        t_keys["plot_id"] = str(a.get("plot_id"))
                    if any(t_keys.values()):
                        self._call_context_saver(saver, state_id, t_keys, state_version)
                        for mid in a.get("support_machine_ids", []):
                            linked = dict(t_keys, machine_id=str(mid))
                            self._call_context_saver(saver, state_id, linked, state_version)
        except Exception:
            _logger.error(
                "SharedStateManager._save_context_link failed: %s",
                traceback.format_exc(),
            )

    def _apply_machine_feedback_with_retry(
        self,
        feedback: Dict[str, Any],
        session_id: Optional[str] = None,
        max_retries: int = 3,
    ) -> str:
        if self._persistence is None:
            return "failed"

        conditional = getattr(self._persistence, "save_snapshot_conditional", None)
        if conditional is None:
            return "saved" if self.record_machine_feedback(feedback, session_id) else "failed"

        attempts = max(1, int(max_retries))
        for _attempt in range(attempts):
            try:
                from cloud_server.protocol import accepts_execution_mode
                if not accepts_execution_mode(feedback):
                    return "failed"
                receipt = self._completion_receipt(feedback)
                if receipt and receipt[0] == "duplicate":
                    return "duplicate"
                expected_parent = self._state.version
                merged = self._build_machine_feedback_patch(feedback, session_id)
                event = build_transition_event(
                    operator_type="execution",
                    source_agent="websocket.machine_feedback",
                    goal="machine_feedback",
                    execution_feedback=self._build_machine_feedback_o(feedback),
                    source_session_id=session_id or "",
                    metadata_changes=self._session_metadata_change(session_id),
                )
                candidate = apply_transition(self._state, event, merged)
                if candidate.version != expected_parent + 1:
                    return "failed"

                outcome = conditional(candidate, expected_parent)
                if outcome == "saved":
                    self._state = candidate
                    self._last_saved_version = self._state.version
                    return "saved"
                if outcome == "version_conflict":
                    reloaded = None
                    loader = getattr(
                        self._persistence, "load_latest_snapshot", None
                    )
                    if loader is not None:
                        reloaded = loader(self._state.state_id)
                    if reloaded is None:
                        break
                    self._state = reloaded
                    self._last_saved_version = self._state.version
                    continue
                break
            except Exception:
                _logger.error(
                    "SharedStateManager._apply_machine_feedback_with_retry "
                    "attempt failed: %s",
                    traceback.format_exc(),
                )
                break

        try:
            sink = getattr(self._persistence, "save_unassociated_feedback", None)
            if sink is not None:
                sink(
                    feedback,
                    lookup_keys=self._extract_context_keys(feedback, session_id),
                )
        except Exception:
            _logger.error(
                "SharedStateManager._apply_machine_feedback_with_retry sink "
                "failed: %s",
                traceback.format_exc(),
            )
        return "version_conflict"

    def _feedback_matches_current_state(
        self,
        keys: Dict[str, Optional[str]],
    ) -> bool:
        try:
            sess = keys.get("session_id")
            task = keys.get("task_id")
            machine = keys.get("machine_id")
            plot = keys.get("plot_id")

            if not any((sess, task, machine, plot)):
                return True

            if sess and self.matches_context(session_id=sess):
                return True

            if self._persistence is not None:
                finder = getattr(
                    self._persistence, "find_state_id_by_context", None
                )
                if finder is not None:
                    located_id = finder(
                        session_id=sess,
                        task_id=task,
                        machine_id=machine,
                        plot_id=plot,
                    )
                    if located_id is not None:
                        return str(located_id) == str(self._state.state_id)
                    return False

            return bool(sess and self.matches_context(session_id=sess))
        except Exception:
            _logger.error(
                "SharedStateManager._feedback_matches_current_state failed: %s",
                traceback.format_exc(),
            )
            return False

    def record_feedback_with_context(
        self,
        feedback: Dict[str, Any],
        session_id: Optional[str] = None,
    ) -> str:
        try:
            keys = self._extract_context_keys(feedback, session_id)

            if (
                self.owns_state
                and self._state is not None
                and self._state.state_id
                and str(self._state.state_id) != "session_init"
                and self._feedback_matches_current_state(keys)
            ):
                if self._persistence is not None and getattr(
                    self._persistence, "save_snapshot_conditional", None
                ) is not None:
                    _outcome = self._apply_machine_feedback_with_retry(
                        feedback, keys["session_id"]
                    )
                    return "applied" if _outcome == "saved" else _outcome
                else:
                    _ok = self.record_machine_feedback(feedback, keys["session_id"])
                    return "applied" if _ok else "failed"

            located = None
            if self._persistence is not None:
                finder = getattr(self._persistence, "find_state_by_session_or_task", None)
                if finder is not None:
                    located = finder(
                        session_id=keys["session_id"],
                        task_id=keys["task_id"],
                        machine_id=keys["machine_id"],
                        plot_id=keys["plot_id"],
                    )

            if located is not None:
                self._state = located
                self._last_saved_version = self._state.version
                _outcome = self._apply_machine_feedback_with_retry(
                    feedback, keys["session_id"]
                )
                return "applied" if _outcome == "saved" else _outcome

            if self._persistence is not None:
                sink = getattr(self._persistence, "save_unassociated_feedback", None)
                if sink is not None:
                    sink(feedback, lookup_keys=keys)
            return "unassociated"
        except Exception:
            _logger.error(
                "SharedStateManager.record_feedback_with_context failed: %s",
                traceback.format_exc(),
            )
            return "failed"

    def _commit_snapshot(self, event, patch) -> bool:
        """Reject a stale derivation. Its caller must recompute from the current parent."""
        if not self._guard_persist_fork():
            return False
        before = self._state
        candidate = apply_transition(before, event, patch)
        if candidate.version != before.version + 1:
            return False
        self._clear_pending_replay()
        self._state = candidate
        if self._persistence is None:
            return True
        if self.save() and self._state is candidate:
            return True
        if self._state is candidate:
            self._state = before
        return False

    def transition_evidence(
        self,
        evidence_data: Dict[str, Any],
        source_agent: str = "evidence_operator",
        goal: Optional[str] = None,
        session_id: Optional[str] = None,
        external_input: Optional[Any] = None,
        execution_feedback: Optional[Any] = None,
    ) -> bool:
        try:
            patch = update_evidence_state(evidence_data)
            event = build_transition_event(
                operator_type="evidence",
                source_agent=source_agent,
                goal=goal or "evidence_update",
                external_input=external_input,
                execution_feedback=execution_feedback,
                source_session_id=session_id or "",
            )
            return self._commit_snapshot(event, patch)
        except Exception:
            _logger.error(
                "SharedStateManager.transition_evidence failed: %s",
                traceback.format_exc(),
            )
            return False

    def transition_action(
        self,
        action_data: Dict[str, Any],
        source_agent: str = "action_operator",
        goal: Optional[str] = None,
        session_id: Optional[str] = None,
        external_input: Optional[Any] = None,
        execution_feedback: Optional[Any] = None,
    ) -> bool:
        try:
            patch = update_action_state(action_data)
            event = build_transition_event(
                operator_type="action",
                source_agent=source_agent,
                goal=goal or "action_update",
                external_input=external_input,
                execution_feedback=execution_feedback,
                source_session_id=session_id or "",
            )
            return self._commit_snapshot(event, patch)
        except Exception:
            _logger.error(
                "SharedStateManager.transition_action failed: %s",
                traceback.format_exc(),
            )
            return False

    def transition_execution(
        self,
        execution_data: Dict[str, Any],
        source_agent: str = "execution_operator",
        goal: Optional[str] = None,
        session_id: Optional[str] = None,
        external_input: Optional[Any] = None,
        execution_feedback: Optional[Any] = None,
    ) -> bool:
        try:
            patch = update_execution_state(execution_data)
            event = build_transition_event(
                operator_type="execution",
                source_agent=source_agent,
                goal=goal or "execution_update",
                external_input=external_input,
                execution_feedback=execution_feedback,
                source_session_id=session_id or "",
            )
            return self._commit_snapshot(event, patch)
        except Exception:
            _logger.error(
                "SharedStateManager.transition_execution failed: %s",
                traceback.format_exc(),
            )
            return False

    def sync_daily_summary(self, master_state: Dict[str, Any]) -> None:
        try:
            self._do_sync("daily_summary", master_state)
        except Exception:
            _logger.error(
                "SharedStateManager.sync_daily_summary failed: %s",
                traceback.format_exc(),
            )

    def update_date_and_stage(
        self,
        new_date: Optional[str] = None,
        new_stage: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> None:
        try:
            metadata_changes: Dict[str, Any] = {}

            if new_date and new_date != self._state.current_date:
                metadata_changes["current_date"] = {
                    "old": self._state.current_date, "new": new_date,
                }

            if new_stage and new_stage != self._state.operation_stage:
                metadata_changes["operation_stage"] = {
                    "old": self._state.operation_stage, "new": new_stage,
                }

            if session_id and session_id != self._state.source_session_id:
                metadata_changes["source_session_id"] = {
                    "old": self._state.source_session_id, "new": session_id,
                }

            if not metadata_changes:
                return

            event = build_transition_event(
                operator_type="action",
                source_agent="date_stage_update",
                goal="date_stage_update",
                source_session_id=session_id or "",
                metadata_changes=metadata_changes,
            )
            self._state = apply_transition(self._state, event, None)
            self.save()
        except Exception:
            _logger.error(
                "SharedStateManager.update_date_and_stage failed: %s",
                traceback.format_exc(),
            )

    def _session_metadata_change(self, session_id: Optional[str]) -> Optional[Dict[str, Any]]:
        try:
            if session_id is None:
                return None
            sid = str(session_id)
            if not sid:
                return None
            if sid == (self._state.source_session_id or None):
                return None
            return {
                "source_session_id": {
                    "old": self._state.source_session_id,
                    "new": sid,
                }
            }
        except Exception:
            return None

    def _build_step_metadata_changes(
        self,
        new_date: Optional[str],
        new_stage: Optional[str],
        session_id: Optional[str],
    ) -> Optional[Dict[str, Any]]:
        try:
            md: Dict[str, Any] = {}
            if new_date and new_date != self._state.current_date:
                md["current_date"] = {"old": self._state.current_date, "new": new_date}
            if new_stage and new_stage != self._state.operation_stage:
                md["operation_stage"] = {"old": self._state.operation_stage, "new": new_stage}
            sess = self._session_metadata_change(session_id)
            if sess:
                md.update(sess)
            return md or None
        except Exception:
            return None

    def _resync_after_conflict(self) -> None:
        try:
            loader = getattr(self._persistence, "load_latest_snapshot", None)
            reloaded = loader(self._state.state_id) if loader is not None else None
            if reloaded is not None:
                self._state = reloaded
                self._last_saved_version = self._state.version
                self._persist_failed = False
                return
        except Exception:
            _logger.error(
                "SharedStateManager._resync_after_conflict reload failed: %s",
                traceback.format_exc(),
            )
        self._persist_failed = True
        self._persist_failed_version = self._state.version

    def _apply_and_track(
        self,
        event: Any,
        patch: Optional[Any],
    ) -> None:
        try:
            parent = self._state.version
            self._state = apply_transition(self._state, event, patch)
            if self._state.version == parent + 1:
                self._pending_replay_event = event
                self._pending_replay_patch = patch
                self._pending_replay_parent = parent
            else:
                self._clear_pending_replay()
        except Exception:
            self._clear_pending_replay()
            self._state = apply_transition(self._state, event, patch)

    def _clear_pending_replay(self) -> None:
        self._pending_replay_event = None
        self._pending_replay_patch = None
        self._pending_replay_parent = None

    def _guard_persist_fork(self) -> bool:
        try:
            if not self._persist_failed:
                return True
            if self.reload_latest_snapshot():
                self._persist_failed = False
                self._persist_failed_version = -1
                _logger.warning(
                    "SharedStateManager: recovered from persist fork by reloading "
                    "latest persisted snapshot (now version=%s).",
                    self._state.version,
                )
                return True
            _logger.error(
                "SharedStateManager: persist fork unresolved (reload failed); "
                "refusing to advance transition on dirty in-memory state."
            )
            return False
        except Exception:
            _logger.error(
                "SharedStateManager._guard_persist_fork failed: %s",
                traceback.format_exc(),
            )
            try:
                from scheduling.alns_channel import _strict_gate_enabled
                if _strict_gate_enabled():
                    _logger.warning(
                        "[P1-13][降级] _guard_persist_fork 异常，严格模式 fail-closed "
                        "拒绝本次转移（persist_failed=%s, version=%s）。",
                        self._persist_failed,
                        getattr(self._state, "version", None),
                    )
                    return False
            except Exception:
                pass
            return True

    def commit_management_goal(
        self,
        management_goal_ref: str,
        operation_type: Optional[str] = None,
        source: str = "master_planner",
        session_id: Optional[str] = None,
    ) -> bool:
        try:
            if not management_goal_ref or self._state is None:
                return False
            from shared_state.models import StatePatch, StatePatchItem

            _tags = ["management_goal", "planner"]
            if operation_type:
                _tags.append(str(operation_type))
            patch = StatePatch(
                items=[
                    StatePatchItem(
                        path="A.management_goal",
                        value=management_goal_ref,
                        provided=True,
                        source=source,
                        timestamp=_now_iso(),
                        reliability_flag="normal",
                        dependency_tags=_tags,
                        update_trigger="agent_output",
                    )
                ],
                update_type="action_update",
                source_agent=source,
            )
            event = build_transition_event(
                operator_type="action",
                source_agent=source,
                changed_fields=["A.management_goal"],
                goal={
                    "management_goal": management_goal_ref,
                    "operation_type": operation_type or "",
                    "kind": "top_level_management_goal",
                },
                external_input={
                    "kind": "management_goal_input",
                    "operation_type": operation_type or "",
                    "management_goal_ref": management_goal_ref,
                    "source_session_id": session_id or "",
                },
                execution_feedback={
                    "kind": "management_goal_committed",
                    "written_path": "A.management_goal",
                    "source": source,
                },
                source_session_id=session_id or "",
            )
            self._apply_and_track(event, patch)
            _saved = self.save()
            try:
                from scheduling.alns_channel import _strict_gate_enabled
                _strict = bool(_strict_gate_enabled())
            except Exception:
                _strict = False
            if _strict and _saved is False:
                _logger.warning(
                    "[P0-15][降级] commit_management_goal 持久化失败，"
                    "严格模式返回 False：version=%s, session=%s",
                    getattr(self._state, "version", None), session_id,
                )
                return False
            return True
        except Exception:
            _logger.error(
                "SharedStateManager.commit_management_goal failed: %s",
                traceback.format_exc(),
            )
            return False

    _ROLE_SUBSTATE_UPDATE_TYPE = {
        "A": "action_update",
        "W": "evidence_update",
        "L": "evidence_update",
        "C": "evidence_update",
        "K": "evidence_update",
        "M": "execution_update",
        "R": "execution_update",
    }

    def _extract_role_read_set(
        self,
        produced: Any,
        role: str,
    ) -> Optional[Dict[str, Any]]:
        try:
            from shared_state.agent_interface import READ_SET_TRACE_KEY
            if not isinstance(produced, dict):
                return {"role": role, "typed_read_set_missing": True}
            _rs_trace = produced.get(READ_SET_TRACE_KEY)
            if not isinstance(_rs_trace, list) or not _rs_trace:
                return {"role": role, "typed_read_set_missing": True}
            _role_alias = {"farming_decision": "alns"}.get(role)
            _wanted = {role}
            if _role_alias:
                _wanted.add(_role_alias)
            _matched = None
            for _rs in reversed(_rs_trace):
                if isinstance(_rs, dict) and str(_rs.get("role")) in _wanted:
                    _matched = _rs
                    break
            if not isinstance(_matched, dict):
                return {"role": role, "typed_read_set_missing": True}
            _typed_values = _matched.get("values")
            if not isinstance(_typed_values, dict):
                _typed_values = _matched.get("consumable")
            return {
                "role": _matched.get("role"),
                "read_version": _matched.get("read_version"),
                "check_passed": _matched.get("check_passed"),
                "read_fields": _matched.get("read_fields")
                or list((_typed_values or {}).keys()),
                "typed_values": _typed_values or {},
                "low_reliability_fields": _matched.get("low_reliability_fields"),
                "missing_dependencies": _matched.get("missing_dependencies"),
            }
        except Exception:
            return None

    def commit_role_write(
        self,
        role: str,
        produced: Dict[str, Any],
        session_id: Optional[str] = None,
        source: Optional[str] = None,
        pre_step_snapshot: Optional[Dict[str, Any]] = None,
        logical_step_id: Optional[str] = None,
    ) -> bool:
        try:
            try:
                from scheduling.alns_channel import _strict_gate_enabled
                if not _strict_gate_enabled():
                    return False
            except Exception:
                return False

            if self._state is None or not role or not isinstance(produced, dict):
                return False

            from shared_state.agent_interface import (
                AUTHORIZED_WRITE_FIELDS,
                _WRITE_SOURCE_KEYS,
                validate_and_record_write,
            )

            _role = str(role)
            authorized = AUTHORIZED_WRITE_FIELDS.get(_role)
            source_keys = _WRITE_SOURCE_KEYS.get(_role)
            if not authorized or not source_keys:
                return False

            _src = source or _role

            _expected = None
            try:
                _v = self.version
                if isinstance(_v, int):
                    _expected = _v
            except Exception:
                _expected = None
            _wset = validate_and_record_write(
                self, _role, produced, state=produced,
                expected_parent_version=_expected,
                strict_check=True,
                pre_step_snapshot=pre_step_snapshot,
            )
            if _wset is not None and not getattr(_wset, "check_passed", True):
                _logger.info(
                    "commit_role_write: role=%s write-check failed, refusing "
                    "role self-commit (notes=%s)",
                    _role, getattr(_wset, "notes", None),
                )
                return False

            def _is_empty(v: Any) -> bool:
                return v is None or v == "" or v == {} or v == []

            items: List[StatePatchItem] = []
            substates_written: set = set()
            _dep_tags = [_role, "role_typed_write"]
            for substate_letter, field_names in authorized.items():
                for field_name in field_names:
                    key = f"{substate_letter}.{field_name}"
                    src_key = source_keys.get(key)
                    if src_key is None:
                        continue
                    value = produced.get(src_key)
                    if _is_empty(value):
                        continue
                    items.append(StatePatchItem(
                        path=key,
                        value=value,
                        provided=True,
                        source=_src,
                        timestamp=_now_iso(),
                        reliability_flag="normal",
                        dependency_tags=list(_dep_tags),
                        update_trigger="agent_output",
                    ))
                    substates_written.add(str(substate_letter).upper())

            if not items:
                return False

            if substates_written & {"M", "R"}:
                _update_type = "execution_update"
            elif "A" in substates_written:
                _update_type = "action_update"
            else:
                _update_type = "evidence_update"
            _op_type = {
                "execution_update": "execution",
                "action_update": "action",
                "evidence_update": "evidence",
            }[_update_type]

            patch = StatePatch(
                items=items,
                update_type=_update_type,
                source_agent=_src,
            )
            _typed_read_set = self._extract_role_read_set(produced, _role)
            _write_check: Dict[str, Any] = {
                "role": _role,
                "fields": [it.path for it in items],
            }
            if _wset is not None:
                try:
                    _write_check["parent_version"] = getattr(_wset, "parent_version", None)
                    _write_check["check_passed"] = getattr(_wset, "check_passed", None)
                    _write_check["version_consistent"] = getattr(
                        _wset, "version_consistent", None)
                    _write_check["notes"] = list(getattr(_wset, "notes", []) or [])
                except Exception:
                    pass
            _goal_payload: Dict[str, Any] = {
                "kind": "role_typed_write",
                "role": _role,
                "fields": [it.path for it in items],
            }
            if isinstance(_typed_read_set, dict):
                _goal_payload["read_version"] = _typed_read_set.get("read_version")
                _goal_payload["read_check_passed"] = _typed_read_set.get("check_passed")
            _external_input: Dict[str, Any] = {"write_check": _write_check}
            if isinstance(_typed_read_set, dict):
                _external_input["typed_read_set"] = _typed_read_set
            _exec_feedback = {
                "kind": "role_typed_write_applied",
                "role": _role,
                "written_paths": [it.path for it in items],
                "source": _src,
            }
            event = build_transition_event(
                operator_type=_op_type,
                source_agent=_src,
                changed_fields=[it.path for it in items],
                goal=_goal_payload,
                external_input=_external_input,
                execution_feedback=_exec_feedback,
                source_session_id=str(session_id) if session_id else "",
                logical_step_id=str(logical_step_id) if logical_step_id else None,
                transition_role="role_self_commit",
            )
            self._apply_and_track(event, patch)
            _saved = self.save()
            try:
                from scheduling.alns_channel import _strict_gate_enabled
                _strict = bool(_strict_gate_enabled())
            except Exception:
                _strict = False
            if _strict and _saved is False:
                _logger.warning(
                    "[P0-15][降级] commit_role_write 持久化失败，严格模式返回 False："
                    "role=%s, version=%s, session=%s",
                    _role, getattr(self._state, "version", None), session_id,
                )
                return False
            return True
        except Exception:
            _logger.error(
                "SharedStateManager.commit_role_write failed for role=%s: %s",
                role, traceback.format_exc(),
            )
            return False

    def _replay_pending_transition(self, max_retries: int = 3) -> bool:
        try:
            event = self._pending_replay_event
            patch = self._pending_replay_patch
            parent = self._pending_replay_parent
            if event is None or parent is None:
                return False
            if self._state.parent_version != parent:
                return False

            loader = getattr(self._persistence, "load_latest_snapshot", None)
            conditional = getattr(
                self._persistence, "save_snapshot_conditional", None
            )
            if loader is None or conditional is None:
                return False

            base = loader(self._state.state_id)
            if base is None:
                return False

            attempts = max(1, int(max_retries))
            for _attempt in range(attempts):
                expected_parent = base.version
                candidate = apply_transition(base, event, patch)
                if candidate.version == base.version:
                    self._state = candidate
                    self._last_saved_version = self._state.version
                    self._clear_pending_replay()
                    return True
                outcome = conditional(candidate, expected_parent)
                if outcome == "saved":
                    self._state = candidate
                    self._last_saved_version = self._state.version
                    self._clear_pending_replay()
                    return True
                if outcome == "version_conflict":
                    reloaded = loader(self._state.state_id)
                    if reloaded is None:
                        return False
                    base = reloaded
                    continue
                return False
            return False
        except Exception:
            _logger.error(
                "SharedStateManager._replay_pending_transition failed: %s",
                traceback.format_exc(),
            )
            return False

    def save(self) -> bool:
        if self._persistence is None:
            return False
        if self._state.version == self._last_saved_version:
            return True
        try:
            conditional = getattr(
                self._persistence, "save_snapshot_conditional", None
            )
            if conditional is not None:
                outcome = conditional(self._state, self._state.parent_version)
                if outcome == "saved":
                    self._last_saved_version = self._state.version
                    self._persist_failed = False
                    return True
                if outcome == "version_conflict":
                    if self._replay_pending_transition():
                        return True
                    self._resync_after_conflict()
                    return False
                self._persist_failed = True
                self._persist_failed_version = self._state.version
                return False
            ok = self._persistence.save_snapshot(self._state)
            if ok:
                self._last_saved_version = self._state.version
                self._persist_failed = False
            else:
                self._persist_failed = True
                self._persist_failed_version = self._state.version
                _logger.error(
                    "SharedStateManager.save: persistence returned False at "
                    "version=%s (memory/persistence fork); marked persist_failed.",
                    self._state.version,
                )
            return ok
        except Exception:
            self._persist_failed = True
            self._persist_failed_version = getattr(self._state, "version", -1)
            _logger.error(
                "SharedStateManager.save failed: %s",
                traceback.format_exc(),
            )
            return False

    def close(self) -> None:
        try:
            self.save()
        except Exception:
            _logger.error("SharedStateManager.close save failed: %s", traceback.format_exc())


    _GOAL_TEXT = {
        "farm": "farm_planning",
        "environment": "environment_check",
        "query": "knowledge_query",
        "decision": "spray_harvest_decision",
        "prompt_generation": "data_fitting",
        "alns": "alns_allocation",
        "machine_feedback": "machine_feedback",
        "daily_summary": "daily_summary",
        "date_evaluation": "date_evaluation",
        "planting_advice": "planting_advice_decision",
        "farming_decision": "farming_decision",
        "return_tasks": "return_tasks",
        "date_change": "date_change",
        "stage_change": "stage_change",
    }

    _INPUT_FIELDS = {
        "farm": ["farm_result", "operation_type"],
        "environment": ["environment_result", "corrected_data", "environment_data"],
        "query": ["query_report", "query_result"],
        "decision": ["spray_decision", "harvest_decision", "query_report"],
        "prompt_generation": ["fitted_harvest_data", "fitted_spray_data", "preventive_spray_result"],
        "alns": ["alns_result"],
        "machine_feedback": ["machine_feedback"],
        "daily_summary": ["work_history_list", "query_report"],
        "date_evaluation": ["current_date", "is_work_date"],
        "planting_advice": ["needs_preventive_spray", "needs_environment_check"],
        "farming_decision": ["is_work_scheduled", "alns_result"],
        "return_tasks": ["harvest_decision"],
    }
    _PRODUCED_OUTPUT_FIELDS = {
        "farm_result", "environment_result", "query_result", "query_report",
        "spray_decision", "harvest_decision", "fitted_harvest_data",
        "fitted_spray_data", "preventive_spray_result", "corrected_data",
        "alns_result",
    }

    _DEGRADE_BOOL_SIGNALS = {
        "planner_read_degraded": "planner read-check degraded (顶层管理目标未作为已校验目标提交)",
        "alns_channel_failed": "ALNS typed-channel request/result failed (分配走降级路径)",
    }

    def _build_execution_path(
        self, agent_name: str, master_state: Dict[str, Any]
    ) -> tuple:
        signals: List[str] = []
        reasons: Dict[str, Any] = {}
        try:
            for _sig, _desc in self._DEGRADE_BOOL_SIGNALS.items():
                if master_state.get(_sig):
                    signals.append(_sig)
                    _reason = master_state.get(f"{_sig}_reason")
                    reasons[_sig] = str(_reason) if _reason else _desc
            for _rk in ("query_result", "environment_result", "corrected_data"):
                _rv = master_state.get(_rk)
                if isinstance(_rv, dict) and _rv.get("data_source") == "fallback_data":
                    _tag = f"{_rk}.fallback_data"
                    signals.append(_tag)
                    reasons[_tag] = "external retrieval returned fallback_data (检索退回本地降级数据)"
        except Exception:
            _logger.debug(
                "SharedStateManager._build_execution_path failed: %s",
                traceback.format_exc(),
            )
            return "full", None
        if not signals:
            return "full", None
        return "degraded", {"signals": signals, "reasons": reasons}

    def _build_goal(self, agent_name: str, master_state: Dict[str, Any],
                    transition_context: Optional[Any] = None):
        base = self._GOAL_TEXT.get(agent_name, agent_name)
        op_type = master_state.get("operation_type") or ""
        if transition_context is None:
            return f"{base}@{op_type}" if op_type else base
        try:
            goal_dict = {
                "step_goal": base,
                "step_name": getattr(transition_context, "step_name", None),
                "step_description": getattr(transition_context, "step_description", None),
                "operation_type": getattr(transition_context, "operation_type", None) or op_type,
                "current_date": getattr(transition_context, "current_date", None)
                or master_state.get("current_date"),
                "original_goal_ref": getattr(transition_context, "original_goal_ref", None),
            }
            alns_ref = getattr(transition_context, "alns_state_version_ref", None)
            if alns_ref is None:
                alns_ref = self.last_alns_state_version
            if alns_ref is not None:
                goal_dict["alns_state_version_ref"] = alns_ref
            return goal_dict
        except Exception:
            return f"{base}@{op_type}" if op_type else base

    def _build_input_summary(self, agent_name: str, master_state: Dict[str, Any],
                             transition_context: Optional[Any] = None) -> Optional[Dict[str, Any]]:
        input_fields = self._INPUT_FIELDS.get(agent_name, [])
        present = {
            f: master_state.get(f)
            for f in input_fields
            if master_state.get(f) not in (None, "", {}, [])
        }
        _field_roles = {
            k: ("produced_output" if k in self._PRODUCED_OUTPUT_FIELDS else "pre_step_input")
            for k in present.keys()
        }
        _pre_step_keys = [k for k, r in _field_roles.items() if r == "pre_step_input"]
        _produced_keys = [k for k, r in _field_roles.items() if r == "produced_output"]
        try:
            values = {
                k: summarize_existing_value(present[k]) for k in _pre_step_keys
            }
        except Exception:
            values = {k: None for k in _pre_step_keys}
        summary = {
            "step": self._GOAL_TEXT.get(agent_name, agent_name),
            "input_fields": list(_pre_step_keys),
            "input_values": values,
            "field_roles": _field_roles,
            "pre_step_inputs": _pre_step_keys,
            "produced_outputs": _produced_keys,
            "current_date": master_state.get("current_date"),
            "operation_stage": self._state.operation_stage,
        }
        if transition_context is not None:
            try:
                _desc = getattr(transition_context, "step_description", None)
                if _desc:
                    summary["step_description"] = _desc
            except Exception:
                pass
            try:
                _adm = getattr(transition_context, "admissibility_snapshot", None)
                if _adm:
                    summary["admissibility_snapshot"] = summarize_existing_value(_adm)
            except Exception:
                pass
        try:
            from shared_state.agent_interface import READ_SET_TRACE_KEY
            _rs_trace = master_state.get(READ_SET_TRACE_KEY)
            if isinstance(_rs_trace, list) and _rs_trace:
                _role_alias = {"alns": "farming_decision"}.get(agent_name, agent_name)
                _matched = None
                for _rs in reversed(_rs_trace):
                    if isinstance(_rs, dict) and str(_rs.get("role")) in (agent_name, _role_alias):
                        _matched = _rs
                        break
                if isinstance(_matched, dict):
                    _typed_values = _matched.get("values")
                    if not isinstance(_typed_values, dict):
                        _typed_values = _matched.get("consumable")
                    summary["typed_read_set"] = {
                        "role": _matched.get("role"),
                        "read_version": _matched.get("read_version"),
                        "check_passed": _matched.get("check_passed"),
                        "read_fields": _matched.get("read_fields")
                        or list((_typed_values or {}).keys()),
                        "typed_values": _typed_values or {},
                        "low_reliability_fields": _matched.get("low_reliability_fields"),
                        "missing_dependencies": _matched.get("missing_dependencies"),
                    }
                else:
                    summary["typed_read_set"] = {
                        "role": agent_name,
                        "typed_read_set_missing": True,
                    }
        except Exception:
            pass
        if not _pre_step_keys and len(summary) <= 8:
            return None
        return summary

    def _build_produced_output_summary(
        self, agent_name: str, master_state: Dict[str, Any],
        transition_context: Optional[Any] = None,
    ) -> Optional[Dict[str, Any]]:
        produced: Dict[str, Any] = {}
        try:
            input_fields = self._INPUT_FIELDS.get(agent_name, [])
            _produced_present = {
                f: master_state.get(f)
                for f in input_fields
                if f in self._PRODUCED_OUTPUT_FIELDS
                and master_state.get(f) not in (None, "", {}, [])
            }
            if _produced_present:
                try:
                    produced_values = {
                        k: summarize_existing_value(v)
                        for k, v in _produced_present.items()
                    }
                except Exception:
                    produced_values = {k: None for k in _produced_present}
                produced["produced_output_fields"] = list(_produced_present.keys())
                produced["produced_values"] = produced_values
        except Exception:
            pass
        if transition_context is not None and agent_name not in ("alns", "machine_feedback"):
            try:
                _sout = getattr(transition_context, "step_result", None)
                if _sout not in (None, "", {}, []):
                    produced["step_output"] = summarize_existing_value(_sout)
            except Exception:
                pass
        if not produced:
            return None
        produced["step"] = self._GOAL_TEXT.get(agent_name, agent_name)
        return produced

    def _build_feedback_summary(self, agent_name: str, master_state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if agent_name == "alns":
            alns_result = master_state.get("alns_result") or {}
            if not isinstance(alns_result, dict) or not alns_result:
                return None
            assignments = _iter_alns_assignments(alns_result)
            return {
                "step": "alns_allocation",
                "task_count": len(assignments),
                "plot_ids": sorted({str(a.get("plot_id")) for a in assignments
                                    if a.get("plot_id") is not None}),
                "allocation": summarize_existing_value(alns_result),
                "allocation_full": safe_json_value(assignments),
            }
        if agent_name == "machine_feedback":
            fb = master_state.get("machine_feedback") or {}
            if not isinstance(fb, dict) or not fb:
                return None
            return {
                "step": "machine_feedback",
                "machine_id": fb.get("machine_id"),
            }
        return None

    def _build_context_result_o(
        self,
        agent_name: str,
        transition_context: Optional[Any],
    ) -> Optional[Dict[str, Any]]:
        if transition_context is None:
            return None
        if agent_name not in ("alns", "machine_feedback"):
            return None
        try:
            _sres = getattr(transition_context, "step_result", None)
            if _sres in (None, "", {}, []):
                return None
            return {
                "step": self._GOAL_TEXT.get(agent_name, agent_name),
                "step_result": summarize_existing_value(_sres),
            }
        except Exception:
            _logger.debug(
                "SharedStateManager._build_context_result_o failed: %s",
                traceback.format_exc(),
            )
            return None

    @staticmethod
    def _merge_o(
        primary: Optional[Dict[str, Any]],
        secondary: Optional[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        try:
            if not primary:
                return secondary
            if not secondary:
                return primary
            merged = dict(secondary)
            merged.update(primary)
            return merged
        except Exception:
            return primary or secondary

    def _do_sync(self, agent_name: str, master_state: Dict[str, Any],
                 transition_context: Optional[Any] = None) -> None:
        session_id = master_state.get("current_session_id")
        if session_id is None:
            session_id = self.runtime_session_id
        session_id = str(session_id) if session_id is not None else ""

        _logical_step_id = None
        try:
            if transition_context is not None:
                _logical_step_id = getattr(transition_context, "logical_step_id", None)
        except Exception:
            _logical_step_id = None
        _lsid = str(_logical_step_id) if _logical_step_id else None

        if agent_name == "farm":
            farm_result = master_state.get("farm_result", {})
            adapter_patch = apply_farm_result(farm_result)
            op_patch = update_action_state({
                "work_status": master_state.get("work_status"),
                "operation_type": master_state.get("operation_type"),
                "is_work_date": master_state.get("is_work_date"),
                "can_proceed_farming": master_state.get("can_proceed_farming"),
            })
            merged = _merge_patches(adapter_patch, op_patch)

        elif agent_name == "environment":
            env_result = master_state.get("environment_result", {})
            corrected = master_state.get("corrected_data", {})
            adapter_patch = apply_environment_result(env_result, corrected)
            observations = master_state.get("field_observations")
            if observations:
                adapter_patch.items.append(StatePatchItem("L.environment_config", observations, True,
                    source="plot_environment_options", reliability_flag="observed",
                    dependency_tags=["plot_measurements"], update_trigger="new_observation"))
            op_patch = update_evidence_state({
                "weather_data": env_result.get("weather_data") if isinstance(env_result, dict) else None,
                "detection_result": env_result.get("detection_result") if isinstance(env_result, dict) else None,
                "anomaly_records": env_result.get("anomaly_records") if isinstance(env_result, dict) else None,
            })
            merged = _merge_patches(adapter_patch, op_patch)

        elif agent_name == "query":
            query_report = master_state.get("query_report", "")
            query_result = master_state.get("query_result") or {}
            merged = apply_query_result(query_report, query_result)

        elif agent_name == "decision":
            spray = master_state.get("spray_decision", {})
            harvest = master_state.get("harvest_decision", {})
            adapter_patch = apply_decision_result(spray, harvest)
            op_patch = update_action_state({
                "work_status": master_state.get("work_status"),
                "is_work_date": master_state.get("is_work_date"),
                "can_proceed_farming": master_state.get("can_proceed_farming"),
            })
            merged = _merge_patches(adapter_patch, op_patch)

        elif agent_name == "prompt_generation":
            merged = apply_prompt_generation_result(master_state.get("fitted_harvest_data"),
                master_state.get("fitted_spray_data"), master_state.get("field_observations"))

        elif agent_name == "alns":
            self.record_alns_result(master_state.get("alns_result") or {}, session_id)
            return

        elif agent_name == "machine_feedback":
            merged = self._build_machine_feedback_patch(master_state.get("machine_feedback", {}), session_id)

        elif agent_name == "daily_summary":
            action_patch = update_action_state({
                "work_status": master_state.get("work_status"),
                "operation_type": master_state.get("operation_type"),
                "is_work_date": master_state.get("is_work_date"),
                "can_proceed_farming": master_state.get("can_proceed_farming"),
            })
            exec_patch = update_execution_state({
                "work_history_list": master_state.get("work_history_list"),
                "session_id": session_id,
            })
            merged = _merge_patches(action_patch, exec_patch)

        elif agent_name in (
            "date_evaluation", "planting_advice", "farming_decision",
            "return_tasks", "date_change", "stage_change",
            "task_complete", "task_defer", "task_cancel", "task_wait",
        ):
            op_patch = update_action_state({
                "work_status": master_state.get("work_status"),
                "operation_type": master_state.get("operation_type"),
                "is_work_date": master_state.get("is_work_date"),
                "can_proceed_farming": master_state.get("can_proceed_farming"),
                "admissibility": master_state.get("admissibility_snapshot"),
                "admissibility_result": master_state.get("admissibility_result"),
                "admissibility_reason": master_state.get("admissibility_reason"),
            })
            merged = op_patch

            _new_stage = None
            _new_date = None

            if agent_name in ("stage_change", "return_tasks"):
                op_type = master_state.get("operation_type", "")
                _derived = derive_operation_stage(op_type, self._state.operation_stage)
                if _derived != self._state.operation_stage:
                    _new_stage = _derived

            if agent_name in ("date_change", "date_evaluation"):
                _cand = master_state.get("current_date")
                if _cand and _cand != self._state.current_date:
                    _new_date = _cand

        else:
            op_patch = update_action_state({
                "work_status": master_state.get("work_status"),
                "operation_type": master_state.get("operation_type"),
                "is_work_date": master_state.get("is_work_date"),
                "can_proceed_farming": master_state.get("can_proceed_farming"),
                "admissibility": master_state.get("admissibility_snapshot"),
                "admissibility_result": master_state.get("admissibility_result"),
                "admissibility_reason": master_state.get("admissibility_reason"),
            })
            merged = op_patch
            _new_stage = None
            _new_date = None
            _cand = master_state.get("current_date")
            if _cand and _cand != self._state.current_date:
                _new_date = _cand

        if merged is None or not merged.items:
            _md = self._build_step_metadata_changes(
                locals().get("_new_date"),
                locals().get("_new_stage"),
                session_id,
            )
            _business_steps = {
                "farm", "environment", "query", "decision", "prompt_generation",
                "alns", "farming_decision", "daily_summary", "date_evaluation",
                "planting_advice",
            }
            if not _md and str(agent_name) in _business_steps:
                _md = {
                    "step_completion": {
                        "step": str(agent_name),
                        "completed": True,
                        "session_id": session_id or "",
                    }
                }
            if _md:
                _exec_path, _degradation = self._build_execution_path(agent_name, master_state)
                event = build_transition_event(
                    operator_type="action",
                    source_agent=agent_name,
                    goal=self._build_goal(agent_name, master_state, transition_context),
                    source_session_id=session_id,
                    metadata_changes=_md,
                    execution_path=_exec_path,
                    degradation=_degradation,
                    logical_step_id=_lsid,
                    transition_role="canonical",
                )
                if not self._commit_snapshot(event, None):
                    raise RuntimeError("Step metadata could not be committed")
            return

        op_type_map = {
            "evidence_update": "evidence",
            "action_update": "action",
            "execution_update": "execution",
        }
        op_type = op_type_map.get(merged.update_type, "action")

        external_input = self._build_input_summary(agent_name, master_state, transition_context)
        execution_feedback = None
        if op_type == "execution":
            execution_feedback = self._build_feedback_summary(agent_name, master_state)
        _context_o = self._build_context_result_o(agent_name, transition_context)
        if _context_o is not None:
            execution_feedback = self._merge_o(execution_feedback, _context_o)
        _produced_o = self._build_produced_output_summary(
            agent_name, master_state, transition_context
        )
        if _produced_o is not None:
            if agent_name not in ("alns", "machine_feedback"):
                pass
            else:
                execution_feedback = self._merge_o(execution_feedback, _produced_o)

        metadata_changes = self._build_step_metadata_changes(
            locals().get("_new_date"),
            locals().get("_new_stage"),
            session_id,
        )

        _exec_path, _degradation = self._build_execution_path(agent_name, master_state)

        event = build_transition_event(
            operator_type=op_type,
            source_agent=agent_name,
            goal=self._build_goal(agent_name, master_state, transition_context),
            external_input=external_input,
            execution_feedback=execution_feedback,
            source_session_id=session_id,
            metadata_changes=metadata_changes,
            execution_path=_exec_path,
            degradation=_degradation,
            logical_step_id=_lsid,
            transition_role="canonical",
        )
        from shared_state.agent_interface import READ_SET_TRACE_KEY, WRITE_SET_TRACE_KEY
        for key, field in ((READ_SET_TRACE_KEY, "read_set_trace"), (WRITE_SET_TRACE_KEY, "write_set_trace")):
            entries = master_state.get(key)
            if isinstance(entries, list) and entries:
                previous = self._state.H.raw.get(field, [])
                merged.items.append(StatePatchItem(
                    "H.raw." + field, list(previous) + entries, True, source="manager.sync/" + field,
                    reliability_flag="normal", dependency_tags=[agent_name], update_trigger="audit_trace"))
        from shared_state.transitions import WRITE_DOMAINS
        if any(item.path.split(".")[0] not in WRITE_DOMAINS[op_type] for item in merged.items):
            event.operator_type = "composite"
        if not self._commit_snapshot(event, merged):
            raise RuntimeError("Canonical transition failed or its parent version changed")
        master_state.pop(READ_SET_TRACE_KEY, None)
        master_state.pop(WRITE_SET_TRACE_KEY, None)


_active_managers: Dict[str, "SharedStateManager"] = {}

_current_manager: Optional["SharedStateManager"] = None


def register_manager(session_id: str, manager: SharedStateManager) -> None:
    _active_managers[str(session_id)] = manager
    try:
        aliases = getattr(manager, "_session_aliases", None)
        if aliases is not None:
            aliases.add(str(session_id))
    except Exception:
        pass


def get_manager(session_id: str) -> Optional[SharedStateManager]:
    return _active_managers.get(str(session_id))


def deregister_manager(session_id: str) -> None:
    _active_managers.pop(str(session_id), None)


def deregister_all_aliases(manager: SharedStateManager) -> None:
    try:
        aliases = getattr(manager, "_session_aliases", None)
        if aliases:
            for alias in list(aliases):
                if _active_managers.get(alias) is manager:
                    _active_managers.pop(alias, None)
            aliases.clear()
    except Exception:
        pass
    try:
        for key in [k for k, v in _active_managers.items() if v is manager]:
            _active_managers.pop(key, None)
    except Exception:
        pass


def set_current_manager(manager: Optional[SharedStateManager]) -> None:
    global _current_manager
    _current_manager = manager


def get_current_manager() -> Optional[SharedStateManager]:
    return _current_manager


def clear_current_manager() -> None:
    global _current_manager
    _current_manager = None
