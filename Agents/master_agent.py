from Agents.replay import action_dependencies, exclusive_end, plot_detections, replay_cutoff
from langchain_core.prompts import PromptTemplate
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import START, END
from typing_extensions import TypedDict
from typing import List, Annotated, Optional, Any, Dict, Tuple
from langgraph.graph import StateGraph
from pydantic import BaseModel, Field
from datetime import datetime
import operator
import json
import re
import subprocess
import os
import time
import importlib
import traceback
from farm_inputs.llm_config import get_llm, get_crop_type
import sys
from shared_state.state_file_utils import read_json_dict, write_json_dict

def _system_time():
    return datetime.now()


def _planning_time(state):
    """Use the assessment day for dated operations and wall time for a live round."""
    day = state.get("current_date")
    now = _system_time()
    if not day or now.date().isoformat() == day:
        return now
    return datetime.strptime(day, "%Y-%m-%d")


def _get_ss_manager(state):
    try:
        from shared_state.manager import get_manager, get_current_manager
        session_key = str(state.get('current_session_id', 0))
        expected_ss_id = state.get('shared_state_id') or None

        mgr = get_manager(session_key)
        if mgr is None:
            mgr = get_current_manager()
        if mgr is None:
            return None

        if expected_ss_id:
            try:
                if not mgr.matches_context(shared_state_id=expected_ss_id):
                    return None
            except Exception:
                return None
        return mgr
    except Exception:
        return None

def _typed_read_before_invoke(state, role, agent_input):
    try:
        _strict = True
        try:
            from scheduling.alns_channel import _strict_gate_enabled as _sge
            _strict = bool(_sge())
        except Exception:
            _strict = True

        mgr = _get_ss_manager(state)
        if mgr is None:
            try:
                if isinstance(state, dict):
                    state["typed_read_check_strict"] = bool(_strict)
                    state["typed_read_check_passed"] = (not _strict)
                    if _strict:
                        state["typed_read_check_reason"] = "shared_state_manager_unavailable"
            except Exception:
                pass
            return agent_input
        from shared_state.agent_interface import read_and_attach
        expected_parent = None
        try:
            if mgr is not None:
                try:
                    _mgr_ver = mgr.version
                    if isinstance(_mgr_ver, int) and _mgr_ver >= 0:
                        state["shared_state_version"] = _mgr_ver
                except Exception:
                    pass
            v = state.get("shared_state_version")
            if isinstance(v, int):
                expected_parent = v
        except Exception:
            expected_parent = None

        _strict = True
        try:
            from scheduling.alns_channel import _strict_gate_enabled as _sge
            _strict = bool(_sge())
        except Exception:
            _strict = True
        agent_input, _rs = read_and_attach(
            mgr, role, agent_input, state=state,
            expected_parent_version=expected_parent,
            strict_check=_strict,
        )
        try:
            if isinstance(state, dict):
                _passed = True
                if _strict:
                    _passed = bool(getattr(_rs, "check_passed", True))
                state["typed_read_check_passed"] = _passed
                state["typed_read_check_strict"] = bool(_strict)
                if not _passed:
                    _notes = list(getattr(_rs, "notes", []) or [])
                    state["typed_read_check_reason"] = (
                        "; ".join(str(n) for n in _notes) or "typed read-check failed"
                    )
        except Exception:
            pass
        return agent_input
    except Exception:
        return agent_input


def _typed_read_strict_block(state, role):
    try:
        if not isinstance(state, dict):
            return None
        if state.get("typed_read_check_strict") and not state.get(
            "typed_read_check_passed", True
        ):
            return state.get("typed_read_check_reason", "typed read-check failed")
        return None
    except Exception:
        return None


def _clear_admissibility_snapshot(state):
    try:
        state["admissibility_snapshot"] = {}
        state["admissibility_result"] = None
        state["admissibility_reason"] = ""
        state["admissibility_gamma"] = None
        state["round_action_set"] = None
    except Exception:
        pass


def _collect_admissibility_snapshot(
    state,
    action_id,
    existing_allowed,
    existing_decision=None,
    decision_source=None,
    reasons=None,
    source_fields=None,
    resource_allowed=None,
    machine_allowed=None,
    dependency_allowed=None,
    timing_allowed=None,
    date_allowed=None,
    environment_allowed=None,
    strict_admission=False,
):
    try:
        from shared_state.admissibility import evaluate_admissibility

        if date_allowed is None:
            date_allowed = state.get("is_work_date")
        if environment_allowed is None:
            environment_allowed = state.get("can_proceed_farming")

        result = evaluate_admissibility(
            action_id=action_id or "",
            existing_allowed=existing_allowed,
            existing_decision=existing_decision if existing_decision is not None
            else state.get("work_status"),
            date_allowed=date_allowed if isinstance(date_allowed, bool) else None,
            environment_allowed=environment_allowed if isinstance(environment_allowed, bool) else None,
            resource_allowed=resource_allowed if isinstance(resource_allowed, bool) else None,
            machine_allowed=machine_allowed if isinstance(machine_allowed, bool) else None,
            dependency_allowed=dependency_allowed if isinstance(dependency_allowed, bool) else None,
            timing_allowed=timing_allowed if isinstance(timing_allowed, bool) else None,
            reasons=reasons,
            source_fields=source_fields,
            decision_source=decision_source or action_id,
            strict_admission=strict_admission,
        )
        snapshot = result.to_dict()
        state["admissibility_snapshot"] = snapshot
        state["admissibility_reason"] = "; ".join(result.reasons) if result.reasons else (
            "; ".join(reasons) if reasons else ""
        )
        state["admissibility_gamma"] = result.gamma
        if result.gamma == 1:
            state["admissibility_result"] = True
        elif result.gamma == 0:
            state["admissibility_result"] = False
        else:
            state["admissibility_result"] = None
        return snapshot
    except Exception:
        return None


def _bind_ss_session(state, new_session_id):
    try:
        from shared_state.manager import get_current_manager
        mgr = get_current_manager()
        if mgr is None:
            return
        mgr.bind_runtime_context(
            session_id=str(new_session_id),
            shared_state_id=state.get('shared_state_id') or None,
        )
    except Exception:
        pass


def _alns_channel_dir():
    try:
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        channel_dir = os.path.join(project_root, "shared_state_alns_channel")
        os.makedirs(channel_dir, exist_ok=True)
        return channel_dir
    except Exception:
        return None


def _log_alns_channel_event(event_type, session_id, operation_type, reason=None, extra=None):
    try:
        channel_dir = _alns_channel_dir()
        if channel_dir is None:
            return
        entry = {
            "schema": "alns_channel_event/v1",
            "ts": datetime.now().isoformat(),
            "event": str(event_type) if event_type is not None else None,
            "session_id": str(session_id) if session_id is not None else None,
            "operation_type": operation_type,
            "reason": str(reason) if reason is not None else None,
        }
        if isinstance(extra, dict):
            for _k, _v in extra.items():
                if _k not in entry:
                    try:
                        json.dumps(_v)
                        entry[_k] = _v
                    except Exception:
                        entry[_k] = str(_v)
        log_path = os.path.join(channel_dir, "alns_channel_events.log")
        with open(log_path, "a", encoding="utf-8") as _f:
            _f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        return


def _write_alns_request(state, session_id, operation_type):
    try:
        channel_dir = _alns_channel_dir()
        if channel_dir is None:
            _log_alns_channel_event(
                "request_skip", session_id, operation_type,
                reason="channel_dir unavailable",
            )
            return None, None

        from shared_state.admissibility import collect_existing_alns_constraints

        state_id = state.get("shared_state_id") or ""
        state_version = None
        gamma = None
        action_id = None
        _shared_state_obj = None
        try:
            mgr = _get_ss_manager(state)
            if mgr is not None:
                mgr.reload_latest_snapshot()
                state_id = state_id or mgr.shared_state.state_id
                try:
                    state_version = mgr.version
                except Exception:
                    state_version = None
                gamma = getattr(mgr, "pending_gamma", None)
                action_id = getattr(mgr, "pending_gamma_action_id", None)
                try:
                    _shared_state_obj = mgr.shared_state
                except Exception:
                    _shared_state_obj = None
        except Exception:
            pass

        constraints = collect_existing_alns_constraints(
            state, operation_type, shared_state=_shared_state_obj
        )

        if (_shared_state_obj is None or _shared_state_obj.state_id != state_id
                or _shared_state_obj.current_date != state.get("current_date")
                or state.get("shared_state_version", state_version) != state_version):
            return None, None
        from shared_state.executability import assess, resources_permitted, timestamp
        judgments = assess(_shared_state_obj).judgments
        candidates = _shared_state_obj.A.raw.get("candidates", {})
        for action in constraints["action_set"] or ():
            key = f"{action['plot_id']}:{action['task_type']}"
            if not judgments.get(key, {}).get("adm"):
                return None, None
            for field in ("predecessors", "window_start", "window_end", "due", "field_values", "target_disease",
                          "plot_detection"):
                if field in candidates[key]:
                    action[field] = candidates[key][field]
        constraints["resources_permitted"] = resources_permitted(
            _shared_state_obj, timestamp(_shared_state_obj.current_date))
        request = {
            "schema": "alns_request/v1",
            "session_id": str(session_id) if session_id is not None else None,
            "shared_state_id": str(state_id) if state_id else None,
            "state_version": state_version,
            "gamma": gamma,
            "action_id": action_id,
            "operation_type": operation_type,
            "current_date": state.get("current_date"),
            "constraints": constraints,
            "strict_gate": True,
        }

        request_path = os.path.join(channel_dir, f"alns_request_{session_id}.json")
        result_path = os.path.join(channel_dir, f"alns_result_{session_id}.json")

        tmp_path = request_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(request, f, ensure_ascii=False)
        os.replace(tmp_path, request_path)
        state["round_action_set"] = constraints["action_set"]

        try:
            if os.path.isfile(result_path):
                os.remove(result_path)
        except Exception:
            pass

        return request_path, result_path
    except Exception as _alns_req_err:
        _log_alns_channel_event(
            "request_error", session_id, operation_type,
            reason=str(_alns_req_err),
        )
        return None, None


def _read_alns_result(state, session_id, result_path, operation_type):
    try:
        if not result_path or not os.path.isfile(result_path):
            return
        with open(result_path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if not isinstance(payload, dict):
            _log_alns_channel_event(
                "result_skip", session_id, operation_type,
                reason="payload not a dict",
            )
            return

        _sid = payload.get("session_id")
        if str(_sid) != str(session_id):
            _log_alns_channel_event(
                "result_skip", session_id, operation_type,
                reason=f"session mismatch: result={_sid}",
            )
            return

        _op = payload.get("operation_type")
        if _op != operation_type:
            _log_alns_channel_event(
                "result_skip", session_id, operation_type,
                reason=f"operation_type mismatch: result={_op}",
            )
            return

        if payload.get("gamma") not in (1, "1", True):
            _log_alns_channel_event(
                "result_skip", session_id, operation_type,
                reason=f"gamma not open: {payload.get('gamma')}",
            )
            return

        _success = payload.get("success")
        if _success is not True:
            _log_alns_channel_event(
                "result_skip", session_id, operation_type,
                reason="entry reported success=False",
            )
            return

        allocation = payload.get("allocation_result")
        if not isinstance(allocation, dict):
            _log_alns_channel_event(
                "result_skip", session_id, operation_type,
                reason="empty/invalid allocation_result",
            )
            return

        mgr = _get_ss_manager(state)
        if mgr is None:
            _log_alns_channel_event(
                "result_skip", session_id, operation_type,
                reason="no shared-state manager",
            )
            return

        mgr.reload_latest_snapshot()
        if (payload.get("schema") != "alns_result/v1" or payload.get("shared_state_id") != mgr.shared_state.state_id
                or type(payload.get("state_version")) is not int or payload["state_version"] != mgr.version):
            _log_alns_channel_event("result_skip", session_id, operation_type, reason="stale ALNS snapshot")
            return

        _res_action = payload.get("action_id")
        _pending_action = getattr(mgr, "pending_gamma_action_id", None)
        if mgr.pending_gamma != 1 or not _pending_action or _res_action != _pending_action:
            _log_alns_channel_event(
                "result_skip", session_id, operation_type,
                reason=f"action_id mismatch: result={_res_action} pending={_pending_action}",
            )
            return

        from scheduling.resource_constraints import action_set_allows
        accepted = state.get("round_action_set") or []
        echoed = payload.get("action_set")
        if not accepted or echoed != accepted or any(
            not isinstance(tasks, dict) or any(not action_set_allows(accepted, plot, task, strict=True)
                                              for task in tasks)
            for plot, tasks in allocation.items()
        ):
            _log_alns_channel_event("result_skip", session_id, operation_type, reason="action set mismatch")
            return

        _goal = payload.get("goal") or f"alns_allocation@{operation_type}"
        _alns_applied = mgr.record_alns_result(
            allocation,
            session_id=str(session_id) if session_id is not None else None,
            current_goal=_goal, horizon_fields=payload.get("horizon_fields"),
            expected_version=payload["state_version"],
        )
        if _alns_applied:
            state["shared_state_version"] = mgr.version
            try:
                if isinstance(state, dict):
                    state['alns_allocation_applied'] = bool(allocation)
            except Exception:
                pass
            try:
                mgr.clear_pending_gamma()
            except Exception:
                pass
        else:
            try:
                if isinstance(state, dict):
                    state['alns_channel_failed'] = True
            except Exception:
                pass
            _log_alns_channel_event(
                "result_skip", session_id, operation_type,
                reason=(
                    "record_alns_result returned False: allocation produced but "
                    "not committed to versioned shared state (persist failure / "
                    "fork guard rejection / exception)"
                ),
            )
    except Exception as _alns_res_err:
        _log_alns_channel_event(
            "result_error", session_id, operation_type,
            reason=str(_alns_res_err),
        )
        return


def _bypass_sync(state, agent_name, step_name=None, step_description=None, step_result=None, pre_step_snapshot=None):
    try:
        mgr = _get_ss_manager(state)
        if mgr is None:
            return
        transition_context = None
        try:
            from shared_state.models import TransitionContext
            _alns_ref = getattr(mgr, "last_alns_state_version", None)
            _goal_ref = None
            try:
                from scheduling.alns_channel import _strict_gate_enabled as _gsge
                if bool(_gsge()):
                    _mgr_ref = state.get("management_goal_ref")
                    if _mgr_ref:
                        _goal_ref = str(_mgr_ref)
            except Exception:
                _goal_ref = None
            _logical_step_id = None
            try:
                from scheduling.alns_channel import _strict_gate_enabled as _lsge
                if bool(_lsge()):
                    import uuid as _uuid
                    _sid_part = (
                        str(state.get("current_session_id"))
                        if state.get("current_session_id") is not None else "nosess"
                    )
                    _ver_part = state.get("shared_state_version")
                    _logical_step_id = (
                        f"lstep-{_sid_part}-{agent_name}-{_ver_part}-{_uuid.uuid4().hex[:8]}"
                    )
            except Exception:
                _logical_step_id = None
            transition_context = TransitionContext(
                step_name=step_name,
                step_description=step_description,
                step_result=step_result,
                operation_type=state.get("operation_type"),
                current_date=state.get("current_date"),
                source_session_id=(
                    str(state.get("current_session_id"))
                    if state.get("current_session_id") is not None else None
                ),
                shared_state_id=state.get("shared_state_id") or None,
                alns_state_version_ref=_alns_ref,
                admissibility_snapshot=state.get("admissibility_snapshot"),
                original_goal_ref=_goal_ref,
                logical_step_id=_logical_step_id,
            )
        except Exception:
            transition_context = None
        try:
            _write_role_map = {
                "farm": "farm",
                "environment": "environment",
                "query": "query",
                "decision": "decision",
                "prompt_generation": "prompt_generation",
                "alns": "farming_decision",
                "farming_decision": "farming_decision",
            }
            _wrole = _write_role_map.get(str(agent_name))
            if _wrole is not None:
                from shared_state.agent_interface import validate_and_record_write
                _wstrict = True
                try:
                    from scheduling.alns_channel import _strict_gate_enabled as _wsge
                    _wstrict = bool(_wsge())
                except Exception:
                    _wstrict = True
                _wexpected = None
                try:
                    _wv = state.get("shared_state_version")
                    if isinstance(_wv, int):
                        _wexpected = _wv
                except Exception:
                    _wexpected = None
                _wset = validate_and_record_write(
                    mgr, _wrole, state, state=state,
                    expected_parent_version=_wexpected,
                    strict_check=_wstrict,
                    pre_step_snapshot=pre_step_snapshot,
                )
                if _wstrict and _wset is not None and not getattr(
                    _wset, "check_passed", True
                ):
                    _wreason = "; ".join(
                        str(n) for n in (getattr(_wset, "notes", []) or [])
                    ) or "typed write-check failed"
                    _log_alns_channel_event(
                        "write_check_block",
                        state.get("current_session_id"),
                        str(agent_name),
                        reason=_wreason,
                    )
                    try:
                        if isinstance(state, dict):
                            state["typed_write_check_passed"] = False
                            state["typed_write_check_reason"] = _wreason
                    except Exception:
                        pass
                    return
        except Exception:
            _wcrash_strict = True
            try:
                from scheduling.alns_channel import _strict_gate_enabled as _wcsge
                _wcrash_strict = bool(_wcsge())
            except Exception:
                _wcrash_strict = True
            if _wcrash_strict:
                try:
                    if isinstance(state, dict):
                        state["typed_write_check_passed"] = False
                        state["typed_write_check_reason"] = (
                            "typed write-check crashed: "
                            + traceback.format_exc().splitlines()[-1]
                        )
                    _log_alns_channel_event(
                        "write_check_crash_block",
                        state.get("current_session_id") if isinstance(state, dict) else None,
                        str(agent_name),
                        reason="write-check raised; fail-closed in strict mode",
                    )
                except Exception:
                    pass
                return

        # Publish the validated adapter output once, including its evidence metadata.
        if not mgr.sync(agent_name, state, transition_context):
            state["typed_write_check_passed"] = False
            state["typed_write_check_reason"] = "state transition failed"
            return
        state["typed_write_check_passed"] = True
        state['shared_state'] = mgr.shared_state.to_dict()
        state['shared_state_version'] = mgr.version
        try:
            state['shared_state_id'] = mgr.shared_state.state_id
        except Exception:
            pass
    except Exception:
        pass


MASTER_AGENT_DIR = os.path.dirname(os.path.abspath(__file__))
MASTER_AGENT_STATE_FILE = os.path.join(MASTER_AGENT_DIR, "master_agent_state.json")


class MasterPlanStep(BaseModel):
    step: str = Field(description="Step name as an English identifier")
    description: str = Field(description="Detailed step description used as the executor task instruction")

class MasterPlan(BaseModel):
    operation_type: str = Field(description="Operation type: tillage/seeding, field management, or harvest")
    input_date: str = Field(description="User-provided date in YYYY-MM-DD format")
    plan_operation_type: str = Field(description="Planned operation type: tillage/seeding, field management, or harvest")
    steps: List[MasterPlanStep] = Field(description="Ordered list of execution steps")

class MasterReplannerDecision(BaseModel):
    action: str = Field(
        description="Decision type: 'continue' keeps executing remaining steps; 'finish' marks the task complete"
    )
    remaining_steps: List[MasterPlanStep] = Field(
        default_factory=list,
        description="Remaining steps when action='continue'; unnecessary steps may be omitted"
    )
    response: str = Field(
        default="",
        description="Final user-facing summary report when action='finish'"
    )

from Agents.farm_agent import create_farm_agent
from Agents.environment_agent import create_environment_agent
from Agents.query_agent import create_query_agent
from Agents.decision_agent import create_decision_agent
from Agents.prompt_generation_agent import create_prompt_generation_agent
from farm_inputs.farm_resources_config import (
    ZD_OPERATION_CONFIG,
    MACHINE_CAPACITY_CONFIG,
    get_plot_count,
    set_plot_fertilizer_rates,
    get_environment_options,
    update_machine_field,
)


def adjust_spray_params_by_wind_speed(wind_speed):
    BASE_WIND_SPEED = 1.0
    BASE_WRJ_RATE = 1.2
    BASE_WRJ_ALTITUDE = 3
    BASE_ZB_RATE = 1.2

    RATE_INCREASE_PER_WIND = 0.15
    ALTITUDE_DECREASE_PER_WIND = 0.3

    wind_diff = wind_speed - BASE_WIND_SPEED

    wrj_rate = BASE_WRJ_RATE * (1 + RATE_INCREASE_PER_WIND * wind_diff)
    wrj_altitude = max(1.5, BASE_WRJ_ALTITUDE - ALTITUDE_DECREASE_PER_WIND * wind_diff)
    zb_rate = BASE_ZB_RATE * (1 + RATE_INCREASE_PER_WIND * wind_diff)

    wrj_rate = max(0.8, min(2.5, wrj_rate))
    wrj_altitude = max(1.5, min(5.0, wrj_altitude))
    zb_rate = max(0.8, min(2.5, zb_rate))

    return {
        'wrj_pesticide_rate': round(wrj_rate, 2),
        'wrj_flight_altitude': round(wrj_altitude, 1),
        'zb_pesticide_rate': round(zb_rate, 2)
    }

def adjust_fertilizer_rates_by_npk(nitrogen, phosphorus, potassium):
    STANDARD_N = 0.15
    STANDARD_P = 0.2
    STANDARD_K = 0.4

    BASE_N_RATE = 12
    BASE_P_RATE = 6
    BASE_K_RATE = 20

    ADJUSTMENT_FACTOR = 0.8

    n_rate = BASE_N_RATE * (1 + ADJUSTMENT_FACTOR * (STANDARD_N - nitrogen) / STANDARD_N)
    p_rate = BASE_P_RATE * (1 + ADJUSTMENT_FACTOR * (STANDARD_P - phosphorus) / STANDARD_P)
    k_rate = BASE_K_RATE * (1 + ADJUSTMENT_FACTOR * (STANDARD_K - potassium) / STANDARD_K)

    n_rate = max(6, min(20, n_rate))
    p_rate = max(3, min(12, p_rate))
    k_rate = max(10, min(35, k_rate))

    return {
        '氮肥': round(n_rate, 1),
        '磷肥': round(p_rate, 1),
        '钾肥': round(k_rate, 1)
    }

def update_plot_fertilizer_rates_to_file(plot_id, fertilizer_rates):
    return set_plot_fertilizer_rates(plot_id, fertilizer_rates)

def update_machine_params_to_file(spray_params):
    update_results = []

    if 'wrj_machine' in MACHINE_CAPACITY_CONFIG:
        update_results.append(
            update_machine_field('wrj_machine', 'pesticide_application_rate', spray_params['wrj_pesticide_rate'])
        )
        update_results.append(
            update_machine_field('wrj_machine', 'flight_altitude', spray_params['wrj_flight_altitude'])
        )

    if 'zb_machine' in MACHINE_CAPACITY_CONFIG:
        update_results.append(
            update_machine_field('zb_machine', 'pesticide_application_rate', spray_params['zb_pesticide_rate'])
        )

    return bool(update_results) and all(update_results)

def apply_environment_adjustments(plot_id=None):
    results = {
        'success': True,
        'adjustments': [],
        'errors': []
    }

    try:
        plot_ids = [plot_id] if plot_id else range(1, get_plot_count() + 1)

        for pid in plot_ids:
            plot_env = get_environment_options(pid)
            if not plot_env:
                results['errors'].append(f"地块{pid}环境参数不存在")
                continue

            wind_speed = plot_env.get('wind_speed', [1.0])[0]
            nitrogen = plot_env.get('nitrogen_content', [0.15])[0]
            phosphorus = plot_env.get('phosphorus_content', [0.2])[0]
            potassium = plot_env.get('potassium_content', [0.4])[0]

            if pid == plot_ids[0] or plot_id is not None:
                spray_params = adjust_spray_params_by_wind_speed(wind_speed)

                file_update_success = update_machine_params_to_file(spray_params)

                results['adjustments'].append({
                    'plot_id': pid,
                    'wind_speed': wind_speed,
                    'spray_adjustments': spray_params,
                    'file_updated': file_update_success
                })

                if not file_update_success:
                    results['errors'].append(f"地块{pid}农机具参数文件更新失败(内存已更新)")

            fertilizer_rates = adjust_fertilizer_rates_by_npk(nitrogen, phosphorus, potassium)

            if set_plot_fertilizer_rates(pid, fertilizer_rates):
                file_update_success = update_plot_fertilizer_rates_to_file(pid, fertilizer_rates)

                results['adjustments'].append({
                    'plot_id': pid,
                    'npk_content': {
                        'nitrogen': nitrogen,
                        'phosphorus': phosphorus,
                        'potassium': potassium
                    },
                    'fertilizer_adjustments': fertilizer_rates,
                    'file_updated': file_update_success
                })

                if not file_update_success:
                    results['errors'].append(f"地块{pid}肥料用量文件更新失败(内存已更新)")
            else:
                results['errors'].append(f"地块{pid}肥料用量更新失败")

        results['success'] = len(results['errors']) == 0

    except Exception as e:
        results['success'] = False
        results['errors'].append(f"调整过程出错: {str(e)}")

    return results

def get_adjustment_report(plot_id=None):
    report = "=" * 60 + "\n"
    report += "环境参数动态调整报告\n"
    report += "=" * 60 + "\n\n"

    plot_ids = [plot_id] if plot_id else range(1, get_plot_count() + 1)

    for pid in plot_ids:
        plot_env = get_environment_options(pid)
        if not plot_env:
            report += f"地块{pid}: 环境参数不存在\n\n"
            continue

        report += f"地块 {pid}:\n"
        report += "-" * 40 + "\n"

        wind_speed = plot_env.get('wind_speed', [1.0])[0]
        nitrogen = plot_env.get('nitrogen_content', [0.15])[0]
        phosphorus = plot_env.get('phosphorus_content', [0.2])[0]
        potassium = plot_env.get('potassium_content', [0.4])[0]

        report += f"当前环境参数:\n"
        report += f"  风速: {wind_speed} m/s\n"
        report += f"  氮含量: {nitrogen}\n"
        report += f"  磷含量: {phosphorus}\n"
        report += f"  钾含量: {potassium}\n\n"

        spray_params = adjust_spray_params_by_wind_speed(wind_speed)
        report += f"农机具参数调整建议:\n"
        report += f"  无人机:\n"
        report += f"    农药喷施率: {spray_params['wrj_pesticide_rate']} (基准: 1.2)\n"
        report += f"    飞行高度: {spray_params['wrj_flight_altitude']} 米 (基准: 3.0 米)\n"
        report += f"  植保机:\n"
        report += f"    农药喷施率: {spray_params['zb_pesticide_rate']} (基准: 1.2)\n\n"

        fertilizer_rates = adjust_fertilizer_rates_by_npk(nitrogen, phosphorus, potassium)
        report += f"地块{pid}肥料用量调整建议 (公斤/亩):\n"
        report += f"  氮肥: {fertilizer_rates['氮肥']} (基准: 12)\n"
        report += f"  磷肥: {fertilizer_rates['磷肥']} (基准: 6)\n"
        report += f"  钾肥: {fertilizer_rates['钾肥']} (基准: 20)\n"


        report += "\n"

    report += "=" * 60 + "\n"
    return report

def is_urgent_harvest_strategy(harvest_decision: dict, debug_context: str = "") -> bool:
    if not harvest_decision:
        return False

    strategy = harvest_decision.get('harvest_strategy', '')

    if isinstance(strategy, str):
        strategy_normalized = strategy.strip().lower()
    else:
        strategy_normalized = str(strategy).strip().lower() if strategy else ''

    is_urgent = strategy_normalized == 'urgent'

    return is_urgent

def _derive_round_task_types(state: "MasterState", operation_type: str) -> Optional[list]:
    try:
        _op = str(operation_type or "").strip()
        if state.get("harvest_decision") or state.get("fitted_harvest_data") \
                or any(k in _op for k in ("采收", "收获")):
            return ["harvest"]
        if "田间管理" in _op:
            tasks = ["fertilization"]
            _need_pest = (state.get("spray_decision") or {}).get("need_spray") is True
            _need_pest = _need_pest or any(row["has_disease"] for row in state.get("plot_detections", {}).values())
            if not _need_pest:
                try:
                    from farm_inputs.farm_resources_config import ZD_OPERATION_CONFIG
                    _env_opts = ZD_OPERATION_CONFIG.get('environment_options', {}) or {}
                    for _cfg in _env_opts.values():
                        if (_cfg or {}).get('disease_config', {}).get('has_disease'):
                            _need_pest = True
                            break
                except Exception:
                    pass
            if _need_pest:
                tasks.append("pest_control")
            return tasks
        if any(k in _op for k in ("耕整", "播种")):
            _tasks = ["tillage", "fertilization", "sowing"]
            _pruned = _prune_completed_stage_tasks(_tasks)
            return _pruned if _pruned else _tasks
        return None
    except Exception:
        return None


def _prune_completed_stage_tasks(tasks: list) -> Optional[list]:
    try:
        from farm_inputs.farm_resources_config import (
            get_plot_count, get_seeding_status, get_bedding_status,
        )
        _plot_count = int(get_plot_count() or 0)
        if _plot_count <= 0:
            return None
        _plot_ids = list(range(1, _plot_count + 1))

        _seed_map = get_seeding_status(None)
        _bed_map = get_bedding_status(None)
        if not isinstance(_seed_map, dict) or not isinstance(_bed_map, dict):
            return None

        def _all_done(status_map: dict) -> bool:
            for _pid in _plot_ids:
                if int(status_map.get(_pid, status_map.get(str(_pid), 0)) or 0) != 1:
                    return False
            return True

        _all_sown = _all_done(_seed_map)
        _all_tilled = _all_done(_bed_map)

        _result = list(tasks)
        if _all_sown:
            _result = [t for t in _result if t not in ("sowing", "tillage")]
        elif _all_tilled:
            _result = [t for t in _result if t != "tillage"]
        return _result
    except Exception:
        return None


def _derive_round_plot_areas(state: "MasterState", operation_type: str) -> Optional[list]:
    try:
        _op = str(operation_type or "").strip()
        if not any(k in _op for k in ("耕整", "播种")):
            return None
        from farm_inputs.farm_resources_config import (
            get_plot_count, get_plot_areas, get_seeding_status,
        )
        _plot_count = int(get_plot_count() or 0)
        if _plot_count <= 0:
            return None
        _areas = list(get_plot_areas() or [])
        if not _areas:
            return None
        _seed_map = get_seeding_status(None)
        if not isinstance(_seed_map, dict):
            return None

        _round = []
        for _pid in range(1, _plot_count + 1):
            _sown = int(_seed_map.get(_pid, _seed_map.get(str(_pid), 0)) or 0) == 1
            if _sown:
                continue
            if 1 <= _pid <= len(_areas):
                _a = _areas[_pid - 1]
                if isinstance(_a, (int, float)) and not isinstance(_a, bool) and _a > 0:
                    _round.append((_pid, float(_a)))
        return _round
    except Exception:
        return None


def _derive_round_action_set(
    state: "MasterState",
    operation_type: str,
    task_types: Optional[list],
    round_plot_ids: Optional[list],
) -> Optional[list]:
    try:
        if not task_types:
            return None
        _tts = [str(t).strip() for t in task_types if t is not None and str(t).strip()]
        if not _tts:
            return None
        _plot_ids = None
        if round_plot_ids:
            _plot_ids = [p for p in round_plot_ids if p is not None]
        if not _plot_ids:
            try:
                from farm_inputs.farm_resources_config import get_plot_count
                _pc = int(get_plot_count() or 0)
                if _pc > 0:
                    _plot_ids = list(range(1, _pc + 1))
            except Exception:
                _plot_ids = None
        action_set = []
        if _plot_ids:
            for _pid in _plot_ids:
                for _tt in _tts:
                    action_set.append({"plot_id": _pid, "task_type": _tt})
        else:
            for _tt in _tts:
                action_set.append({"plot_id": None, "task_type": _tt})
        return action_set or None
    except Exception:
        return None


def _plot_entry_rules(state, operation_type, actions, mgr):
    from datetime import datetime, timezone
    from farm_inputs.farm_resources_config import get_seeding_status, get_bedding_status, get_harvest_status
    from shared_state.models import StateRecord
    from shared_state.executability import record_at
    readers = {"seeding": get_seeding_status, "bedding": get_bedding_status, "harvest": get_harvest_status}
    rules, observed, cached = {}, {}, {}
    intervals = {}
    if any(a["task_type"] in ("pest_control", "fertilization") for a in actions):
        from Agents.environment_agent import read_application_intervals
        intervals = read_application_intervals(state["current_date"], operation_type)
    for a in actions:
        plot, task = a["plot_id"], a["task_type"]
        required = []
        if task == "tillage":
            required = [("bedding", 0), ("seeding", 0)]
        elif task == "harvest":
            required = [("seeding", 1), ("harvest", 0)]
        elif "田间管理" in operation_type:
            required = [("seeding", 1), ("harvest", 0)]
        elif task in ("sowing", "fertilization"):
            required = [("seeding", 0)]
        entry = rules[f"{plot}:{task}"] = []
        if task in ("pest_control", "fertilization"):
            key = f"plot_{plot}_{task}_interval"
            entry.append({"path": "L.raw." + key, "equals": True})
            permitted = None
            if intervals.get("complete") and plot is not None:
                warnings = intervals["adjustments"].get(int(plot), {})
                flag = "pesticide_warning" if task == "pest_control" else "fertilizer_warning"
                permitted = not warnings.get(flag, False)
            previous = record_at(mgr.shared_state, "L.raw." + key)
            reliability = "verified" if permitted is not None else "unknown"
            if not (isinstance(previous, StateRecord) and previous.value is permitted
                    and previous.available_from == state["current_date"]
                    and previous.source == "application_history"
                    and previous.consistency == "consistent" and previous.reliability_flag == reliability):
                observed[key] = StateRecord(value=permitted, source="application_history",
                    timestamp=datetime.now(timezone.utc).isoformat(), available_from=state["current_date"],
                    valid_until=state["current_date"] + "T23:59:59.999999Z",
                    reliability_flag=reliability, dependency_tags=["application_history"],
                    update_trigger="application_history").to_dict()
        for kind, expected in required:
            if kind not in cached:
                try:
                    cached[kind] = readers[kind]() or {}
                except Exception:
                    cached[kind] = {}
            value = cached[kind].get(plot, cached[kind].get(str(plot)))
            key = f"plot_{plot}_{kind}"
            entry.append({"path": "L.raw." + key, "equals": expected})
            prior = record_at(mgr.shared_state, "L.raw." + key)
            if (isinstance(prior, StateRecord) and prior.value == value
                    and prior.available_from == state["current_date"] and prior.consistency == "consistent"
                    and prior.reliability_flag == ("observed" if value in (0, 1) else "unknown")):
                continue
            observed[key] = StateRecord(value=value, source="plot_operation_status",
                timestamp=datetime.now(timezone.utc).isoformat(), available_from=state["current_date"],
                reliability_flag="observed" if value in (0, 1) else "unknown",
                dependency_tags=["plot_operation_status"], update_trigger="plot_status").to_dict()
    if observed:
        if not mgr.transition_evidence({"plot_operations": observed}, source_agent="environment"):
            raise RuntimeError("地块状态未提交，需要按最新快照重判")
    return rules


def _maintain_candidates(state, operation_type, actions, mgr):
    """Mission activation records per-plot intentions and their supporting inputs."""
    from Agents.farm_agent import assess_plot_actions
    from shared_state.executability import ENTRY_FLAGS, RESOURCE_FLAGS, condition, digest, record_at, timestamp
    supported = ("C.raw.plot_detections", "W.weather_info", "W.weather_data", "L.environment_config", "L.soil_data", "L.corrected_data", "C.crop_info",
                 "C.growth_stage", "C.nutrition", "C.pest_disease", "C.maturity", "C.fitted_spray_data",
                 "C.fitted_harvest_data", "K.query_report", "A.spray_decision", "A.harvest_decision",
                 "H.work_history", "H.execution_results")
    registry = action_dependencies(state["current_date"], operation_type, state.get("action_constraints"))
    entry_rules = _plot_entry_rules(state, operation_type, actions, mgr)
    ss = mgr.shared_state
    when = timestamp(state["current_date"])
    evidence = {p: record_at(ss, p).to_dict() for p in supported if condition(ss, {"path": p}, when)}
    candidates = {}
    previous = ss.A.raw.get("candidates", {})
    pending = []
    for a in actions:
        key = f"{a['plot_id']}:{a['task_type']}"
        old = previous.get(key)
        limits = registry.get(key, {})
        explicit = bool(limits.get("required_support")) and limits.get("dependencies_complete") is True
        context = {} if explicit else {p: digest(data) for p, data in evidence.items()}
        if (old and old.get("support") and old.get("required_support", []) == limits.get("required_support", [])
                and old.get("dependencies_complete", False) == (limits.get("dependencies_complete", True) is True)
                and old.get("context_inputs") == context
                and old.get("date") == state["current_date"]
                and old.get("operation") == operation_type
                and old.get("objective") == state.get("input")
                and (explicit or old.get("available_fields") == sorted(evidence))
                and old.get("evidence_signature") == digest({rule["path"]: evidence.get(rule["path"])
                                                            for rule in old["support"]})):
            candidates[key] = dict(old)
        else:
            pending.append((key, a))
    if pending:
        assessments = assess_plot_actions(state, pending, evidence) if evidence else {}
        for key, a in pending:
            assessment = assessments.get(key)
            paths = assessment.support if assessment else []
            grounded = bool(paths) and all(p in evidence for p in paths)
            registered = registry.get(key, {})
            mandatory = registered.get("required_support", [])
            if not isinstance(mandatory, list) or not all(isinstance(p, str) and p in supported for p in mandatory):
                grounded = False
                mandatory = []
            paths = list(dict.fromkeys([*paths, *mandatory]))
            grounded = grounded and all(p in evidence for p in mandatory)
            explicit = bool(mandatory) and registered.get("dependencies_complete") is True
            candidates[key] = dict(a, date=state["current_date"], operation=operation_type,
                objective=state.get("input"), available_fields=sorted(evidence), evidence_signature=digest({p: evidence.get(p) for p in paths}),
                intent=assessment.label if grounded else "revise",
                rationale=assessment.rationale if assessment else "缺少可核验的农艺判断",
                support=[{"path": p, "value_digest": digest(evidence[p]["value"]),
                          "record_digest": digest(evidence[p])} for p in paths if p in evidence],
                required_support=mandatory,
                context_inputs={} if explicit else {p: digest(data) for p, data in evidence.items()},
                dependencies_complete=grounded and registered.get("dependencies_complete", True) is True)
    flags = {name: state[name] for name in (*ENTRY_FLAGS, *RESOURCE_FLAGS) if name in state}
    by_key = {f"{a['plot_id']}:{a['task_type']}": a for a in actions}
    for key, candidate in candidates.items():
        limits = registry.get(key, {})
        for field in ("completed_lags", "predecessors", "window_start", "window_end", "due", "operation_window"):
            candidate.pop(field, None)
            if field in by_key[key] or field in limits:
                candidate[field] = by_key[key].get(field, limits.get(field))
        entry = [{"path": "A.date_allowed", "equals": True},
                 {"path": "A.environment_allowed", "equals": True},
                 *entry_rules[key]]
        for flag in ENTRY_FLAGS:
            if flag in flags or record_at(ss, "A." + flag) is not None:
                entry.append({"path": "A." + flag, "equals": True})
        harvest = candidate["task_type"] == "harvest"
        if harvest:
            entry.append({"path": "A.harvest_decision", "value_digest": digest(state.get("harvest_decision"))})
        if (harvest and is_urgent_harvest_strategy(state.get("harvest_decision"))) or (
                "田间管理" in operation_type and (state.get("spray_decision") or {}).get("need_spray") is True):
            plot = str(candidate["plot_id"])
            entry.append({"path": "L.environment_config", "value_digest": digest(state.get("field_observations"))})
            fitted = state.get("fitted_harvest_data" if harvest else "fitted_spray_data") or {}
            if plot in fitted:
                entry.append({"path": "C.fitted_harvest_data" if harvest else "C.fitted_spray_data",
                              "value_digest": digest(fitted)})
            candidate["field_values"] = (state.get("matched_plots") or {}).get(plot)
            observed = (state.get("field_observations") or {}).get(plot) or {}
            if any(observed.get(k) is None for k in (candidate["field_values"] or {})) and plot not in fitted:
                candidate["field_values"] = None
            if candidate["task_type"] == "pest_control":
                entry.append({"path": "A.spray_decision", "value_digest": digest(state["spray_decision"])})
                candidate["target_disease"] = state["spray_decision"].get("target_disease")
        else:
            candidate.pop("field_values", None)
            candidate.pop("target_disease", None)
            if state.get("environment_data"):
                entry.append({"path": "L.environment_config", "value_digest": digest(state.get("field_observations"))})
                if state.get("corrected_data"):
                    entry.append({"path": "L.corrected_data", "value_digest": digest(state["corrected_data"])})
        candidate.pop("plot_detection", None)
        detection = (state.get("plot_detections") or {}).get(str(candidate["plot_id"]))
        if detection and candidate["task_type"] == "pest_control":
            candidate["plot_detection"] = detection
            entry.append({"path": "C.raw.plot_detections", "value_digest": digest(state["plot_detections"])})
        candidates[key] = dict(candidate, entry=entry, operation_window=candidate.get("operation_window", state.get("operation_window")))
    if not mgr.transition_action({"candidates": candidates, "is_work_date": state.get("is_work_date"),
                           "can_proceed_farming": state.get("can_proceed_farming"), "admissibility": flags},
                          source_agent="mission_activation"):
        raise RuntimeError("候选动作未提交，需要按最新快照重判")
    state["shared_state_version"] = mgr.version
    return mgr.shared_state.T.judgments


def _normalize_operation_stage(*values) -> str:
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        text_lower = text.lower()
        if "田间管理" in text or "field_management" in text_lower or "field management" in text_lower:
            return "田间管理"
        if any(keyword in text for keyword in ("作物采收", "采收", "收获")) or "harvest" in text_lower:
            return "作物采收"
        if any(keyword in text for keyword in ("耕整播种", "耕整", "播种")):
            return "耕整播种"
        if any(keyword in text_lower for keyword in ("farming_preparation", "tillage", "seeding")):
            return "耕整播种"
    return ""

class MasterState(TypedDict):
    input: str
    output: str
    current_date: str


    remaining_steps: list
    past_steps: Annotated[list, operator.add]
    messages: Annotated[list, operator.add]
    response: str

    farm_result: dict
    operation_type: str
    target_date: str
    suggested_work_date: str
    is_work_date: bool

    environment_result: dict
    environment_data: dict
    soil_data: dict
    can_proceed_farming: bool
    corrected_data: dict

    plan: list
    plan_operation_type: str
    current_step: int
    plan_complete: bool
    execution_results: list
    needs_environment_check: bool
    needs_farming_decision: bool

    work_status: str
    work_start_date: str
    is_work_scheduled: bool
    work_completed: bool
    current_session_id: int
    geng_zhong_end_date: str

    is_continuation: bool
    previous_state: dict
    field_management_start_date: str

    needs_preventive_spray: bool
    query_report: str
    spray_decision: dict
    preventive_spray_result: dict
    plot_detections: dict

    harvest_decision: dict
    fitted_harvest_data: dict
    query_result: dict
    query_sources: list
    market_demand: dict
    round_action_set: list
    needs_return_tasks: bool
    is_from_return_tasks: bool
    fitted_spray_data: dict

    admissibility_snapshot: dict
    admissibility_result: bool
    admissibility_reason: str

    admissibility_gamma: int
    dependency_allowed: bool
    timing_allowed: bool
    operation_window: dict
    action_constraints: dict
    plot_neighbors: dict
    plot_history: dict
    field_observations: dict
    matched_plots: dict
    resource_allowed: bool
    machine_allowed: bool

    admissibility_per_action: dict

    shared_state: dict
    shared_state_version: int
    shared_state_id: str

    management_goal_ref: str

def _business_logic_pre_plan(state: MasterState) -> MasterState:
    try:
        from farm_inputs.farm_resources_config import get_harvest_threshold_days
        from farm_inputs.llm_config import get_crop_type

        current_operation_type = state.get("operation_type", "")
        field_management_start_date = state.get("field_management_start_date", "")
        is_from_return_tasks = state.get("is_from_return_tasks", False)

        if ("田间管理" in current_operation_type and field_management_start_date and not is_from_return_tasks):
            try:
                planting_dt = datetime.strptime(field_management_start_date, "%Y-%m-%d")
                current_dt = datetime.strptime(state["current_date"], "%Y-%m-%d")
                days_since_planting = (current_dt - planting_dt).days

                if days_since_planting < 0:
                    return state

                crop_type = get_crop_type()
                threshold_days = get_harvest_threshold_days(crop_type)

                if days_since_planting >= threshold_days:
                    print(f"\n已达到成熟定植天数，切换作业阶段")
                    print(f"定植日期: {field_management_start_date}")
                    print(f"定植天数: {days_since_planting}天 (成熟定植天数: {threshold_days}天)")
                    print(f"阶段切换: 作物采收")
                    print("-" * 50)
                    state["operation_type"] = "作物采收"
                    state["plan_operation_type"] = "作物采收"
                    current_date = state["current_date"]
                    state["input"] = f"{current_date}进行作物采收作业"
                    state["is_continuation"] = False

            except ValueError:
                pass
            except Exception:
                pass

    except Exception:
        pass

    if state.get("is_continuation") and state.get("operation_type"):
        if re.match(r'^(\d{4})-(\d{1,2})-(\d{1,2})$', state["input"].strip()):
            current_date = state["current_date"]
            operation_type = state.get("operation_type", "")
            plan_operation_type = state.get("plan_operation_type", "")

            if plan_operation_type and "采收" in plan_operation_type:
                operation_type = "作物采收"
            elif operation_type and "采收" in operation_type:
                operation_type = "作物采收"

            state["input"] = f"{current_date}继续进行{operation_type}作业"
            print(f"当前日期: {current_date}")
            print(f"延续作业阶段: {operation_type}")
            print("-" * 50)

    return state

_REQUIRED_STEPS_BY_STAGE: Dict[str, List[Dict[str, str]]] = {
    "耕整播种": [
        {"step": "farm_planning", "description": "调用farm_agent进行农业任务规划"},
        {"step": "date_evaluation", "description": "评估是否到达作业日期"},
        {"step": "environment_check", "description": "条件执行：调用environment_agent进行环境检测"},
        {"step": "farming_decision", "description": "条件执行：进行最终农机决策"},
        {"step": "result_summary", "description": "汇总本次执行结果"},
    ],
    "田间管理": [
        {"step": "farm_planning", "description": "调用farm_agent进行农业任务规划，获取planting_advice"},
        {"step": "date_evaluation", "description": "评估是否到达作业日期"},
        {"step": "planting_advice_decision", "description": "结合farm_agent的planting_advice进行作业决策"},
        {"step": "query_agent_execution", "description": "条件执行：调用query_agent获取作物报告"},
        {"step": "decision_agent_execution", "description": "条件执行：调用decision_agent进行喷洒决策"},
        {"step": "prompt_generation_agent_execution", "description": "条件执行：调用prompt_generation_agent核验观测并补足缺失值"},
        {"step": "environment_check", "description": "条件执行：调用environment_agent进行环境检测"},
        {"step": "farming_decision", "description": "条件执行：进行最终农机决策"},
        {"step": "result_summary", "description": "汇总本次执行结果"},
    ],
    "作物采收": [
        {"step": "farm_planning", "description": "调用farm_agent进行农业任务规划"},
        {"step": "date_evaluation", "description": "评估是否到达作业日期"},
        {"step": "query_agent_execution", "description": "调用query_agent获取作物市场需求量"},
        {"step": "decision_agent_execution", "description": "调用decision_agent进行抢收/等待/正常决策"},
        {"step": "prompt_generation_agent_execution", "description": "抢收时核验观测并补足缺失值"},
        {"step": "environment_check", "description": "正常采收时进行环境检测"},
        {"step": "farming_decision", "description": "条件执行：进行最终农机决策"},
        {"step": "result_summary", "description": "汇总本次执行结果"},
    ],
}


def _enforce_required_steps(
    steps: List[Dict[str, Any]], operation_stage: str
) -> Tuple[List[Dict[str, Any]], List[str]]:
    try:
        required = _REQUIRED_STEPS_BY_STAGE.get(str(operation_stage or "").strip())
        if not required:
            return steps, []
        existing_names = {str(s.get("step")) for s in steps if isinstance(s, dict)}
        required_names = [r["step"] for r in required]
        added: List[str] = []

        existing_by_name = {
            str(s.get("step")): s for s in steps if isinstance(s, dict)
        }
        ordered_required: List[Dict[str, Any]] = []
        for r in required:
            _name = r["step"]
            if _name in existing_by_name:
                ordered_required.append(existing_by_name[_name])
            else:
                ordered_required.append(
                    {"step": _name, "description": r["description"],
                     "required": True, "conditions": ""}
                )
                added.append(_name)

        extra_steps = [
            s for s in steps
            if isinstance(s, dict) and str(s.get("step")) not in set(required_names)
        ]
        merged = ordered_required + extra_steps
        _summary = None
        _rest = []
        for s in merged:
            if str(s.get("step")) == "result_summary":
                _summary = s
            else:
                _rest.append(s)
        if _summary is not None:
            merged = _rest + [_summary]
        return merged, added
    except Exception:
        return steps, []


_CONDITIONAL_STEPS = frozenset({
    "query_agent_execution",
    "decision_agent_execution",
    "prompt_generation_agent_execution",
    "environment_check",
    "farming_decision",
})


def _replan_step_is_needed(state: "MasterState", step_name: str) -> bool:
    try:
        if step_name not in _CONDITIONAL_STEPS:
            return True
        operation_type = str(state.get("operation_type", "") or "")
        plan_operation_type = str(state.get("plan_operation_type", "") or "")
        is_harvest = ("采收" in operation_type) or ("采收" in plan_operation_type)

        if step_name == "query_agent_execution":
            return is_harvest or bool(state.get("needs_preventive_spray"))
        if step_name == "decision_agent_execution":
            return is_harvest or bool(state.get("needs_preventive_spray"))
        if step_name == "prompt_generation_agent_execution":
            if is_harvest:
                return is_urgent_harvest_strategy(state.get("harvest_decision", {}))
            if state.get("needs_preventive_spray"):
                _sd = state.get("spray_decision", {}) or {}
                return bool(_sd.get("need_spray", True)) if _sd else True
            return False
        if step_name == "environment_check":
            return bool(state.get("needs_environment_check"))
        if step_name == "farming_decision":
            return bool(state.get("needs_farming_decision"))
        return True
    except Exception:
        return True


def planner_node(state: MasterState) -> dict:
    state = _business_logic_pre_plan(state)

    llm = get_llm()

    system_prompt = (
        "你是一个农业任务规划总调度专家。请根据用户输入制定详细的执行计划。\n\n"
        "对于耕整播种作业，步骤应包括：\n"
        "- farm_planning: 调用farm_agent进行农业任务规划\n"
        "- date_evaluation: 评估是否到达作业日期\n"
        "- environment_check: 调用environment_agent进行环境检测（条件执行）\n"
        "- farming_decision: 进行最终农机决策（条件执行）\n"
        "- result_summary: 汇总执行结果\n\n"
        "对于田间管理作业，步骤应包括：\n"
        "- farm_planning: 调用farm_agent进行农业任务规划\n"
        "- date_evaluation: 评估是否到达作业日期\n"
        "- planting_advice_decision: 结合farm_agent的planting_advice进行作业决策\n"
        "- query_agent_execution: 当planting_advice决策启用预防性喷洒时，调用query_agent（条件执行）\n"
        "- decision_agent_execution: 当query_agent执行成功时，调用decision_agent（条件执行）\n"
        "- prompt_generation_agent_execution: 当decision_agent执行成功时，调用prompt_generation_agent（条件执行）\n"
        "- environment_check: 调用environment_agent进行环境检测（条件执行）\n"
        "- farming_decision: 进行最终农机决策（条件执行）\n"
        "- result_summary: 汇总执行结果\n\n"
        "对于作物采收作业，步骤应包括：\n"
        "- farm_planning: 调用farm_agent进行农业任务规划（无条件执行）\n"
        "- date_evaluation: 评估是否到达作业日期\n"
        "- query_agent_execution: 调用query_agent获取作物市场需求量（无条件执行）\n"
        "- decision_agent_execution: 调用decision_agent进行抢收决策（无条件执行）\n"
        "- Return tasks: 转换到田间管理阶段（只在决策为等待时执行）\n"
        "- prompt_generation_agent_execution: 核验观测并补足缺失值（只在决策为抢收时执行）\n"
        "- environment_check: 环境检测（只在决策为正常时执行）\n"
        "- farming_decision: 进行最终农机决策（条件执行）\n"
        "- result_summary: 汇总执行结果（无条件执行）"
    )

    user_prompt = f"用户任务指令: {state['input']}\n当前日期: {state['current_date']}\n\n请生成结构化的执行计划。"

    try:
        _master_read_input: dict = {}
        _master_read_input = _typed_read_before_invoke(state, "master", _master_read_input)
        _planner_block = _typed_read_strict_block(state, "master")
        if _planner_block:
            try:
                _pmgr = _get_ss_manager(state)
                if _pmgr is not None and hasattr(_pmgr, "reload_latest_snapshot"):
                    if _pmgr.reload_latest_snapshot():
                        try:
                            state["shared_state_version"] = _pmgr.version
                        except Exception:
                            pass
                        _master_read_input = {}
                        _master_read_input = _typed_read_before_invoke(
                            state, "master", _master_read_input
                        )
                        _planner_block = _typed_read_strict_block(state, "master")
            except Exception:
                pass
        if _planner_block:
            state["planner_read_degraded"] = True
            state["planner_read_degraded_reason"] = _planner_block
            print(f"[Planner读检降级] 严格 typed read-check 未通过且重读后仍失败："
                  f"{_planner_block}；本轮计划标记为 degraded，顶层管理目标不作为已校验目标提交。")
        else:
            state["planner_read_degraded"] = False
        _ssr = _master_read_input.get("shared_state_read") if isinstance(_master_read_input, dict) else None
        if _ssr:
            from shared_state.agent_interface import format_read_context_for_agent
            _read_ctx = format_read_context_for_agent(_ssr)
            if _read_ctx:
                user_prompt = (
                    f"{user_prompt}\n\n以下为当前共享状态(S_t)已产生的授权读检摘要，"
                    f"请据此制定与当前天气/地块/作物/机械/物料/既往动作/历史一致的计划：{_read_ctx}"
                )
    except Exception:
        pass

    try:
        structured_llm = llm.with_structured_output(MasterPlan)
        master_plan: MasterPlan = structured_llm.invoke([
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt)
        ])

        print(f"Master Agent Plan阶段结果:")
        print(f"  作业类型: {master_plan.operation_type}")
        print(f"  规划作业类型: {master_plan.plan_operation_type}")
        print(f"  执行步骤数: {len(master_plan.steps)}")
        for i, s in enumerate(master_plan.steps, 1):
            print(f"  步骤{i}: {s.step} - {s.description}")
        import json as _json
        print(f"##AGENT_EVENT## {_json.dumps({'type':'plan','agent':'Master Agent','steps':[{'step':s.step,'desc':s.description} for s in master_plan.steps]},ensure_ascii=False)}")

        plan_op_type = _normalize_operation_stage(
            state.get("input", ""),
            master_plan.plan_operation_type,
            master_plan.operation_type,
            state.get("operation_type", ""),
        )
        if plan_op_type == "田间管理":
            new_plan_op_type = "田间管理"
            if not state.get("is_continuation") and not state.get("field_management_start_date"):
                state["field_management_start_date"] = state["current_date"]
        elif plan_op_type == "作物采收":
            new_plan_op_type = "作物采收"
        else:
            new_plan_op_type = "耕整播种"

        plan_list = [{"step": s.step, "description": s.description, "required": True, "conditions": ""} for s in master_plan.steps]
        plan_list, _added_steps = _enforce_required_steps(plan_list, new_plan_op_type)
        if _added_steps:
            print(f"  [完整性校验] 补回缺失必需步骤: {_added_steps}")
        remaining_steps = [{"step": s.get("step"), "description": s.get("description", "")} for s in plan_list]

    except Exception as e:
        print(f"Master Planner 结构化输出失败，降级为固定模板: {e}")
        op_type = state.get("operation_type", "")
        if "田间管理" in op_type:
            new_plan_op_type = "田间管理"
            steps_template = [
                {"step": "farm_planning", "description": "调用farm_agent进行农业任务规划，获取planting_advice"},
                {"step": "date_evaluation", "description": "评估是否到达作业日期"},
                {"step": "planting_advice_decision", "description": "结合farm_agent的planting_advice进行作业决策"},
                {"step": "query_agent_execution", "description": "条件执行：调用query_agent获取作物报告"},
                {"step": "decision_agent_execution", "description": "条件执行：调用decision_agent进行喷洒决策"},
                {"step": "prompt_generation_agent_execution", "description": "条件执行：调用prompt_generation_agent核验观测并补足缺失值"},
                {"step": "environment_check", "description": "条件执行：调用environment_agent进行环境检测"},
                {"step": "farming_decision", "description": "条件执行：进行最终农机决策"},
                {"step": "result_summary", "description": "汇总本次执行结果"},
            ]
        elif "采收" in op_type:
            new_plan_op_type = "作物采收"
            steps_template = [
                {"step": "farm_planning", "description": "调用farm_agent进行农业任务规划"},
                {"step": "date_evaluation", "description": "评估是否到达作业日期"},
                {"step": "query_agent_execution", "description": "调用query_agent获取作物市场需求量"},
                {"step": "decision_agent_execution", "description": "调用decision_agent进行抢收/等待/正常决策"},
                {"step": "prompt_generation_agent_execution", "description": "条件执行（抢收）：核验观测并补足缺失值"},
                {"step": "environment_check", "description": "条件执行（正常）：环境检测"},
                {"step": "farming_decision", "description": "条件执行：进行最终农机决策"},
                {"step": "result_summary", "description": "汇总本次执行结果"},
            ]
        else:
            new_plan_op_type = "耕整播种"
            steps_template = [
                {"step": "farm_planning", "description": "调用farm_agent进行农业任务规划"},
                {"step": "date_evaluation", "description": "评估是否到达作业日期"},
                {"step": "environment_check", "description": "条件执行：调用environment_agent进行环境检测"},
                {"step": "farming_decision", "description": "条件执行：进行最终农机决策"},
                {"step": "result_summary", "description": "汇总本次执行结果"},
            ]
        remaining_steps = steps_template
        plan_list = [dict(s, required=True, conditions="") for s in steps_template]

    management_goal_ref = ""
    try:
        _step_seq = "|".join(str(s.get("step", "")) for s in plan_list)
        _sid = state.get("current_session_id")
        _sid_part = str(_sid) if _sid is not None else ""
        management_goal_ref = (
            f"plan_goal::{new_plan_op_type}::steps={len(plan_list)}"
            f"::seq={_step_seq}::date={state.get('current_date', '')}"
            f"::session={_sid_part}"
        )
    except Exception:
        management_goal_ref = ""

    try:
        _mgr = _get_ss_manager(state)
        if _mgr is not None:
            from shared_state.agent_interface import validate_and_record_write
            _mwrite_src = {
                "management_goal_ref": management_goal_ref,
                "operation_type": state.get("operation_type", "") or new_plan_op_type,
            }
            _mwstrict = True
            try:
                from scheduling.alns_channel import _strict_gate_enabled as _mwsge
                _mwstrict = bool(_mwsge())
            except Exception:
                _mwstrict = True
            _mwexpected = None
            try:
                if _mgr is not None:
                    state["shared_state_version"] = _mgr.version
                _mwv = state.get("shared_state_version")
                if isinstance(_mwv, int):
                    _mwexpected = _mwv
            except Exception:
                _mwexpected = None
            _mw_wset = validate_and_record_write(
                _mgr, "master", _mwrite_src, state=state,
                expected_parent_version=_mwexpected,
                strict_check=_mwstrict,
            )
            _planner_degraded = bool(state.get("planner_read_degraded"))
            if _mwstrict and (
                _planner_degraded
                or (_mw_wset is not None and not getattr(_mw_wset, "check_passed", True))
            ):
                _mw_reason = "; ".join(
                    str(n) for n in (getattr(_mw_wset, "notes", []) or [])
                ) or "master typed write-check failed"
                if _planner_degraded:
                    _mw_reason = (
                        f"planner_read_degraded: {state.get('planner_read_degraded_reason', '')}; "
                        + _mw_reason
                    )
                print(f"[Master写检阻断] 顶层管理目标写校验未通过/读检降级，已阻止其进入 G_t："
                      f"{_mw_reason}")
                management_goal_ref = ""
                state["management_goal_write_check_passed"] = False
                state["management_goal_write_check_reason"] = _mw_reason
            else:
                if management_goal_ref:
                    _committer = getattr(_mgr, "commit_management_goal", None)
                    if callable(_committer):
                        _committer(
                            management_goal_ref,
                            operation_type=state.get("operation_type", "") or new_plan_op_type,
                            source="master_planner",
                            session_id=(
                                str(state.get("current_session_id"))
                                if state.get("current_session_id") is not None else None
                            ),
                        )
                        try:
                            state["shared_state_version"] = _mgr.version
                            state["shared_state_id"] = _mgr.shared_state.state_id
                        except Exception:
                            pass
    except Exception:
        pass

    return {
        "remaining_steps": remaining_steps,
        "past_steps": [],
        "messages": [HumanMessage(content=state["input"])],
        "plan": plan_list,
        "plan_operation_type": new_plan_op_type,
        "current_step": 0,
        "plan_complete": False,
        "execution_results": [],
        "output": "",
        "input": state["input"],
        "operation_type": state.get("operation_type", ""),
        "is_continuation": state.get("is_continuation", False),
        "field_management_start_date": state.get("field_management_start_date", ""),
        "management_goal_ref": management_goal_ref,
    }

def _dispatch_step(state: MasterState, step_name: str, step_description: str) -> str:
    if step_name == "farm_planning":
        return farm_planning_execution(state)
    elif step_name == "date_evaluation":
        return date_evaluation_execution(state)
    elif step_name == "planting_advice_decision":
        return planting_advice_decision_execution(state)
    elif step_name == "query_agent_execution":
        operation_type = state.get("operation_type", "")
        plan_operation_type = state.get("plan_operation_type", "")
        if "采收" in operation_type or "采收" in plan_operation_type:
            return query_agent_execution(state)
        elif state.get("needs_preventive_spray"):
            return query_agent_execution(state)
        else:
            return "跳过Query Agent：不需要预防性喷洒"
    elif step_name == "decision_agent_execution":
        operation_type = state.get("operation_type", "")
        plan_operation_type = state.get("plan_operation_type", "")
        if "采收" in operation_type or "采收" in plan_operation_type:
            return decision_agent_execution(state)
        elif state.get("needs_preventive_spray") and state.get("query_report"):
            return decision_agent_execution(state)
        else:
            return "跳过Decision Agent：Query Agent未执行或无报告"
    elif step_name == "prompt_generation_agent_execution":
        operation_type = state.get("operation_type", "")
        plan_operation_type = state.get("plan_operation_type", "")
        if "采收" in operation_type or "采收" in plan_operation_type:
            harvest_decision = state.get("harvest_decision", {})
            is_urgent = is_urgent_harvest_strategy(harvest_decision, "Prompt Generation Agent")
            if is_urgent:
                return prompt_generation_agent_execution(state)
            else:
                return "跳过数据匹配：采收决策不是抢收策略"
        elif state.get("needs_preventive_spray") and state.get("spray_decision"):
            spray_decision = state.get("spray_decision", {})
            if spray_decision.get("need_spray", True):
                return prompt_generation_agent_execution(state)
            else:
                state["needs_environment_check"] = True
                state["needs_farming_decision"] = True
                return "跳过数据匹配：Decision Agent决策为不需要喷洒，转为常规环境检测流程"
        else:
            return "跳过数据匹配：Decision Agent未执行或无决策结果"
    elif step_name == "environment_check":
        if state.get("needs_environment_check"):
            return environment_check_execution(state)
        else:
            _collect_admissibility_snapshot(
                state,
                action_id="environment_check",
                existing_allowed=False,
                existing_decision="skip_environment_check",
                decision_source="dispatch.skip",
                reasons=["planting_advice决策或日期条件不满足"],
                source_fields=["needs_environment_check"],
            )
            return "跳过环境检测：planting_advice决策或日期条件不满足"
    elif step_name == "farming_decision":
        if state.get("needs_farming_decision"):
            return farming_decision_execution(state)
        else:
            state["is_work_scheduled"] = False
            mgr = _get_ss_manager(state)
            if mgr is not None:
                _, _, judgments, _ = _assess_round(state, mgr)
                state["admissibility_per_action"] = judgments
            _collect_admissibility_snapshot(
                state,
                action_id="farming_decision",
                existing_allowed=False,
                existing_decision="skip_farming_decision",
                decision_source="dispatch.skip",
                reasons=["环境条件不满足"],
                source_fields=["needs_farming_decision", "is_work_scheduled"],
            )
            return "跳过农机决策：环境条件不满足"
    elif step_name == "result_summary":
        return result_summary_execution(state)
    elif step_name == "return_tasks":
        harvest_decision = state.get("harvest_decision", {})
        strategy = harvest_decision.get("harvest_strategy", "")
        if strategy == "wait":
            return return_tasks_execution(state)
        else:
            _collect_admissibility_snapshot(
                state,
                action_id="return_tasks",
                existing_allowed=False,
                existing_decision="skip_return_tasks",
                decision_source="dispatch.skip",
                reasons=["采收决策不是等待策略"],
                source_fields=["harvest_decision"],
            )
            return "跳过Return tasks：采收决策不是等待策略"
    else:
        return f"未知步骤: {step_name}"

def executor_node(state: MasterState) -> dict:
    remaining = state.get("remaining_steps", [])

    if not remaining:
        return {"plan_complete": True}

    current_step_dict = remaining[0]
    step_name = current_step_dict.get("step", "")
    step_description = current_step_dict.get("description", step_name)

    total_plan_len = len(state.get("plan", remaining))
    executed_count = len(state.get("past_steps", []))
    state["current_step"] = executed_count

    step_header = f"=== Master Agent 执行计划: {step_description} ===\n"
    print(step_header)
    import json as _json
    _exec_count = len(state.get('past_steps', []))
    _total_plan = len(state.get('plan', remaining))
    print(f"##AGENT_EVENT## {_json.dumps({'type':'step_start','agent':'Master Agent','step_name':step_name,'step_index':_exec_count+1,'total':_total_plan,'desc':step_description},ensure_ascii=False)}")

    _clear_admissibility_snapshot(state)

    _pre_step_snapshot = None
    try:
        from shared_state.agent_interface import _WRITE_SOURCE_KEYS as _WSK
        _snap_keys = set()
        for _rmap in _WSK.values():
            for _bk in _rmap.values():
                _snap_keys.add(_bk)
        _pre_step_snapshot = {k: state.get(k) for k in _snap_keys}
    except Exception:
        _pre_step_snapshot = None

    result = _dispatch_step(state, step_name, step_description)

    print(result)
    print()

    _step_to_agent = {
        'farm_planning': 'farm',
        'environment_check': 'environment',
        'query_agent_execution': 'query',
        'decision_agent_execution': 'decision',
        'prompt_generation_agent_execution': 'prompt_generation',
        'result_summary': 'daily_summary',
        'date_evaluation': 'date_evaluation',
        'planting_advice_decision': 'planting_advice',
        'farming_decision': 'farming_decision',
        'return_tasks': 'return_tasks',
    }
    _agent_name_for_sync = _step_to_agent.get(step_name)
    if _agent_name_for_sync is None and step_name not in ("", None):
        _agent_name_for_sync = f"master_step:{step_name}"
    if result.startswith("跳过") or result.startswith("Prompt Generation Agent跳过"):
        _agent_name_for_sync = None
    if _agent_name_for_sync:
        _bypass_sync(
            state,
            _agent_name_for_sync,
            step_name=step_name,
            step_description=step_description,
            step_result=result,
            pre_step_snapshot=_pre_step_snapshot,
        )

    new_remaining = remaining[1:]
    if step_name == "return_tasks" and state.get("is_from_return_tasks"):
        # A wait decision starts a new stage. Re-evaluate its plan and date.
        new_remaining, _ = _enforce_required_steps([], "田间管理")
        state["plan"] = list(new_remaining)
        state["is_work_date"] = False
        state["needs_farming_decision"] = False
        state["can_proceed_farming"] = False

    if step_name == "planting_advice_decision" and state.get("needs_preventive_spray"):
        spray_steps_required = [
            "query_agent_execution",
            "decision_agent_execution",
            "prompt_generation_agent_execution",
        ]
        existing_steps = {s.get("step") for s in new_remaining}
        missing_steps = [s for s in spray_steps_required if s not in existing_steps]
        if missing_steps:
            insert_idx = 0
            for i, s in enumerate(new_remaining):
                if s.get("step") in ("environment_check", "farming_decision", "result_summary"):
                    insert_idx = i
                    break
            else:
                insert_idx = 0

            step_descriptions = {
                "query_agent_execution": "预防性喷洒流程：调用query_agent获取作物病虫害查询报告",
                "decision_agent_execution": "预防性喷洒流程：调用decision_agent进行喷洒决策",
                "prompt_generation_agent_execution": "预防性喷洒流程：当decision_agent决策需要喷洒时，调用prompt_generation_agent核验观测并补足缺失值",
            }
            for s_name in reversed(missing_steps):
                new_remaining.insert(insert_idx, {
                    "step": s_name,
                    "description": step_descriptions[s_name],
                })

    if step_name == "decision_agent_execution":
        harvest_decision = state.get("harvest_decision", {})
        is_urgent = is_urgent_harvest_strategy(harvest_decision, "executor_node动态步骤注入")
        if state.get("needs_return_tasks", False) and not is_urgent:
            new_remaining.insert(0, {
                "step": "return_tasks",
                "description": "Return tasks: 转换到田间管理作业流程",
            })
            state["needs_return_tasks"] = False
        elif is_urgent:
            state["needs_return_tasks"] = False

        if state.get("needs_preventive_spray"):
            spray_decision = state.get("spray_decision", {})
            if spray_decision.get("need_spray", True):
                has_prompt_gen = any(s.get("step") == "prompt_generation_agent_execution" for s in new_remaining)
                if not has_prompt_gen:
                    new_remaining.insert(0, {
                        "step": "prompt_generation_agent_execution",
                        "description": "Decision Agent决策需要喷洒，调用prompt_generation_agent按地块核对观测并补充缺失值",
                    })
            else:
                has_env_check = any(s.get("step") == "environment_check" for s in new_remaining)
                if not has_env_check:
                    new_remaining.insert(0, {
                        "step": "environment_check",
                        "description": "Decision Agent决策不需要喷洒，转为常规环境检测流程：调用environment_agent进行环境检测",
                    })

                state["needs_environment_check"] = True
                state["needs_farming_decision"] = True

    exec_results = list(state.get("execution_results", []))
    exec_results.append({
        "step": step_name,
        "description": step_description,
        "result": result
    })

    output_so_far = state.get("output", "") + step_header + result + "\n\n"

    return {
        "remaining_steps": new_remaining,
        "past_steps": [(step_name, result)],
        "messages": [HumanMessage(content=f"已完成步骤 {step_name}: {result[:200]}")],
        "execution_results": exec_results,
        "output": output_so_far,
        "current_step": executed_count + 1,

        "farm_result": state.get("farm_result", {}),
        "operation_type": state.get("operation_type", ""),
        "target_date": state.get("target_date", ""),
        "suggested_work_date": state.get("suggested_work_date", ""),
        "is_work_date": state.get("is_work_date", False),
        "needs_environment_check": state.get("needs_environment_check", False),
        "needs_farming_decision": state.get("needs_farming_decision", False),
        "needs_preventive_spray": state.get("needs_preventive_spray", False),
        "can_proceed_farming": state.get("can_proceed_farming", False),
        "environment_result": state.get("environment_result", {}),
        "environment_data": state.get("environment_data", {}),
        "soil_data": state.get("soil_data", {}),
        "corrected_data": state.get("corrected_data", {}),
        "query_report": state.get("query_report", ""),
        "spray_decision": state.get("spray_decision", {}),
        "harvest_decision": state.get("harvest_decision", {}),
        "fitted_harvest_data": state.get("fitted_harvest_data", {}),
        "preventive_spray_result": state.get("preventive_spray_result", {}),
        "is_work_scheduled": state.get("is_work_scheduled", False),
        "work_status": state.get("work_status", "not_started"),
        "work_start_date": state.get("work_start_date", ""),
        "work_completed": state.get("work_completed", False),
        "needs_return_tasks": state.get("needs_return_tasks", False),
        "is_from_return_tasks": state.get("is_from_return_tasks", False),
        "plan_complete": state.get("plan_complete", False),
        "plan": state.get("plan", []),
        "field_management_start_date": state.get("field_management_start_date", ""),
        "plan_operation_type": state.get("plan_operation_type", ""),
        "input": state.get("input", ""),
        "current_date": state.get("current_date", ""),
        "query_result": state.get("query_result", {}),
        "query_sources": state.get("query_sources", []),
        "market_demand": state.get("market_demand", {}),
        "field_observations": state.get("field_observations", {}),
        "matched_plots": state.get("matched_plots", {}),
        "round_action_set": state.get("round_action_set", []),
        "fitted_spray_data": state.get("fitted_spray_data", {}),
        "admissibility_snapshot": state.get("admissibility_snapshot", {}),
        "admissibility_result": state.get("admissibility_result"),
        "admissibility_reason": state.get("admissibility_reason", ""),
        "admissibility_gamma": state.get("admissibility_gamma"),
        "admissibility_per_action": state.get("admissibility_per_action", {}),
        "shared_state": state.get("shared_state", {}),
        "shared_state_version": state.get("shared_state_version", 0),
        "shared_state_id": state.get("shared_state_id", ""),
    }

def generate_harvest_monitoring_info(state: MasterState) -> str:
    current_date = state.get("current_date", _system_time().strftime('%Y-%m-%d'))
    operation_type = state.get("operation_type", "")

    monitoring_info = ""

    monitoring_info += f"今日采收作业状态 ({operation_type}):\n"

    try:
        from Agents.farm_agent import get_cached_task_cancellation_summary
        task_summary = get_cached_task_cancellation_summary(state.get("current_date"))

        if task_summary and task_summary.get('content'):
            content = task_summary['content']
            monitoring_info += f"\n{content}\n"
        else:
            try:
                from Agents.farm_agent import get_cached_resource_requirements
                if operation_type:
                    cached_resource_result = get_cached_resource_requirements(operation_type, replay_cutoff(state.get("current_date")))
                    monitoring_info += cached_resource_result + "\n"
                else:
                    monitoring_info += "暂无缓存的采收资源需求信息\n"
            except Exception as e:
                monitoring_info += f"获取采收资源需求失败: {e}\n"

                monitoring_info += f"- 请准备采收作业所需的农机具和设备\n"
                monitoring_info += f"- 检查运输工具和储存设施状态\n"
                monitoring_info += f"- 准备采收人员和安全防护用品\n"

        if "farm_result" in state and state["farm_result"]:
            farm_result = state["farm_result"]
            harvest_advice = farm_result.get("harvest_advice", "")
            crop_status = farm_result.get("crop_status_info", "")

            if harvest_advice:
                monitoring_info += f"\n当前采收建议:\n{harvest_advice}\n"

            if crop_status:
                monitoring_info += f"\n作物状态信息:\n{crop_status}\n"

    except Exception as e:
        monitoring_info += f"\n获取采收状态信息失败: {e}\n"

        try:
            from Agents.farm_agent import get_cached_resource_requirements
            if operation_type:
                cached_resource_result = get_cached_resource_requirements(operation_type, replay_cutoff(state.get("current_date")))
                monitoring_info += cached_resource_result + "\n"
            else:
                monitoring_info += "暂无缓存的采收资源需求信息\n"
        except Exception as e2:
            monitoring_info += f"获取采收资源需求失败: {e2}\n"

            monitoring_info += f"- 请准备采收作业所需的农机具和设备\n"
            monitoring_info += f"- 检查运输工具和储存设施状态\n"
            monitoring_info += f"- 准备采收人员和安全防护用品\n"

    return monitoring_info

def farm_planning_execution(state: MasterState) -> str:
    try:
        monitoring_result = ""
        should_call_farm_agent = True

        if state.get("is_continuation") and state.get("operation_type"):
            plan_operation_type = state.get("plan_operation_type", "")
            if "田间管理" in plan_operation_type:
                current_date = state["current_date"]
                operation_type = state.get("operation_type", "")

                monitoring_result = f"\n{'=' * 60}\n"
                monitoring_result += f"[{current_date}] 田间管理每日作业监控\n"
                monitoring_result += f"{'=' * 60}\n"

                try:
                    from Agents.farm_agent import get_cached_task_cancellation_summary
                    task_summary = get_cached_task_cancellation_summary(state.get("current_date"))

                    if task_summary and task_summary.get('content'):
                        content = task_summary['content']
                        monitoring_result += f"{content}\n"
                    else:
                        monitoring_result += f"今日资源需求提示 ({operation_type}):\n"

                        try:
                            from Agents.farm_agent import get_cached_resource_requirements
                            if operation_type:
                                cached_resource_result = get_cached_resource_requirements(operation_type, replay_cutoff(state.get("current_date")))
                                monitoring_result += cached_resource_result + "\n"
                            else:
                                monitoring_result += "暂无缓存的资源需求信息\n"
                        except Exception as e:
                            monitoring_result += f"获取缓存资源需求失败: {e}\n"

                            monitoring_result += f"- 请准备 {operation_type} 阶段所需的基本物料和农机具\n"
                            monitoring_result += f"- 建议检查库存和设备状态\n"

                except Exception as e:
                    monitoring_result += f"\n获取前一天任务取消统计信息失败: {e}\n"

                    monitoring_result += f"今日资源需求提示 ({operation_type}):\n"
                    try:
                        from Agents.farm_agent import get_cached_resource_requirements
                        if operation_type:
                            cached_resource_result = get_cached_resource_requirements(operation_type, replay_cutoff(state.get("current_date")))
                            monitoring_result += cached_resource_result + "\n"
                        else:
                            monitoring_result += "暂无缓存的资源需求信息\n"
                    except Exception as e2:
                        monitoring_result += f"获取缓存资源需求失败: {e2}\n"
                monitoring_result += f"{'=' * 60}\n"

                print(monitoring_result)
                print()

            elif "采收" in plan_operation_type:
                current_date = state["current_date"]
                operation_type = state.get("operation_type", "")

                monitoring_result = f"\n{'=' * 60}\n"
                monitoring_result += f"[{current_date}] 作物采收作业监控\n"
                monitoring_result += f"{'=' * 60}\n"

                harvest_monitoring = generate_harvest_monitoring_info(state)
                monitoring_result += harvest_monitoring

                monitoring_result += f"{'=' * 60}\n"

                harvest_decision = state.get("harvest_decision", {})
                if harvest_decision:
                    result = monitoring_result
                    result += f"决策策略: {harvest_decision.get('harvest_strategy', '未知')}\n"
                    result += f"跳过前置步骤，直接进入最终农机决策阶段\n"

                    state["plan"] = [
                        {
                            "step": "farming_decision",
                            "description": "进行最终农机决策（采收作业延续）",
                            "required": True,
                            "conditions": "存在未完成的采收决策"
                        },
                        {
                            "step": "result_summary",
                            "description": "汇总执行结果",
                            "required": True,
                            "conditions": "无"
                        }
                    ]
                    state["current_step"] = 0

                    state["needs_farming_decision"] = True
                    state["needs_environment_check"] = False
                    state["needs_preventive_spray"] = False

                    should_call_farm_agent = False
                    return result

                print(monitoring_result)
                print()

            else:
                current_date = state["current_date"]
                suggested_work_date = state.get("suggested_work_date", "")

                result = f"\n{'=' * 60}\n"
                result += f"[{current_date}] 耕整播种每日作业监控\n"
                result += f"{'=' * 60}\n"

                if state.get("work_completed"):
                    result += "作业已完成，无需继续监控\n"
                    return result

                operation_type = state.get("operation_type", "")
                try:
                    from Agents.farm_agent import get_cached_task_cancellation_summary
                    task_summary = get_cached_task_cancellation_summary(state.get("current_date"))

                    if task_summary and task_summary.get('content'):
                        content = task_summary['content']
                        result += f"\n基于任务取消统计汇总信息的补充提示:\n"
                        result += f"{'-' * 40}\n"
                        result += f"{content}\n"
                        result += f"{'-' * 40}\n"
                        result += f"建议根据上述任务取消信息，重点检查相关资源的库存和可用性。\n"
                    else:
                        result += f"今日资源需求提示 ({operation_type}):\n"

                        try:
                            from Agents.farm_agent import get_cached_resource_requirements
                            if operation_type:
                                cached_resource_result = get_cached_resource_requirements(operation_type, replay_cutoff(state.get("current_date")))
                                result += cached_resource_result + "\n"
                            else:
                                result += "暂无缓存的资源需求信息\n"
                        except Exception as e:
                            result += f"获取缓存资源需求失败: {e}\n"

                            result += f"- 请准备 {operation_type} 阶段所需的基本物料和农机具\n"
                            result += f"- 建议检查库存和设备状态\n"

                except Exception as e:
                    result += f"\n获取任务取消统计信息失败: {e}\n"

                    result += f"今日资源需求提示 ({operation_type}):\n"
                    try:
                        from Agents.farm_agent import get_cached_resource_requirements
                        if operation_type:
                            cached_resource_result = get_cached_resource_requirements(operation_type, replay_cutoff(state.get("current_date")))
                            result += cached_resource_result + "\n"
                        else:
                            result += "暂无缓存的资源需求信息\n"
                    except Exception as e2:
                        result += f"获取缓存资源需求失败: {e2}\n"

                if suggested_work_date:
                    from datetime import datetime
                    try:
                        current_dt = datetime.strptime(current_date, "%Y-%m-%d")
                        work_dt = datetime.strptime(suggested_work_date, "%Y-%m-%d")

                        if current_date == suggested_work_date:
                            result += f"\n今日为建议作业日期\n"
                            result += f"状态: 可以开始环境检测和农机决策\n"
                            state["needs_environment_check"] = True
                            state["needs_farming_decision"] = True
                        else:
                            days_until_work = (work_dt - current_dt).days
                            if days_until_work > 0:
                                result += f"\n距离建议作业日期还有 {days_until_work} 天\n"
                            else:
                                result += f"\n已超过建议作业日期 {abs(days_until_work)} 天\n"
                                result += f"建议重新评估天气条件或作业计划\n"
                                state["needs_environment_check"] = True
                                state["needs_farming_decision"] = True
                    except Exception as e:
                        result += f"\n日期比较出错: {e}\n"
                else:
                    result += f"\n未设置建议作业日期\n"

                should_call_farm_agent = False
                return result

        if should_call_farm_agent:
            farm_graph = create_farm_agent()

            farm_input = state["input"]

            if state.get("is_continuation") and state.get("operation_type"):
                if re.match(r'^(\d{4})-(\d{1,2})-(\d{1,2})$', state["input"].strip()):
                    current_date = state["current_date"]
                    operation_type = state.get("operation_type", "")

                    if "采收" in operation_type:
                        farm_input = f"{current_date}继续进行作物采收作业，请提供最新的采收建议"
                    else:
                        farm_input = f"{current_date}继续进行{operation_type}作业"

            farm_input_state = {
                "input": farm_input,
                "output": "",
                "operation_type": "",
                "target_date": "",
                "input_date": state["current_date"],
                "suggested_work_date": "",
                "needs_weather_check": False,
                "needs_resource_check": False,
                "needs_record": False,
                "plan": [],
                "current_step": 0,
                "plan_complete": False,
                "execution_results": [],
                "field_management_start_date": state.get("field_management_start_date", "")
            }

            farm_input_state = _typed_read_before_invoke(state, "farm", farm_input_state)

            _farm_block = _typed_read_strict_block(state, "farm")
            if _farm_block is not None:
                state["typed_read_blocked_role"] = "farm"
                _farm_block_msg = f"=== Farm Agent 已阻断 ===\n严格类型读检未通过：{_farm_block}\n"
                if monitoring_result:
                    return monitoring_result + "\n" + _farm_block_msg
                return _farm_block_msg

            farm_result = farm_graph.invoke(farm_input_state)

            state["farm_result"] = farm_result
            state["operation_type"] = farm_result.get("operation_type", "")
            state["target_date"] = farm_result.get("target_date", "")
            state["suggested_work_date"] = farm_result.get("suggested_work_date", "")

            farm_agent_result = f"=== Farm Agent 执行结果 ===\n"
            farm_agent_result += f"作业类型: {state['operation_type']}\n"
            farm_agent_result += f"计划作业日期: {state['target_date']}\n"

            operation_type = state.get('operation_type', '')
            plan_operation_type = state.get('plan_operation_type', '')
            if "田间管理" not in operation_type and "田间管理" not in plan_operation_type and "作物采收" not in operation_type and "作物采收" not in plan_operation_type:
                farm_agent_result += f"建议作业日期: {state['suggested_work_date']}\n"


            if monitoring_result:
                return monitoring_result + "\n" + farm_agent_result
            else:
                return farm_agent_result

        return ""

    except Exception as e:
        return f"Farm Agent 执行失败: {str(e)}"

def date_evaluation_execution(state: MasterState) -> str:
    try:
        current_date = datetime.strptime(state["current_date"], "%Y-%m-%d")

        work_date_str = state.get("suggested_work_date") or state.get("target_date")
        if (state.get("farm_result") or {}).get("weather_unavailable"):
            work_date_str = None

        if not work_date_str:
            state["is_work_date"] = False
            state["needs_environment_check"] = False
            _collect_admissibility_snapshot(
                state,
                action_id="date_evaluation",
                existing_allowed=False,
                existing_decision="no_valid_work_date",
                decision_source="date_evaluation",
                reasons=["未获得有效的作业日期"],
                source_fields=["is_work_date", "suggested_work_date", "target_date"],
                date_allowed=False,
            )
            return "日期评估失败：未获得有效的作业日期"

        work_date = datetime.strptime(work_date_str, "%Y-%m-%d")

        state["is_work_date"] = current_date >= work_date
        state["needs_environment_check"] = state["is_work_date"]

        if state["is_work_date"]:
            result = f"日期评估：已到达作业日期\n"
            result += f"当前日期: {state['current_date']}\n"
            result += f"作业日期: {work_date_str}\n"
        else:
            days_left = (work_date - current_date).days
            result = f"日期评估：未到达作业日期\n"
            result += f"当前日期: {state['current_date']}\n"
            result += f"作业日期: {work_date_str}\n"
            result += f"剩余天数: {days_left}天\n"

        _collect_admissibility_snapshot(
            state,
            action_id="date_evaluation",
            existing_allowed=bool(state.get("is_work_date")),
            existing_decision="is_work_date",
            decision_source="date_evaluation",
            reasons=[f"作业日期={work_date_str}"],
            source_fields=["is_work_date", "suggested_work_date", "target_date"],
        )

        return result

    except Exception as e:
        state["is_work_date"] = False
        state["needs_environment_check"] = False
        _collect_admissibility_snapshot(
            state,
            action_id="date_evaluation",
            existing_allowed=False,
            existing_decision="date_evaluation_failed",
            decision_source="date_evaluation",
            reasons=[f"日期评估异常: {str(e)}"],
            source_fields=["is_work_date", "needs_environment_check"],
            date_allowed=False,
        )
        return f"日期评估失败: {str(e)}"

def planting_advice_decision_execution(state: MasterState) -> str:
    try:
        state.update(needs_environment_check=False, needs_farming_decision=False,
                     needs_preventive_spray=False, can_proceed_farming=False)
        farm_result = state.get("farm_result", {})
        planting_advice = farm_result.get("output", "")
        if not state.get("is_work_date") or not planting_advice:
            return "未到作业日期或缺少田间管理建议，暂缓本轮作业。"
        llm = get_llm()

        field_management_start_date = state.get("field_management_start_date", "")
        state["is_from_return_tasks"] = False
        if not field_management_start_date:
            return "缺少定植日期，暂缓田间管理判断。"
        days_since_planting = (datetime.strptime(state["current_date"], "%Y-%m-%d")
                               - datetime.strptime(field_management_start_date, "%Y-%m-%d")).days
        if days_since_planting < 0:
            return "定植日期尚未到达，暂缓田间管理判断。"

        prompt = PromptTemplate.from_template(
            """你是一个田间管理决策专家。请根据farm_agent提供的planting_advice分析当前田间管理任务的可行性，并结合定植时间判断是否需要预防性喷洒。

            当前任务: {input}
            当前日期: {current_date}
            作业类型: {operation_type}
            定植日期: {planting_date}
            定植天数: {days_since_planting}天
            Farm Agent的planting_advice结果:
            {planting_advice}

            请分析以下内容：
            1. 根据planting_advice的内容，判断当前是否适合进行田间管理作业
            2. 评估环境条件与作物生长状态。共享设备和物料由联合调度处理
            3. **重要**: 严格根据定植天数判断是否已到达特定的预防性喷洒时间节点(如定植后7天、14天、21天等关键时期)，不可以只靠planting_advice的建议进行判断，但是当planting_advice指出因近期喷药和施肥间隔期不足而不建议常规喷药时，应停止预防性喷洒。
            4. 决定是否需要继续进行环境检测和农机决策，以及是否同时触发预防性喷洒

            请返回JSON格式的决策结果：
            {{
              "decision": "continue/continue_with_preventive_spray/skip",
              "reason": "决策理由的详细说明",
              "analysis": "对planting_advice的具体分析",
              "planting_time_check": "对定植时间的判断说明",
              "next_action": "下一步建议的操作"
            }}

            决策类型说明：
            - "continue": 仅继续进行环境检测和农机决策，不触发预防性喷洒
            - "continue_with_preventive_spray": 继续环境检测和农机决策，同时触发预防性喷洒(已到达特定定植时间节点)
            - "skip": 跳过所有后续步骤，直接进入结果汇总
            """
        )

        response = llm.invoke(prompt.format(
            input=state["input"],
            current_date=state["current_date"],
            operation_type=state.get("operation_type", "田间管理"),
            planting_date=field_management_start_date or "未设置",
            days_since_planting=days_since_planting,
            planting_advice=planting_advice
        )).content

        print("Planting Advice决策阶段结果:", response)

        decision_result = "skip"
        reason = "缺少可验证的田间管理决策"

        try:
            if '{' in response and '}' in response:
                json_start = response.find('{')
                json_end = response.rfind('}') + 1
                json_str = response[json_start:json_end]
                parsed_decision = json.loads(json_str)

                decision_result = parsed_decision.get("decision", "skip")
                reason = parsed_decision.get("reason", "")
                analysis = parsed_decision.get("analysis", "")
                next_action = parsed_decision.get("next_action", "")
        except Exception as e:
            print(f"解析决策结果失败: {e}")

            if "skip" in response.lower() or "跳过" in response or "不适合" in response:
                decision_result = "skip"
                reason = "根据planting_advice分析，当前不适合进行田间管理作业"

        if decision_result == "continue":
            state["needs_environment_check"] = True
            state["needs_farming_decision"] = True
            state["needs_preventive_spray"] = False
            result = f"=== Planting Advice决策结果 ===\n"
            result += f"决策: 继续进行环境检测和农机决策\n"
            result += f"理由: {reason}\n"
        elif decision_result == "continue_with_preventive_spray":
            state["needs_environment_check"] = False
            state["needs_farming_decision"] = True
            state["needs_preventive_spray"] = True
            result = f"=== Planting Advice决策结果 ===\n"
            result += f"决策: 跳过环境检测，继续农机决策，启用预防性喷洒流程\n"
            result += f"理由: {reason}\n"
        else:
            state["needs_environment_check"] = False
            state["needs_farming_decision"] = False
            state["needs_preventive_spray"] = False
            result = f"=== Planting Advice决策结果 ===\n"
            result += f"决策: 跳过所有后续步骤，直接进入结果汇总\n"
            result += f"理由: {reason}\n"

        _collect_admissibility_snapshot(
            state,
            action_id="planting_advice_decision",
            existing_allowed=decision_result in ("continue", "continue_with_preventive_spray"),
            existing_decision=decision_result,
            decision_source="planting_advice_decision",
            reasons=[reason] if reason else None,
            source_fields=["needs_environment_check", "needs_farming_decision", "needs_preventive_spray"],
        )

        return result

    except Exception as e:
        state.update(needs_environment_check=False, needs_farming_decision=False,
                     needs_preventive_spray=False, can_proceed_farming=False)
        _collect_admissibility_snapshot(
            state,
            action_id="planting_advice_decision",
            existing_allowed=False,
            existing_decision="planting_advice_unresolved",
            decision_source="planting_advice_decision",
            reasons=[f"决策异常，等待补充决策依据: {str(e)}"],
            source_fields=["needs_environment_check"],
        )
        return f"Planting Advice决策失败: {str(e)}，等待补充决策依据"

def environment_check_execution(state: MasterState) -> str:
    try:
        environment_data = generate_environment_data()
        state["environment_data"] = environment_data
        state["field_observations"] = {str(k): v for k, v in environment_data.items()}
        if not environment_data:
            state["environment_result"] = {}
            state["corrected_data"] = {}
            state["can_proceed_farming"] = False
            state["needs_farming_decision"] = False
            return "缺少地块环境观测，等待补充或校正。"

        environment_graph = create_environment_agent()

        operation_stage = _normalize_operation_stage(
            state.get("input", ""),
            state.get("plan_operation_type", ""),
            state.get("operation_type", ""),
        ) or "耕整播种"
        current_date = state.get("current_date", "")

        environment_input_state = {
            "input": json.dumps(environment_data, ensure_ascii=False),
            "output": "",
            "detection_result": {},
            "weather_data": {},
            "soil_data": {},
            "corrected_data": {},
            "needs_weather_correction": False,
            "needs_soil_correction": False,
            "can_proceed_farming": False,
            "plan": [],
            "current_step": 0,
            "plan_complete": False,
            "execution_results": [],
            "operation_stage": operation_stage,
            "current_date": current_date
        }

        environment_input_state = _typed_read_before_invoke(state, "environment", environment_input_state)

        _env_block = _typed_read_strict_block(state, "environment")
        if _env_block is not None:
            state["typed_read_blocked_role"] = "environment"
            state["can_proceed_farming"] = False
            state["needs_farming_decision"] = False
            return f"=== Environment Agent 已阻断 ===\n严格类型读检未通过：{_env_block}\n"

        environment_result = environment_graph.invoke(environment_input_state)

        state["environment_result"] = environment_result
        state["soil_data"] = environment_result.get("soil_data", {})
        from Agents.environment_agent import observations_resolved
        state["can_proceed_farming"] = (environment_result.get("can_proceed_farming") is True
            and observations_resolved(dict(environment_result, input=environment_data)))
        state["corrected_data"] = environment_result.get("corrected_data", {})
        state["needs_farming_decision"] = state["can_proceed_farming"]

        if "采收" in operation_stage:
            detection_result = environment_result.get("detection_result", {})
            harvest_status_safety = detection_result.get("harvest_status_safety", {})

            if harvest_status_safety:
                state["harvest_status_safety"] = harvest_status_safety

                status_updates = harvest_status_safety.get("status_updates", [])
                if status_updates:
                    state["harvest_status_updates"] = status_updates

        weather_data = environment_result.get("weather_data", {})
        if weather_data:
            state["weather_forecast"] = weather_data.get("forecast", "")
            state["weather_info"] = weather_data.get("current", "")

        result = f"=== Environment Agent 执行结果 ===\n"
        result += f"作业阶段: {operation_stage}\n"
        result += f"环境检测状态: {'通过' if state['can_proceed_farming'] else '需要处理'}\n"

        if "采收" in operation_stage:
            harvest_status_safety = state.get("harvest_status_safety", {})
            if harvest_status_safety:
                result += f"采收状态检查: {'需要调整' if harvest_status_safety.get('need_adjustment') else '正常'}\n"

                status_updates = harvest_status_safety.get("status_updates", [])
                if status_updates:
                    result += f"采收状态更新: {len(status_updates)}个地块状态已更新\n"

                if harvest_status_safety.get("message"):
                    result += f"采收建议: {harvest_status_safety['message']}\n"

        if state["can_proceed_farming"]:
            result += f"环境数据已修正，可以进行农机决策\n"
            if state["corrected_data"]:
                result += f"修正数据包含 {len(state['corrected_data'])} 个地块的环境参数\n"
        else:
            result += f"环境数据存在问题，暂停农机决策\n"

        _collect_admissibility_snapshot(
            state,
            action_id="environment_check",
            existing_allowed=bool(state.get("can_proceed_farming")),
            existing_decision="can_proceed_farming",
            decision_source="environment_check",
            reasons=[f"作业阶段={operation_stage}"],
            source_fields=["can_proceed_farming", "corrected_data"],
        )

        return result

    except Exception as e:
        state["can_proceed_farming"] = False
        state["needs_farming_decision"] = False

        operation_stage = state.get("plan_operation_type", state.get("operation_type", ""))

        _collect_admissibility_snapshot(
            state,
            action_id="environment_check",
            existing_allowed=False,
            existing_decision="environment_check_failed",
            decision_source="environment_check",
            reasons=[f"环境检测异常: {str(e)}"],
            source_fields=["can_proceed_farming", "needs_farming_decision"],
            environment_allowed=False,
        )

        error_msg = f"Environment Agent 执行失败: {str(e)}"
        if "采收" in operation_stage:
            error_msg += "\n采收作业建议：请检查采收状态配置和环境数据生成功能"
        else:
            error_msg += "\n建议：请检查环境数据生成和environment_agent配置"

        return error_msg

def query_agent_execution(state: MasterState) -> str:
    try:
        query_graph = create_query_agent()

        crop_type = get_crop_type()
        planting_date = state.get("field_management_start_date", state.get("current_date", ""))

        farm_result = state.get("farm_result", {})
        if farm_result:
            pass

        operation_type = state.get("operation_type", "")
        current_date = state.get("current_date", "")

        if operation_type == "作物采收":
            query_input = f"""
            作物类型: {crop_type}
            定植日期: {planting_date}
            当前日期: {current_date}
            作业类型: {operation_type}
            查询重点: 市场需求量、价格走势、供需状况、最佳采收时机
            """
        else:
            query_input = f"""
            作物类型: {crop_type}
            定植日期: {planting_date}
            当前日期: {current_date}
            作业类型: {operation_type or "田间管理"}
            查询重点: 病虫害风险、营养缺失分析、预防措施建议
            """

        query_input_state = {
            "input": query_input.strip(),
            "output": "",
            "crop_info": {},
            "growth_stage": {},
            "query_sources": [],
            "disease_risks": {},
            "nutrition_needs": {},
            "market_demand": {},
            "prevention_recommendations": {},
            "plan": [],
            "current_step": 0,
            "plan_complete": False,
            "execution_results": [],
            "current_date": state.get("current_date", ""),
            "operation_type": state.get("operation_type", ""),
        }

        query_input_state = _typed_read_before_invoke(state, "query", query_input_state)

        _query_block = _typed_read_strict_block(state, "query")
        if _query_block is not None:
            state["typed_read_blocked_role"] = "query"
            return f"=== Query Agent 已阻断 ===\n严格类型读检未通过：{_query_block}\n"

        query_result = query_graph.invoke(query_input_state)
        state["query_sources"] = query_result.get("query_sources", [])
        if query_result.get("evidence_unavailable"):
            state.update(query_report="", spray_decision={}, harvest_decision={}, fitted_spray_data={},
                         preventive_spray_result={}, fitted_harvest_data={}, needs_farming_decision=False,
                         can_proceed_farming=False, needs_environment_check=False)
            state["query_result"] = query_result
            state["market_demand"] = {}
            return "当前评估日期缺少可核验的检索依据，等待补充资料。"

        query_report = ''
        market_demand_data = None

        execution_results = query_result.get('execution_results', [])
        for exec_result in execution_results:
            if exec_result.get('step') == 'final_report':
                query_report = exec_result.get('result', '')
                break

        if operation_type == "作物采收":
            market_demand_data = query_result.get('market_demand', {})
            if market_demand_data:
                state["market_demand"] = market_demand_data

        if not query_report:
            query_report = query_result.get('output', '')

        state["query_report"] = query_report
        state["query_result"] = query_result
        result = f"=== Query Agent 执行结果 ===\n"
        result += f"作业类型: {operation_type or '田间管理'}\n"
        result += f"已生成作物报告 (字符数: {len(query_report)})\n"
        result += f"作物类型: {crop_type}\n"
        result += f"定植日期: {planting_date}\n"

        if operation_type == "作物采收" and market_demand_data:
            result += f"市场需求数据: 已获取并存储\n"
            if market_demand_data.get('success'):
                web_info = market_demand_data.get('web_market_info', {})
                search_count = web_info.get('search_results_count', 0)
                result += f"搜索结果: {search_count}条市场信息\n"

        return result

    except Exception as e:
        error_msg = f"Query Agent 执行失败: {str(e)}"

        operation_type = state.get("operation_type", "")
        if operation_type == "作物采收":
            error_msg += "\n采收作业建议：请检查网络连接，或使用本地市场数据"
        else:
            error_msg += "\n田间管理建议：请检查作物信息和日期参数"

        return error_msg

def decision_agent_execution(state: MasterState) -> str:
    try:
        operation_type = state.get("operation_type", "")
        plan_operation_type = state.get("plan_operation_type", "")

        if "采收" in operation_type or "采收" in plan_operation_type:
            result = harvest_decision_execution(state)
            return result
        else:
            return spray_decision_execution(state)

    except Exception as e:
        operation_type = state.get("operation_type", "")
        if "采收" in operation_type:
            error_msg = f"采收决策执行失败: {str(e)}"
            error_msg += "\n建议：请检查天气数据、采收建议和市场需求数据是否完整"
            return error_msg
        else:
            return f"喷洒决策执行失败: {str(e)}"

def spray_decision_execution(state: MasterState) -> str:
    try:
        query_report = state.get("query_report", "")
        if not query_report:
            return "Decision Agent跳过: 未找到Query Agent报告"

        decision_graph = create_decision_agent()

        crop_type = get_crop_type()
        planting_date = state.get("field_management_start_date", state.get("current_date", ""))

        decision_input_state = {
            "input": "分析天气和作物状况，判定喷洒需求",
            "plot_detections": plot_detections(state["current_date"]),
            "output": "",
            "weather_forecast": "",
            "query_report": query_report,
            "spray_decision": {},
            "plan": [],
            "current_step": 0,
            "plan_complete": False,
            "execution_results": [],
            "crop_type": crop_type,
            "planting_date": planting_date,
            "current_date": state["current_date"],
        }

        decision_input_state = _typed_read_before_invoke(state, "decision", decision_input_state)

        _dec_block = _typed_read_strict_block(state, "decision")
        if _dec_block is not None:
            state["typed_read_blocked_role"] = "decision"
            return f"=== Decision Agent 已阻断 ===\n严格类型读检未通过：{_dec_block}\n"

        decision_result = decision_graph.invoke(decision_input_state)

        spray_decision = decision_result.get('spray_decision', {})
        if not isinstance(spray_decision, dict) or type(spray_decision.get("need_spray")) is not bool:
            state["spray_decision"] = {}
            state["can_proceed_farming"] = False
            state["needs_farming_decision"] = False
            return "缺少有效喷洒决策，等待补充依据。"

        state["spray_decision"] = spray_decision
        state.update(matched_plots={}, field_observations={}, fitted_spray_data={})

        result = f"=== Decision Agent 执行结果 ===\n"
        result += f"决策结果: {'需要喷洒' if spray_decision.get('need_spray') else '不需要喷洒'}\n"
        result += f"喷洒类型: {spray_decision.get('spray_type', 'N/A')}\n"
        result += f"置信度: {spray_decision.get('confidence', 'N/A')}\n"

        reasons = spray_decision.get('reasons', [])
        if reasons:
            result += "主要原因:\n"
            for i, reason in enumerate(reasons[:3], 1):
                result += f"  {i}. {reason}\n"

        return result

    except Exception as e:
        return f"喷洒决策执行失败: {str(e)}"

def harvest_decision_execution(state: MasterState) -> str:
    try:
        if (state.get("query_result") or {}).get("evidence_unavailable"):
            state.update(harvest_decision={}, fitted_harvest_data={}, needs_environment_check=False,
                         needs_farming_decision=False, can_proceed_farming=False)
            return "缺少对应决策日的检索依据，暂停采收决策。"
        weather_forecast = state.get("weather_forecast", "")
        harvest_advice = state.get("farm_result", {}).get("harvest_advice", "")
        market_demand_report = state.get("query_report", "")

        market_demand_data = state.get("market_demand", {})
        if market_demand_data and market_demand_data.get('report'):
            market_demand_report = market_demand_data['report']

        decision_graph = create_decision_agent()

        decision_input_state = {
            "input": "分析天气、采收注意事项和市场需求情况，判定采收策略",
            "operation_type": "作物采收",
            "output": "",
            "weather_forecast": weather_forecast,
            "harvest_advice": harvest_advice,
            "market_demand_report": market_demand_report,
            "harvest_decision": {},
            "plan": [],
            "current_step": 0,
            "plan_complete": False,
            "execution_results": [],
            "crop_type": get_crop_type(),
            "planting_date": state.get("field_management_start_date", state.get("current_date", "")),
            "current_date": state["current_date"]
        }

        decision_input_state = _typed_read_before_invoke(state, "decision", decision_input_state)

        _hdec_block = _typed_read_strict_block(state, "decision")
        if _hdec_block is not None:
            state["typed_read_blocked_role"] = "decision"
            return f"=== Decision Agent 已阻断 ===\n严格类型读检未通过：{_hdec_block}\n"

        decision_result = decision_graph.invoke(decision_input_state)

        harvest_decision = decision_result.get('harvest_decision', {})
        if not isinstance(harvest_decision, dict) or harvest_decision.get("harvest_strategy") not in (
                "normal", "wait", "urgent"):
            state["harvest_decision"] = {}
            state["can_proceed_farming"] = False
            state["needs_environment_check"] = False
            state["needs_farming_decision"] = False
            return "缺少有效采收决策，等待补充依据。"

        state["harvest_decision"] = harvest_decision
        state.update(matched_plots={}, field_observations={}, fitted_harvest_data={})
        state["can_proceed_farming"] = False

        result = f"=== Decision Agent 执行结果 ===\n"
        result += f"决策类型: 采收决策\n"

        strategy_map = {
            "urgent": "抢收",
            "wait": "等待",
            "normal": "正常采收"
        }
        strategy = harvest_decision.get('harvest_strategy', 'normal')
        strategy_cn = strategy_map.get(strategy, strategy)

        result += f"采收策略: {strategy_cn}\n"
        result += f"置信度: {harvest_decision.get('confidence', 'N/A')}\n"

        reasons = harvest_decision.get('reasons', [])
        if reasons:
            result += "主要原因:\n"
            for i, reason in enumerate(reasons[:3], 1):
                result += f"  {i}. {reason}\n"

        if strategy == 'wait':
            state["needs_return_tasks"] = True
            state["needs_farming_decision"] = False
            state["needs_environment_check"] = False
            state["can_proceed_farming"] = False
            result += f"将在下一步骤中自动转换到田间管理作业\n"
        elif strategy == 'urgent':
            state["needs_return_tasks"] = False
            state["needs_environment_check"] = False
            state["needs_farming_decision"] = True
            state["can_proceed_farming"] = False
            result += f"直接继续执行作物采收作业流程\n"
        else:
            state["needs_return_tasks"] = False

            state["needs_environment_check"] = bool(state.get("is_work_date"))
            state["needs_farming_decision"] = False

            if "采收" not in state.get("operation_type", ""):
                state["operation_type"] = "作物采收"
            if "采收" not in state.get("plan_operation_type", ""):
                state["plan_operation_type"] = "作物采收"

            result += f"直接继续执行作物采收作业流程\n"

        return result

    except Exception as e:
        error_msg = f"采收决策执行失败: {str(e)}"
        error_msg += "\n建议：请检查天气数据、采收建议和市场需求数据是否完整"
        return error_msg

def return_tasks_execution(state: MasterState) -> str:
    try:
        current_date = state["current_date"]

        harvest_decision = state.get("harvest_decision", {})
        is_urgent = is_urgent_harvest_strategy(harvest_decision, "return_tasks_execution")

        if is_urgent:
            result = f"=== Return tasks 跳过 ===\n"
            result += f"原因: 检测到抢收决策，跳过Return tasks流程\n"
            result += f"将继续执行作物采收作业\n"
            return result

        result = f"=== Return tasks 执行结果 ===\n"
        result += f"成功从作物采收转换到田间管理作业流程\n"

        old_operation_type = state.get("operation_type", "")
        _orig_harvest_decision = dict(state.get("harvest_decision", {}) or {})
        _orig_strategy = _orig_harvest_decision.get("harvest_strategy", "")
        _old_operation_stage = "作物采收"
        _new_operation_stage = "田间管理"

        state["operation_type"] = "田间管理"
        state["plan_operation_type"] = "田间管理"

        harvest_fields_to_reset = [
            "harvest_decision", "fitted_harvest_data",
            "market_demand", "harvest_status_safety",
            "harvest_status_updates", "weather_forecast", "weather_info"
        ]

        for field in harvest_fields_to_reset:
            if field in state:
                if field in ["harvest_decision", "fitted_harvest_data", "market_demand", "harvest_status_safety"]:
                    state[field] = {}
                else:
                    state[field] = ""

        if not state.get("field_management_phase"):
            state["field_management_phase"] = "常规管理"

        if "days_since_planting" in state:
            del state["days_since_planting"]

        state["is_from_return_tasks"] = True

        result += f"状态转换完成，已重新生成田间管理执行计划\n"

        new_input = f"{current_date}进行田间管理作业(从采收转回)"
        state["input"] = new_input

        state["current_step"] = -1
        state["plan_complete"] = False
        state["execution_results"] = []

        state["needs_environment_check"] = True
        state["needs_farming_decision"] = True
        state["needs_preventive_spray"] = False

        try:
            from Agents.farm_agent import data_record_tool

            work_date = state.get('suggested_work_date', '') or state['current_date']

            record_input = f"{work_date},田间管理,10"
            data_record_result = data_record_tool.invoke({"record_info": record_input, "input_date": current_date})

            result += f"作业记录已同步更新\n"

        except Exception as e:
            result += f"更新作业记录失败: {e}\n"
            result += f"建议：手动检查作业记录的一致性\n"

        _rt_allowed = _orig_strategy == "wait"
        _collect_admissibility_snapshot(
            state,
            action_id="return_tasks",
            existing_allowed=_rt_allowed,
            existing_decision="return_to_field_management",
            decision_source="return_tasks",
            reasons=[
                "采收决策为等待，转回田间管理",
                f"阶段转移: {_old_operation_stage} -> {_new_operation_stage}",
                f"原采收策略: {_orig_strategy or '未知'}",
            ],
            source_fields=[
                "operation_type", "plan_operation_type", "needs_farming_decision",
                "operation_stage",
            ],
        )

        return result

    except Exception as e:
        _collect_admissibility_snapshot(
            state,
            action_id="return_tasks",
            existing_allowed=False,
            existing_decision="return_tasks_failed",
            decision_source="return_tasks",
            reasons=[f"Return tasks异常: {str(e)}"],
            source_fields=["operation_type", "plan_operation_type"],
        )
        error_msg = f"Return tasks执行失败: {str(e)}"
        error_msg += "\n建议：请检查状态转换逻辑和计划生成流程"
        return error_msg

def prompt_generation_agent_execution(state: MasterState) -> str:
    """Record observations separately from supplementary estimates. Never rewrite source values."""
    from Agents.prompt_generation_agent import plot_observations, required_fields, numeric
    stage = _normalize_operation_stage(state.get("plan_operation_type"), state.get("operation_type"))
    is_harvest = stage == "作物采收"
    state.update(can_proceed_farming=False, needs_farming_decision=False,
                 fitted_harvest_data={}, fitted_spray_data={}, matched_plots={}, field_observations={})
    try:
        observations = plot_observations({p: get_environment_options(p) for p in range(1, get_plot_count() + 1)})
        if not observations:
            return "缺少地块观测，待补充。"
        state["field_observations"] = observations
        inputs = _typed_read_before_invoke(state, "prompt_generation", {
            "current_date": state["current_date"], "operation_type": stage,
            "objective": state.get("input", ""), "observations": observations,
            "neighbors": state.get("plot_neighbors", {}), "history": state.get("plot_history", {})})
        if _typed_read_strict_block(state, "prompt_generation") is not None:
            return "地块证据读取未通过。"
        report = create_prompt_generation_agent().invoke(inputs)
        matched, fitted = {}, {}
        for plot, observed in observations.items():
            values, additions = {}, {}
            for field in required_fields(stage):
                value = observed.get(field)
                if value is None:
                    estimate = report.get("fitted", {}).get(plot, {}).get(field, {})
                    if (estimate.get("reliability") != "fitted" or not estimate.get("provenance")
                            or estimate.get("as_of") != state["current_date"]):
                        break
                    value = numeric(field, estimate.get("value"))
                    if value is None:
                        break
                    additions[field] = estimate
                values[field] = value
            else:
                matched[plot] = values
                if additions:
                    fitted[plot] = additions
        state["matched_plots"] = matched
        state["fitted_harvest_data" if is_harvest else "fitted_spray_data"] = fitted
        state["can_proceed_farming"] = bool(matched) and state.get("is_work_date") is True
        state["needs_farming_decision"] = state["can_proceed_farming"]
        return (f"已核对 {len(observations)} 个地块，{len(matched)} 个具备所需观测，"
                f"其中 {len(fitted)} 个使用有来源的补充值。\n" + report.get("output", ""))
    except Exception as exc:
        return f"地块数据匹配失败，暂停调度。{exc}"


def _assess_round(state, mgr):
    if state.get("harvest_decision") or state.get("fitted_harvest_data"):
        operation_type = "作物采收"
    else:
        operation_type = state.get("plan_operation_type", state.get("operation_type", ""))

    if "田间管理" in operation_type:
        from shared_state.executability import record_at
        day = state["current_date"]
        detections = plot_detections(day)
        state["plot_detections"] = detections
        prior = record_at(mgr.shared_state, "C.raw.plot_detections")
        if (detections or prior) and (not prior or prior.available_from != day or prior.value != detections):
            if not mgr.transition_evidence({"plot_detections": detections, "as_of": day},
                                           source_agent="environment"):
                raise RuntimeError("地块病害观测未能写入当前证据快照")
    task_types = _derive_round_task_types(state, operation_type)
    scope = _derive_round_plot_areas(state, operation_type)
    _no_task_round = scope == []
    plots = [p for p, _ in scope] if scope else None
    actions = [] if _no_task_round else (_derive_round_action_set(state, operation_type, task_types, plots) or [])
    actions = [a for a in actions if a["plot_id"] is not None]
    judgments = _maintain_candidates(state, operation_type, actions, mgr)
    admitted = [a for a in actions if judgments.get(f"{a['plot_id']}:{a['task_type']}", {}).get("adm")]
    return operation_type, _no_task_round, judgments, admitted


def farming_decision_execution(state: MasterState) -> str:
    try:
        result = f"=== 最终农机决策 ===\n"

        state['alns_channel_failed'] = False
        state['alns_allocation_applied'] = False
        state["is_work_scheduled"] = False
        state["round_action_set"] = []
        state["admissibility_per_action"] = {}
        state["admissibility_gamma"] = 0
        state["admissibility_result"] = False

        _typed_read_before_invoke(state, "farming_decision", {})

        if state.get("typed_read_check_strict") and not state.get(
            "typed_read_check_passed", True
        ):
            _tr_reason = state.get("typed_read_check_reason", "typed read-check failed")
            state["alns_channel_failed"] = True
            state["is_work_scheduled"] = False
            if state.get("work_status") == "in_progress":
                state["work_status"] = "pending"
            state["work_not_scheduled_reason"] = f"严格类型读检未通过：{_tr_reason}"
            try:
                _collect_admissibility_snapshot(
                    state,
                    action_id="farming_decision",
                    existing_allowed=False,
                    existing_decision="typed_read_check_failed",
                    decision_source="farming_decision",
                    reasons=[f"严格类型读检未通过: {_tr_reason}"],
                    source_fields=["typed_read_check_passed"],
                    strict_admission=True,
                )
                from shared_state.manager import get_current_manager
                _tr_mgr = get_current_manager()
                if _tr_mgr is not None:
                    _tr_mgr.bind_pending_gamma(0, action_id="farming_decision")
            except Exception:
                pass
            result += f"\n严格类型读检未通过，已阻断本轮农机决策：{_tr_reason}\n"
            return result

        mgr = _get_ss_manager(state)
        if mgr is None:
            return result + "共享状态不可用，无法生成执行请求。"
        operation_type, _no_task_round, judgments, admitted = _assess_round(state, mgr)
        _gate_allowed = bool(admitted)
        state["round_action_set"] = admitted
        state["admissibility_per_action"] = judgments
        state["admissibility_gamma"] = int(_gate_allowed)
        state["admissibility_result"] = _gate_allowed
        state["admissibility_snapshot"] = {"action_id": "farming_decision", "gamma": int(_gate_allowed),
                                            "per_action": judgments, "source_fields": ["T.judgments"]}
        mgr.bind_pending_gamma(int(_gate_allowed), action_id="farming_decision")

        if _no_task_round:
            result += f"\n作业类型: {operation_type}\n"
            result += "准入判定：本阶段所有地块本轮已无待作业任务，跳过ALNS调度。\n"
            return result

        if not _gate_allowed:
            result += f"\n作业类型: {operation_type}\n"
            result += "准入判定：当前状态未满足农机作业条件，跳过ALNS调度。\n"
            return result

        result += f"\n作业类型: {operation_type}\n"

        if "田间管理" not in operation_type:
            result += f"作业日期: {state.get('suggested_work_date') or state.get('target_date', 'N/A')}\n"

        if state.get("matched_plots"):
            result += "采用本轮地块观测与有来源的补充值，原始观测保持不变。\n"
        else:
            result += wait_for_environment_config_update(state) + "\n"
        adjustment = apply_environment_adjustments()
        if adjustment["success"]:
            result += get_adjustment_report()
        else:
            result += "\n".join(adjustment["errors"]) + "\n"
        if "田间管理" in operation_type:
            result += schedule_field_management(state) + "\n"
        elif "采收" in operation_type:
            result += schedule_harvest(state) + "\n"
        else:
            result += schedule_tillage_and_sowing(state) + "\n"

        _alns_channel_failed = bool(state.get("alns_channel_failed"))
        _alns_allocation_applied = bool(state.get("alns_allocation_applied"))

        if _alns_allocation_applied and not _alns_channel_failed:
            state["work_status"] = "in_progress"
            state["work_start_date"] = state["current_date"]
            state["is_work_scheduled"] = True
        else:
            state["is_work_scheduled"] = False
            if state.get("work_status") == "in_progress":
                state["work_status"] = "pending"
            if _alns_channel_failed:
                _reason = "ALNS 请求通道失败，本轮调度未启动"
            elif not _alns_allocation_applied:
                _reason = "ALNS 未产生通过校验的有效分配，作业未标记为已调度"
            else:
                _reason = "本轮未产生有效分配，作业未标记为已调度"
            state["work_not_scheduled_reason"] = _reason
            result += f"\n{_reason}\n"


        return result

    except Exception as e:
        operation_type = state.get("plan_operation_type", state.get("operation_type", ""))

        try:
            _collect_admissibility_snapshot(
                state,
                action_id="farming_decision",
                existing_allowed=False,
                existing_decision="farming_decision_failed",
                decision_source="farming_decision",
                reasons=[f"农机决策异常: {str(e)}"],
                source_fields=["needs_farming_decision"],
            )
            from shared_state.manager import get_current_manager
            _err_mgr = get_current_manager()
            if _err_mgr is not None:
                _err_mgr.bind_pending_gamma(0, action_id="farming_decision")
        except Exception:
            pass

        error_msg = f"农机决策失败: {str(e)}"
        if "采收" in operation_type:
            error_msg += "\n采收作业建议：请检查采收农机决策系统(Shou.py)和采收状态数据"
        else:
            error_msg += "\n建议：请检查农机决策系统配置和环境数据"

        return error_msg

def wait_for_environment_config_update(state: MasterState) -> str:
    result = f"{'=' * 50}\n"
    result += f"【环境与土壤参数配置】\n"
    result += f"日期: {state['current_date']}\n"
    result += f"{'=' * 50}\n"

    try:
        import farm_inputs.farm_resources_config as farm_resources_config

        print("\n正在准备重新加载环境参数配置...")

        importlib.reload(farm_resources_config)
        result += "环境参数配置已重新加载，继续运行农机决策系统..."

    except Exception as e:
        result += f"读取环境配置失败: {e}\n使用默认配置继续..."

    result += f"\n{'=' * 50}"
    return result

def schedule_field_management(state: MasterState) -> str:
    result = f"{'=' * 50}\n"
    result += f"作业时间: {_planning_time(state).strftime('%Y-%m-%d %H:%M:%S')}\n"
    result += f"{'=' * 50}\n"

    try:
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        guan_path = os.path.join(project_root, "scheduling", "Guan.py")

        planning_datetime = _planning_time(state).strftime("%Y-%m-%d %H:%M:%S")

        unique_session_id = int(time.time())
        state['current_session_id'] = unique_session_id
        _bind_ss_session(state, unique_session_id)

        harvest_decision = state.get("harvest_decision", {})
        is_urgent_harvest = is_urgent_harvest_strategy(harvest_decision)
        needs_preventive_spray = state.get("needs_preventive_spray", False)
        spray_decision = state.get("spray_decision", {})
        is_spray_urgent = needs_preventive_spray and spray_decision.get("need_spray", False)
        operation_scenario = 'urgent' if (is_urgent_harvest or is_spray_urgent) else 'routine'
        scenario_cn = '紧急' if operation_scenario == 'urgent' else '常规'
        result += f"作业场景判断: {scenario_cn} ({operation_scenario})\n"

        cmd = [
            sys.executable,
            guan_path,
            "--planning-date", planning_datetime,
            "--session-id", str(unique_session_id),
            "--operation-scenario", operation_scenario
        ]

        _alns_req_path, _alns_res_path = _write_alns_request(
            state, unique_session_id, "田间管理"
        )
        if not (_alns_req_path and _alns_res_path):
            _log_alns_channel_event(
                "subprocess_skip", unique_session_id, "田间管理",
                reason="alns request write failed; skip ungated subprocess",
            )
            state['alns_channel_failed'] = True
            result += "\nALNS 请求写入失败，已跳过本轮田间管理调度（避免不受共享状态门控运行）\n"
            return result
        cmd += ["--shared-state-request", _alns_req_path,
                "--shared-state-result", _alns_res_path]

        result += f"使用会话ID: {unique_session_id}\n"

        subprocess_result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=300,
            encoding='utf-8',
            cwd=project_root
        )

        if subprocess_result.returncode == 0:
            result += f"输出:\n{subprocess_result.stdout}\n"

            extract_geng_zhong_end_date(state, subprocess_result.stdout)

        else:
            result += f"\n田间管理农机决策系统失败，退出码: {subprocess_result.returncode}\n"
            if subprocess_result.stderr:
                result += f"错误信息: {subprocess_result.stderr}\n"
            if subprocess_result.stdout:
                result += f"输出信息: {subprocess_result.stdout}\n"

            extract_geng_zhong_end_date(state, subprocess_result.stdout if subprocess_result.stdout else "")

        _read_alns_result(state, unique_session_id, _alns_res_path, "田间管理")

    except subprocess.TimeoutExpired:
        result += f"\n田间管理农机决策系统超时\n"

        current_date_str = state['current_date']
        state['geng_zhong_end_date'] = f"{current_date_str} 20:00"
    except Exception as e:
        result += f"\n触发田间管理农机决策系统失败: {e}\n"

        current_date_str = state['current_date']
        state['geng_zhong_end_date'] = f"{current_date_str} 20:00"

    return result

def schedule_tillage_and_sowing(state: MasterState) -> str:
    result = f"{'=' * 50}\n"
    result += f"作业时间: {_planning_time(state).strftime('%Y-%m-%d %H:%M:%S')}\n"
    result += f"{'=' * 50}\n"

    try:
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        geng_zhong_path = os.path.join(project_root, "scheduling", "Geng_Zhong.py")

        planning_datetime = _planning_time(state).strftime("%Y-%m-%d %H:%M:%S")

        unique_session_id = int(time.time())
        state['current_session_id'] = unique_session_id
        _bind_ss_session(state, unique_session_id)

        harvest_decision = state.get("harvest_decision", {})
        is_urgent_harvest = is_urgent_harvest_strategy(harvest_decision)
        needs_preventive_spray = state.get("needs_preventive_spray", False)
        spray_decision = state.get("spray_decision", {})
        is_spray_urgent = needs_preventive_spray and spray_decision.get("need_spray", False)
        operation_scenario = 'urgent' if (is_urgent_harvest or is_spray_urgent) else 'routine'
        scenario_cn = '紧急' if operation_scenario == 'urgent' else '常规'
        result += f"作业场景判断: {scenario_cn} ({operation_scenario})\n"

        cmd = [
            sys.executable,
            geng_zhong_path,
            "--planning-date", planning_datetime,
            "--session-id", str(unique_session_id),
            "--operation-scenario", operation_scenario
        ]

        _alns_req_path, _alns_res_path = _write_alns_request(
            state, unique_session_id, "耕整播种"
        )
        if not (_alns_req_path and _alns_res_path):
            _log_alns_channel_event(
                "subprocess_skip", unique_session_id, "耕整播种",
                reason="alns request write failed; skip ungated subprocess",
            )
            state['alns_channel_failed'] = True
            result += "\nALNS 请求写入失败，已跳过本轮耕整播种调度（避免不受共享状态门控运行）\n"
            return result
        cmd += ["--shared-state-request", _alns_req_path,
                "--shared-state-result", _alns_res_path]

        result += f"使用会话ID: {unique_session_id}\n"

        subprocess_result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=300,
            encoding='utf-8',
            cwd=project_root
        )

        if subprocess_result.returncode == 0:
            result += f"输出:\n{subprocess_result.stdout}\n"

            extract_geng_zhong_end_date(state, subprocess_result.stdout)

        else:
            result += f"\n农机决策系统失败，退出码: {subprocess_result.returncode}\n"
            if subprocess_result.stderr:
                result += f"错误信息: {subprocess_result.stderr}\n"
            if subprocess_result.stdout:
                result += f"输出信息: {subprocess_result.stdout}\n"

            extract_geng_zhong_end_date(state, subprocess_result.stdout if subprocess_result.stdout else "")

        _read_alns_result(state, unique_session_id, _alns_res_path, "耕整播种")

    except subprocess.TimeoutExpired:
        result += f"\n农机决策系统超时\n"

        current_date_str = state['current_date']
        state['geng_zhong_end_date'] = f"{current_date_str} 20:00"
    except Exception as e:
        result += f"\n触发农机决策系统失败: {e}\n"

        current_date_str = state['current_date']
        state['geng_zhong_end_date'] = f"{current_date_str} 20:00"

    return result

def schedule_harvest(state: MasterState) -> str:
    result = f"{'=' * 50}\n"
    result += f"作业时间: {_planning_time(state).strftime('%Y-%m-%d %H:%M:%S')}\n"
    result += f"{'=' * 50}\n"

    try:
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        shou_path = os.path.join(project_root, "scheduling", "Shou.py")

        planning_datetime = _planning_time(state).strftime("%Y-%m-%d %H:%M:%S")

        unique_session_id = int(time.time())
        state['current_session_id'] = unique_session_id
        _bind_ss_session(state, unique_session_id)

        harvest_decision = state.get("harvest_decision", {})
        is_urgent_harvest = is_urgent_harvest_strategy(harvest_decision)
        needs_preventive_spray = state.get("needs_preventive_spray", False)
        spray_decision = state.get("spray_decision", {})
        is_spray_urgent = needs_preventive_spray and spray_decision.get("need_spray", False)
        operation_scenario = 'urgent' if (is_urgent_harvest or is_spray_urgent) else 'routine'
        scenario_cn = '紧急' if operation_scenario == 'urgent' else '常规'
        result += f"作业场景判断: {scenario_cn} ({operation_scenario})\n"

        cmd = [
            sys.executable,
            shou_path,
            "--planning-date", planning_datetime,
            "--session-id", str(unique_session_id),
            "--operation-scenario", operation_scenario
        ]

        _alns_req_path, _alns_res_path = _write_alns_request(
            state, unique_session_id, "作物采收"
        )
        if not (_alns_req_path and _alns_res_path):
            _log_alns_channel_event(
                "subprocess_skip", unique_session_id, "作物采收",
                reason="alns request write failed; skip ungated subprocess",
            )
            state['alns_channel_failed'] = True
            result += "\nALNS 请求写入失败，已跳过本轮作物采收调度（避免不受共享状态门控运行）\n"
            return result
        cmd += ["--shared-state-request", _alns_req_path,
                "--shared-state-result", _alns_res_path]

        result += f"使用会话ID: {unique_session_id}\n"

        process_result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=300,
            encoding='utf-8',
            cwd=project_root,
        )

        if process_result.returncode == 0:
            result += f"输出:\n{process_result.stdout}\n"

            extract_geng_zhong_end_date(state, process_result.stdout)
        else:
            result += f"错误信息:\n{process_result.stderr}\n"

            extract_geng_zhong_end_date(state, process_result.stdout if process_result.stdout else "")

        _read_alns_result(state, unique_session_id, _alns_res_path, "作物采收")

    except subprocess.TimeoutExpired:
        result += f"采收农机决策超时（5分钟限制）\n"
    except Exception as e:
        result += f"采收农机决策异常: {str(e)}\n"

    return result

def extract_geng_zhong_end_date(state: MasterState, output: str):
    try:
        datetime_patterns = [
            r'运行结束[日期时间]*[:：]\s*(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2})(?::\d{2})?',
            r'结束[日期时间]*[:：]\s*(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2})(?::\d{2})?',
            r'最终[日期时间]*[:：]\s*(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2})(?::\d{2})?',
            r'(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2})(?::\d{2})?\s*结束',
            r'(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2})(?::\d{2})?'
        ]

        for pattern in datetime_patterns:
            matches = re.findall(pattern, output)
            if matches:
                date_str, hour_str, minute_str = matches[-1]
                try:
                    state['geng_zhong_end_date'] = f"{date_str} {hour_str}:{minute_str}"
                    return
                except ValueError:
                    continue

        date_only_patterns = [
            r'运行结束日期[:：]\s*(\d{4}-\d{2}-\d{2})',
            r'结束日期[:：]\s*(\d{4}-\d{2}-\d{2})',
            r'最终日期[:：]\s*(\d{4}-\d{2}-\d{2})',
            r'(\d{4}-\d{2}-\d{2})\s*结束',
            r'(\d{4}-\d{2}-\d{2})'
        ]

        for pattern in date_only_patterns:
            matches = re.findall(pattern, output)
            if matches:
                end_date_str = matches[-1]
                try:
                    state['geng_zhong_end_date'] = f"{end_date_str} 20:00"
                    return
                except ValueError:
                    continue

        current_date_str = state['current_date']
        state['geng_zhong_end_date'] = f"{current_date_str} 20:00"

    except Exception as e:
        print(f"提取农机决策系统结束时间失败: {e}")

        current_date_str = state['current_date']
        state['geng_zhong_end_date'] = f"{current_date_str} 20:00"

def result_summary_execution(state: MasterState) -> str:
    try:
        result = f"=== 任务规划总Agent 执行汇总 ===\n"
        result += f"原始任务: {state['input']}\n"
        result += f"执行日期: {state['current_date']}\n\n"

        completed_steps = []
        skipped_steps = []

        for step_result in state["execution_results"]:
            step_name = step_result["step"]
            step_desc = step_result["description"]

            if "跳过" in step_result["result"]:
                skipped_steps.append(f"  {step_desc}")
            else:
                completed_steps.append(f"  {step_desc}")

        result += f"已完成步骤 ({len(completed_steps)}):\n"
        result += "\n".join(completed_steps) + "\n\n"

        if skipped_steps:
            result += f"跳过步骤 ({len(skipped_steps)}):\n"
            result += "\n".join(skipped_steps) + "\n\n"

        daily_summary_result = daily_summary(state)
        result += daily_summary_result

        return result

    except Exception as e:
        return f"结果汇总失败: {str(e)}"

def count_completed_harvest_plots(state: MasterState) -> tuple:
    import re
    import pymysql
    from Agents.farm_agent import get_db_config, get_cached_task_cancellation_summary

    completed_plots = set()
    historical_plots = set()
    current_plots = set()

    try:
        db_config = get_db_config()
        conn = pymysql.connect(**db_config)
        cursor = conn.cursor()

        end = exclusive_end(state["current_date"])
        cursor.execute("SELECT id FROM sessions_S WHERE id != %s AND start_time < %s ORDER BY start_time",
                       (state.get("current_session_id", 0), end))

        historical_sessions = cursor.fetchall()

        for (session_id,) in historical_sessions:
            cursor.execute('''
                SELECT content FROM logs_S
                WHERE session_id = %s AND timestamp < %s
                ORDER BY timestamp
            ''', (session_id, end))

            logs = cursor.fetchall()
            capturing = False

            for (content,) in logs:
                if "=== 完成作业的地块 ===" in content:
                    capturing = True
                    continue
                if capturing and "===" in content:
                    break
                if capturing:
                    plot_match = re.search(r'地块\s+(\d+):', content)
                    if plot_match:
                        plot_id = int(plot_match.group(1))
                        historical_plots.add(plot_id)
                        completed_plots.add(plot_id)

        conn.close()

        task_summary = get_cached_task_cancellation_summary(state.get("current_date"))
        if task_summary and task_summary.get('content'):
            content = task_summary['content']

            if "=== 完成作业的地块 ===" in content:
                lines = content.split('\n')
                capturing = False
                for line in lines:
                    if "=== 完成作业的地块 ===" in line:
                        capturing = True
                        continue
                    if capturing and "===" in line:
                        break
                    if capturing:
                        plot_match = re.search(r'地块\s+(\d+):', line)
                        if plot_match:
                            plot_id = int(plot_match.group(1))
                            current_plots.add(plot_id)
                            completed_plots.add(plot_id)

        return historical_plots, current_plots, len(completed_plots)

    except Exception as e:
        print(f"统计完成地块数失败: {e}")
        return set(), set(), 0

def daily_summary(state: MasterState) -> str:
    try:
        current_date = state['current_date']
        if state.get('geng_zhong_end_date'):
            geng_zhong_date_str = state['geng_zhong_end_date'].split(' ')[0]

            if geng_zhong_date_str == current_date:
                summary_date_str = geng_zhong_date_str
            else:
                summary_date_str = current_date
        else:
            summary_date_str = current_date

        result = f"\n=== 每日总结 [{summary_date_str}] ===\n"

        operation_type = state.get('operation_type', '未确定')
        plan_operation_type = state.get('plan_operation_type', '')
        if "田间管理" not in operation_type and "作物采收" not in operation_type and "田间管理" not in plan_operation_type and "作物采收" not in plan_operation_type:
            result += f"建议作业日期: {state.get('suggested_work_date', '未确定')}\n"

        result += f"作业类型: {operation_type}\n"

        try:
            state_consistency_note = ""

            harvest_decision = state.get("harvest_decision", {})
            if harvest_decision and "田间管理" in operation_type:
                state_consistency_note = ""

            days_since_planting = 0
            field_management_start_date = state.get("field_management_start_date", "")
            if field_management_start_date:
                try:
                    from datetime import datetime
                    from farm_inputs.farm_resources_config import get_harvest_threshold_days

                    planting_dt = datetime.strptime(field_management_start_date, "%Y-%m-%d")
                    current_dt = datetime.strptime(state["current_date"], "%Y-%m-%d")
                    days_since_planting = (current_dt - planting_dt).days

                    crop_type = get_crop_type()
                    threshold_days = get_harvest_threshold_days(crop_type)

                    if "田间管理" in operation_type and days_since_planting >= threshold_days:
                        pass

                except Exception as e:
                    pass

            if state_consistency_note:
                result += f"\n{state_consistency_note}"

        except Exception as e:
            pass

        if state.get('work_status') == 'in_progress' or state.get('is_work_scheduled'):
            try:
                from Agents.farm_agent import data_record_tool
                record_input = f"{state.get('suggested_work_date', '')},{state.get('operation_type', '')},0"
                data_record_tool.invoke({
                    "record_info": record_input,
                    "input_date": summary_date_str,
                    "suggested_work_date": state.get('suggested_work_date', ''),
                    "session_id": state.get('current_session_id', 0),
                    "field_management_start_date": state.get('field_management_start_date', '')
                })
            except Exception as e:
                result += f"更新任务统计失败: {e}\n"

            try:
                from Agents.farm_agent import extract_and_save_task_cancellation_summary
                from datetime import datetime
                extraction_time = datetime.strptime(summary_date_str, "%Y-%m-%d")

                operation_type = state.get('operation_type', state.get('plan_operation_type', ''))
                extract_result = extract_and_save_task_cancellation_summary(
                    extraction_time,
                    state.get('current_session_id', 0),
                    operation_type
                )
                if extract_result:
                    print(f"任务取消统计提取结果: {extract_result}")
            except Exception as e:
                result += f"提取任务取消统计汇总失败: {e}\n"

        has_task_cancellation = check_task_cancellation_exists(state)

        work_completed = state.get('work_completed', False)
        is_work_scheduled = state.get('is_work_scheduled', False)

        if has_task_cancellation:
            operation_type = state.get('operation_type', state.get('plan_operation_type', ''))
            if "田间管理" in operation_type or "作物采收" in operation_type:
                if "作物采收" in operation_type:
                    from farm_inputs.farm_resources_config import get_plot_count
                    total_plots = get_plot_count()

                    historical_plots, current_plots, completed_count = count_completed_harvest_plots(state)

                    if completed_count >= total_plots:
                        result += f"作业状态: 已完成\n"

                        if historical_plots:
                            pass

                        if current_plots:
                            pass

                        state["work_completed"] = True
                        state["work_status"] = "completed"
                    else:
                        result += f"作业状态: 进行中\n"

                        if historical_plots:
                            pass

                        if current_plots:
                            pass

                        all_plots = set(range(1, total_plots + 1))
                        completed_plot_set = historical_plots | current_plots
                        remaining_plots = all_plots - completed_plot_set
                        if remaining_plots:
                            result += f"  待完成: {len(remaining_plots)}个地块 {sorted(remaining_plots)}\n"
                else:
                    result += f"作业状态: 进行中\n"

                try:
                    from Agents.farm_agent import data_record_tool

                    work_date = state.get('suggested_work_date', '') or summary_date_str

                    actual_operation_type = "作物采收" if "作物采收" in operation_type else operation_type
                    record_input = f"{work_date},{actual_operation_type},10"
                    work_record = data_record_tool.invoke({
                        "record_info": record_input,
                        "input_date": summary_date_str,
                        "suggested_work_date": work_date,
                        "session_id": state.get('current_session_id', 0),
                        "field_management_start_date": state.get('field_management_start_date', '')
                    })
                    result += f"\n{work_record}\n"
                except Exception as e:
                    result += f"\n获取作业记录失败: {e}\n"

                cancellation_info = display_task_cancellation_summary(state)
                result += cancellation_info
            else:
                from Agents.farm_agent import get_cached_task_cancellation_summary
                task_summary = get_cached_task_cancellation_summary(state.get("current_date"))

                has_actual_cancellations = False
                if task_summary and task_summary.get('content'):
                    content = task_summary['content']
                    if "任务取消总数:" in content:
                        pattern = r'任务取消总数:\s*(\d+)'
                        match = re.search(pattern, content)
                        if match:
                            cancel_count = int(match.group(1))
                            has_actual_cancellations = cancel_count > 0

                if has_actual_cancellations:
                    result += f"作业状态: 未完成\n"

                    state["work_completed"] = False
                    state["work_status"] = "not_started"

                    operation_type = state.get('operation_type', state.get('plan_operation_type', ''))
                    if "田间管理" in operation_type:
                        result += f"\n田间管理作业存在任务取消，但不进行重新评估作业计划。\n"
                    else:
                        retry_result = retry_next_day_operation_in_master(state)
                        result += retry_result
                else:
                    state["work_completed"] = True
                    state["work_status"] = "completed"
                    result += f"作业状态: 已完成\n"

                cancellation_info = display_task_cancellation_summary(state)
                result += cancellation_info
        else:
            operation_type = state.get('operation_type', state.get('plan_operation_type', ''))
            if "田间管理" in operation_type or "作物采收" in operation_type:
                if "作物采收" in operation_type:
                    from farm_inputs.farm_resources_config import get_plot_count
                    total_plots = get_plot_count()

                    historical_plots, current_plots, completed_count = count_completed_harvest_plots(state)

                    if completed_count >= total_plots:
                        result += f"作业状态: 已完成\n"

                        if historical_plots:
                            pass

                        if current_plots:
                            pass

                        state["work_completed"] = True
                        state["work_status"] = "completed"
                    else:
                        result += f"作业状态: 进行中\n"

                        if historical_plots:
                            pass

                        if current_plots:
                            pass

                        all_plots = set(range(1, total_plots + 1))
                        completed_plot_set = historical_plots | current_plots
                        remaining_plots = all_plots - completed_plot_set
                        if remaining_plots:
                            result += f"  待完成: {len(remaining_plots)}个地块 {sorted(remaining_plots)}\n"
                else:
                    result += f"作业状态: 进行中\n"

                try:
                    from Agents.farm_agent import data_record_tool

                    work_date = state.get('suggested_work_date', '') or summary_date_str

                    actual_operation_type = "作物采收" if "作物采收" in operation_type else operation_type
                    record_input = f"{work_date},{actual_operation_type},10"
                    work_record = data_record_tool.invoke({
                        "record_info": record_input,
                        "input_date": summary_date_str,
                        "suggested_work_date": work_date,
                        "session_id": state.get('current_session_id', 0),
                        "field_management_start_date": state.get('field_management_start_date', '')
                    })
                    result += f"\n{work_record}\n"
                except Exception as e:
                    result += f"\n获取作业记录失败: {e}\n"
            else:
                work_status = "已完成" if work_completed else ("进行中" if is_work_scheduled else "等待中")
                result += f"作业状态: {work_status}\n"

                if is_work_scheduled:
                    if operation_type:
                        pass

                    else:
                        pass

        return result

    except Exception as e:
        return f"每日总结失败: {str(e)}"

def check_task_cancellation_exists(state: MasterState) -> bool:
    try:
        from Agents.farm_agent import get_cached_task_cancellation_summary
        task_summary = get_cached_task_cancellation_summary(state.get("current_date"))

        if task_summary and task_summary.get('content'):
            content = task_summary['content']

            if "任务取消统计汇总" in content or "任务取消总数:" in content:
                return True
        return False
    except Exception as e:
        print(f"检查任务取消信息失败: {e}")
        return False

def display_task_cancellation_summary(state: MasterState) -> str:
    result = f"\n{'-' * 50}\n"
    result += "【任务取消统计汇总信息】\n"
    result += f"{'-' * 50}\n"

    try:
        from Agents.farm_agent import get_cached_task_cancellation_summary
        task_summary = get_cached_task_cancellation_summary(state.get("current_date"))

        if task_summary and task_summary.get('content'):
            result += f"会话ID: {task_summary['session_id']}\n"

            if state.get('geng_zhong_end_date'):
                result += f"提取时间: {state['geng_zhong_end_date']}\n"
            else:
                extraction_time = task_summary['extraction_time']
                if isinstance(extraction_time, str):
                    result += f"提取时间: {extraction_time}\n"
                else:
                    result += f"提取时间: {extraction_time.strftime('%Y-%m-%d %H:%M')}\n"

            result += f"{task_summary['content']}\n"
        else:
            result += "未找到任务取消统计汇总信息\n"

        return result
    except Exception as e:
        return f"获取任务取消统计汇总信息失败: {e}\n"

def retry_next_day_operation_in_master(state: MasterState, days_continue: bool = False) -> str:
    result = f"\n{'-' * 50}\n"
    result += "【重新评估作业计划】\n"
    result += f"{'-' * 50}\n"

    try:
        geng_zhong_end_date_str = state.get('geng_zhong_end_date', '')
        current_date = state.get('current_date', '')

        if geng_zhong_end_date_str:
            from datetime import datetime
            try:
                base_datetime = datetime.strptime(geng_zhong_end_date_str, "%Y-%m-%d %H:%M")

                from datetime import timedelta
                evaluation_start_date = (base_datetime + timedelta(days=1)).date()
                result += f"农机决策系统结束时间: {base_datetime.strftime('%Y-%m-%d %H:%M')}\n"
                result += f"重新评估计划开始时间: {evaluation_start_date.strftime('%Y-%m-%d')}\n"

                state['current_date'] = evaluation_start_date.strftime('%Y-%m-%d')

            except ValueError as e:
                result += f"解析农机决策系统结束时间失败: {e}，使用当前日期作为基准\n"
                evaluation_start_date = datetime.strptime(current_date, "%Y-%m-%d").date()
        else:
            from datetime import datetime, timedelta
            current_dt = datetime.strptime(current_date, "%Y-%m-%d")
            evaluation_start_date = (current_dt + timedelta(days=1)).date()
            result += f"未找到农机决策系统结束时间，使用当前日期的下一天作为重新评估开始时间: {evaluation_start_date.strftime('%Y-%m-%d')}\n"
            state['current_date'] = evaluation_start_date.strftime('%Y-%m-%d')

        result += f"\n调用天气预报工具重新评估作业日期...\n"
        try:
            from Agents.farm_agent import weather_forecast_tool

            operation_type = state.get('operation_type', '')
            weather_input = f"基于任务取消情况，重新评估 {operation_type} 作业的最佳日期"

            weather_result = weather_forecast_tool.invoke({
                "as_of": replay_cutoff(state["current_date"]),
                "start_date": state['current_date'],
                "days_continue": days_continue
            })

            result += f"天气预报工具返回结果:\n{weather_result}\n"

            import re

            date_patterns = [
                r'建议作业日期[:：]\s*第\d+天\((\d{4}-\d{2}-\d{2})\)',
                r'建议.*?日期[:：]\s*(\d{4}-\d{2}-\d{2})',
                r'(\d{4}-\d{2}-\d{2}).*?适宜作业'
            ]

            new_suggested_date = None
            for pattern in date_patterns:
                match = re.search(pattern, weather_result)
                if match:
                    new_suggested_date = match.group(1)
                    break
            if new_suggested_date:
                old_suggested_date = state.get('suggested_work_date', '')
                state['suggested_work_date'] = new_suggested_date

                state['target_date'] = new_suggested_date
                result += f"\n更新建议作业日期:\n"
                result += f"  原建议日期: {old_suggested_date}\n"
                result += f"  新建议日期: {new_suggested_date}\n"
            else:
                result += f"未能从天气预报结果中提取新的建议作业日期\n"
                result += f"天气预报返回内容: {weather_result[:200]}...\n"
                result += f"保持原建议日期: {state.get('suggested_work_date', '未设置')}\n"

        except Exception as e:
            result += f"调用天气预报工具失败: {e}\n"
            result += f"将在第二天的每日监控中提供资源补充建议\n"

        result += f"\n重新评估完成，作业状态已重置为未开始\n"
        result += f"{'-' * 50}\n"

        return result

    except Exception as e:
        return f"\n重新评估作业计划失败: {str(e)}\n"

def generate_environment_data() -> dict:
    try:
        import importlib
        import farm_inputs.farm_resources_config as farm_resources_config
        importlib.reload(farm_resources_config)
        from farm_inputs.farm_resources_config import ZD_OPERATION_CONFIG as LATEST_CONFIG

        multi_plot_data = {}

        for plot_id in range(1, get_plot_count() + 1):
            environment_options = LATEST_CONFIG['environment_options'][plot_id]
            plot_data = {
                'plot_id': plot_id,
                'soil_ph': environment_options['soil_ph'][0],
                'soil_temp': environment_options['soil_temp'][0],
                'soil_moisture': environment_options['soil_moisture'][0],
                'soil_hardness': environment_options['soil_hardness'][0],
                'nitrogen_content': environment_options['nitrogen_content'][0],
                'phosphorus_content': environment_options['phosphorus_content'][0],
                'potassium_content': environment_options['potassium_content'][0],
                'rainfall': environment_options['rainfall'][0],
                'temperature': environment_options['temperature'][0],
                'humidity': environment_options['humidity'][0],
                'wind_speed': environment_options['wind_speed'][0],
            }

            multi_plot_data[plot_id] = plot_data

        return multi_plot_data

    except Exception as e:
        print(f"生成环境数据失败: {e}")
        return {}

def _consume_feedback_triggers_for_replan(state: MasterState, remaining: list) -> list:
    try:
        mgr = _get_ss_manager(state)
        if mgr is None:
            return remaining
        reader = getattr(mgr, "read_pending_feedback_triggers", None)
        if reader is None:
            return remaining
        triggers = reader()
        if not isinstance(triggers, dict):
            return remaining
        _trigger_label = str(triggers.get("trigger") or "")
        _advance_triggers = ("complete", "activate")
        _is_replan = bool(triggers.get("replan"))
        _is_advance = False
        try:
            from scheduling.alns_channel import _strict_gate_enabled as _sge_adv
            if bool(_sge_adv()) and _trigger_label in _advance_triggers:
                _is_advance = True
        except Exception:
            _is_advance = False
        if not (_is_replan or _is_advance):
            return remaining

        _replan_flag = triggers.get("replan_flag") if isinstance(triggers.get("replan_flag"), dict) else {}
        _machine_id = triggers.get("machine_id") or _replan_flag.get("machine_id") or ""
        _ts = _replan_flag.get("ts") or triggers.get("ts") or ""
        if _ts:
            _dedup_key = f"{_machine_id}:{_ts}"
        else:
            _dedup_key = f"{_machine_id}:{triggers.get('reason') or triggers.get('trigger') or ''}"

        _is_consumed = getattr(mgr, "is_replan_feedback_consumed", None)
        if callable(_is_consumed) and _is_consumed(_dedup_key):
            return remaining

        _reason = triggers.get("reason") or triggers.get("trigger") or "machine_feedback_replan"

        step_names = {s.get("step") for s in remaining if isinstance(s, dict)}
        if "farming_decision" in step_names:
            _mark = getattr(mgr, "mark_replan_feedback_consumed", None)
            if callable(_mark):
                _mark(_dedup_key)
            try:
                _clear = getattr(mgr, "clear_consumed_replan_flag", None)
                if callable(_clear):
                    _clear(_dedup_key, machine_id=_machine_id, reason=_reason)
            except Exception:
                pass
            return remaining

        reinjected = {
            "step": "farming_decision",
            "description": f"条件执行：机具反馈触发重规划（{_reason}），重新进行农机决策",
        }
        new_remaining = list(remaining)
        insert_at = len(new_remaining)
        for _i, _s in enumerate(new_remaining):
            if isinstance(_s, dict) and _s.get("step") in ("result_summary", "return_tasks"):
                insert_at = _i
                break
        new_remaining.insert(insert_at, reinjected)

        try:
            state["needs_farming_decision"] = True
            state["is_work_scheduled"] = False
        except Exception:
            pass

        _mark = getattr(mgr, "mark_replan_feedback_consumed", None)
        if callable(_mark):
            _mark(_dedup_key)
        try:
            _clear = getattr(mgr, "clear_consumed_replan_flag", None)
            if callable(_clear):
                _clear(_dedup_key, machine_id=_machine_id, reason=_reason)
        except Exception:
            pass
        print(f"Master Replanner: 机具反馈触发重规划，已重新注入 farming_decision 步骤（原因：{_reason}）")
        return new_remaining
    except Exception:
        return remaining


def replanner_node(state: MasterState) -> dict:
    remaining = state.get("remaining_steps", [])
    past_steps = state.get("past_steps", [])

    remaining = _consume_feedback_triggers_for_replan(state, remaining)

    if not remaining:
        response_text = state.get("output", "所有步骤已执行完毕。")
        return {
            "response": response_text,
            "plan_complete": True,
            "remaining_steps": [],
        }

    llm = get_llm()

    past_steps_text = "\n".join(
        f"  - {step}: {result[:300]}" for step, result in past_steps
    ) if past_steps else "（暂无已完成步骤）"

    remaining_text = "\n".join(
        f"  - {s.get('step', '?')}：{s.get('description', '')}"
        for s in remaining
    )

    system_prompt = (
        "你是农业任务总调度专家。你的职责是：根据已完成的步骤和剩余步骤，"
        "决定是继续执行（continue）还是任务已完成（finish）。\n"
        "注意：\n"
        "1. 如果 remaining_steps 非空，必须选择 continue，并返回完整的剩余步骤列表（可根据情况删减不必要的步骤，但不可删除 result_summary）。\n"
        "2. 【重要】只有当 result_summary 步骤已出现在已完成步骤列表（past_steps）中时，才可以选择 finish；"
        "return_tasks 步骤已完成时也满足此条件。\n"
        "3. 【严格禁止】如果 remaining_steps 中还包含 result_summary 步骤，绝对不允许选择 finish，"
        "必须选择 continue 以确保 result_summary 得到执行。\n"
        "4. 当选择 finish 时，response 字段填写面向用户的最终汇总报告。\n"
        "5. 当选择 continue 时，remaining_steps 返回剩余步骤列表，response 留空。\n"
        "6. 【重要】当状态标志 needs_farming_decision=True 时，绝对不允许从 remaining_steps 中删除 farming_decision 步骤，必须保留并执行它；"
        "当状态标志 needs_environment_check=True 时，不允许删除 environment_check 步骤。\n"
        "7. 【重要】当状态标志 needs_preventive_spray=True 时，绝对不允许从 remaining_steps 中删除 "
        "query_agent_execution 和 decision_agent_execution 步骤，它们是预防性喷洒流程的核心决策环节。"
        "对于 prompt_generation_agent_execution 步骤：只有当 decision_agent 已决策为'需要喷洒'(need_spray=True)时才保留；"
        "若已知 decision_agent 决策为'不需要喷洒'(need_spray=False)，则应从 remaining_steps 中删除 prompt_generation_agent_execution，"
        "同时确保保留 environment_check 和 farming_decision 步骤（因为此时需走常规环境检测流程）。"
    )

    spray_decision = state.get("spray_decision", {})
    spray_need_spray = spray_decision.get("need_spray", None) if spray_decision else None
    spray_decision_info = ""
    if spray_need_spray is not None:
        spray_decision_info = f"  spray_decision.need_spray={spray_need_spray}（Decision Agent已完成决策）\n"

    user_prompt = (
        f"原始任务：{state.get('input', '')}\n"
        f"当前日期：{state.get('current_date', '')}\n"
        f"作业类型：{state.get('plan_operation_type', '')}\n\n"
        f"当前状态标志：\n"
        f"  needs_farming_decision={state.get('needs_farming_decision', False)}\n"
        f"  needs_environment_check={state.get('needs_environment_check', False)}\n"
        f"  needs_preventive_spray={state.get('needs_preventive_spray', False)}\n"
        f"{spray_decision_info}"
        f"\n已完成步骤：\n{past_steps_text}\n\n"
        f"剩余步骤：\n{remaining_text}\n\n"
        "请决定下一步行动（continue 或 finish）。"
    )

    try:
        structured_llm = llm.with_structured_output(MasterReplannerDecision)
        decision: MasterReplannerDecision = structured_llm.invoke([
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt)
        ])

        print(f"Master Replanner 决策: {decision.action}")
        if decision.action == "finish" and not any(
                s["step"] in ("result_summary", "return_tasks", "farming_decision") for s in remaining):
            return {
                "response": decision.response,
                "plan_complete": True,
                "remaining_steps": [],
            }
        else:
            updated_remaining = [
                {"step": s.step, "description": s.description}
                for s in decision.remaining_steps
            ] if decision.remaining_steps else remaining
            try:
                _op_stage = _normalize_operation_stage(
                    state.get("plan_operation_type", ""),
                    state.get("operation_type", ""),
                )
                _done_names = {str(_s) for _s, _ in past_steps} if past_steps else set()
                _required = _REQUIRED_STEPS_BY_STAGE.get(_op_stage) or []
                # Keep prerequisites ahead of admission even when the model reorders a plan.
                if _required:
                    pending = {s["step"]: s for s in remaining}
                    proposed = {s["step"]: s for s in updated_remaining}
                    ordered = []
                    for rule in _required:
                        name = rule["step"]
                        if name in pending or (name not in _done_names and _replan_step_is_needed(state, name)):
                            ordered.append(proposed.get(name, pending.get(name, rule)))
                    if "return_tasks" in pending:
                        ordered.insert(0, pending["return_tasks"])
                    standard = {r["step"] for r in _required} | {"return_tasks"}
                    extra = [s for s in updated_remaining if s["step"] not in standard]
                    updated_remaining = [s for s in ordered if s["step"] != "result_summary"] + extra
                    updated_remaining.extend(s for s in ordered if s["step"] == "result_summary")
            except Exception:
                pass
            _new_goal_ref = None
            try:
                _step_seq = "|".join(str(s.get("step", "")) for s in updated_remaining)
                _sid = state.get("current_session_id")
                _sid_part = str(_sid) if _sid is not None else ""
                _new_goal_ref = (
                    f"replan_goal::{state.get('plan_operation_type', '')}"
                    f"::steps={len(updated_remaining)}::seq={_step_seq}"
                    f"::date={state.get('current_date', '')}::session={_sid_part}"
                )
            except Exception:
                _new_goal_ref = None
            if _new_goal_ref:
                try:
                    _rmgr = _get_ss_manager(state)
                    if _rmgr is not None:
                        from shared_state.agent_interface import validate_and_record_write
                        _rwstrict = True
                        try:
                            from scheduling.alns_channel import _strict_gate_enabled as _rwsge
                            _rwstrict = bool(_rwsge())
                        except Exception:
                            _rwstrict = True
                        _rwexpected = None
                        try:
                            if _rmgr is not None:
                                state["shared_state_version"] = _rmgr.version
                            _rwv = state.get("shared_state_version")
                            if isinstance(_rwv, int):
                                _rwexpected = _rwv
                        except Exception:
                            _rwexpected = None
                        _rwrite_src = {
                            "management_goal_ref": _new_goal_ref,
                            "operation_type": state.get("plan_operation_type", ""),
                        }
                        _rw_wset = validate_and_record_write(
                            _rmgr, "master", _rwrite_src, state=state,
                            expected_parent_version=_rwexpected,
                            strict_check=_rwstrict,
                        )
                        if _rwstrict and _rw_wset is not None and not getattr(
                            _rw_wset, "check_passed", True
                        ):
                            _rw_reason = "; ".join(
                                str(n) for n in (getattr(_rw_wset, "notes", []) or [])
                            ) or "master replan typed write-check failed"
                            print(f"[Master重规划写检阻断] 顶层管理目标写校验未通过，"
                                  f"已阻止其进入 G_t/共享状态：{_rw_reason}")
                            state["management_goal_write_check_passed"] = False
                            state["management_goal_write_check_reason"] = _rw_reason
                            _new_goal_ref = None
                        else:
                            _rcommitter = getattr(_rmgr, "commit_management_goal", None)
                            if callable(_rcommitter):
                                _rcommitter(
                                    _new_goal_ref,
                                    operation_type=state.get("plan_operation_type", ""),
                                    source="master_replanner",
                                    session_id=(
                                        str(state.get("current_session_id"))
                                        if state.get("current_session_id") is not None else None
                                    ),
                                )
                                try:
                                    state["shared_state_version"] = _rmgr.version
                                    state["shared_state_id"] = _rmgr.shared_state.state_id
                                except Exception:
                                    pass
                except Exception:
                    pass
            _ret = {
                "remaining_steps": updated_remaining,
                "plan_complete": False,
                "response": "",
            }
            _ret["needs_farming_decision"] = state.get("needs_farming_decision", False)
            _ret["is_work_scheduled"] = state.get("is_work_scheduled", False)
            if _new_goal_ref:
                _ret["management_goal_ref"] = _new_goal_ref
                _ret["shared_state_version"] = state.get("shared_state_version", 0)
                _ret["shared_state_id"] = state.get("shared_state_id", "")
            return _ret

    except Exception as e:
        print(f"Master Replanner 结构化输出失败，默认 continue: {e}")

        if remaining:
            return {
                "remaining_steps": remaining,
                "plan_complete": False,
                "response": "",
            }
        else:
            return {
                "response": state.get("output", "任务执行完毕。"),
                "plan_complete": True,
                "remaining_steps": [],
            }

def should_end(state: MasterState) -> str:
    if state.get("plan_complete") or not state.get("remaining_steps"):
        return END
    return "executor"

def create_master_agent():
    workflow = StateGraph(MasterState)

    workflow.add_node("planner", planner_node)
    workflow.add_node("executor", executor_node)
    workflow.add_node("replanner", replanner_node)

    workflow.add_edge(START, "planner")
    workflow.add_edge("planner", "executor")
    workflow.add_edge("executor", "replanner")

    workflow.add_conditional_edges("replanner", should_end, {
        "executor": "executor",
        END: END
    })

    return workflow.compile()

def save_state_to_file(state: MasterState, filename: str = "master_agent_state.json"):
    try:
        state_file = filename if os.path.isabs(filename) else os.path.join(MASTER_AGENT_DIR, filename)

        _harvest_decision = state.get("harvest_decision", {})
        _is_urgent_harvest = is_urgent_harvest_strategy(_harvest_decision)
        _needs_preventive_spray = state.get("needs_preventive_spray", False)
        _spray_decision = state.get("spray_decision", {})
        _is_spray_urgent = _needs_preventive_spray and _spray_decision.get("need_spray", False)
        _operation_scenario = 'urgent' if (_is_urgent_harvest or _is_spray_urgent) else 'routine'

        state_data = {
            "operation_type": state.get("operation_type", ""),
            "plan_operation_type": state.get("plan_operation_type", ""),
            "target_date": state.get("target_date", ""),
            "suggested_work_date": state.get("suggested_work_date", ""),
            "work_status": state.get("work_status", "not_started"),
            "work_start_date": state.get("work_start_date", ""),
            "is_work_scheduled": state.get("is_work_scheduled", False),
            "work_completed": state.get("work_completed", False),
            "current_session_id": state.get("current_session_id", 0),
            "geng_zhong_end_date": state.get("geng_zhong_end_date", ""),
            "field_management_start_date": state.get("field_management_start_date", ""),
            "operation_scenario": _operation_scenario,
            "last_update": _system_time().isoformat()
        }

        _ss_id = state.get("shared_state_id", "")
        _ss_ver = state.get("shared_state_version", 0)
        if _ss_id:
            state_data["shared_state_id"] = _ss_id
            state_data["shared_state_version"] = _ss_ver

        existing_state = read_json_dict(state_file)
        existing_state.update(state_data)

        write_json_dict(state_file, existing_state)

        return True
    except Exception as e:
        print(f"保存状态失败: {e}")
        return False

def load_state_from_file(filename: str = "master_agent_state.json") -> dict:
    try:
        state_file = filename if os.path.isabs(filename) else os.path.join(MASTER_AGENT_DIR, filename)
        return read_json_dict(state_file)
    except Exception as e:
        print(f"加载状态失败: {e}")
        return {}

def detect_input_type(user_input: str) -> tuple:
    task_patterns = [
        r'(\d{4})年(\d{1,2})月(\d{1,2})日.*?(耕整|播种|田间管理|作物采收)',
        r'(\d{4}-\d{2}-\d{2}).*?(耕整|播种|田间管理|作物采收)',
        r'.*?(耕整|播种|田间管理|作物采收).*?作业',
    ]

    for pattern in task_patterns:
        match = re.search(pattern, user_input)
        if match:
            return "task_planning", user_input

    date_patterns = [
        r'^(\d{4})-(\d{1,2})-(\d{1,2})$',
        r'^(\d{4})年(\d{1,2})月(\d{1,2})日$',
        r'^(\d{4}/\d{1,2}/\d{1,2})$'
    ]

    for pattern in date_patterns:
        match = re.search(pattern, user_input.strip())
        if match:
            if '年' in user_input and '月' in user_input:
                parts = re.findall(r'\d+', user_input)
                if len(parts) >= 3:
                    date_str = f"{parts[0]}-{parts[1].zfill(2)}-{parts[2].zfill(2)}"
            elif '/' in user_input:
                parts = user_input.strip().split('/')
                if len(parts) >= 3:
                    date_str = f"{parts[0]}-{parts[1].zfill(2)}-{parts[2].zfill(2)}"
            else:
                date_str = user_input.strip()

            return "date_only", date_str

    return "unknown", user_input

def create_initial_state(user_input: str, current_date: str, is_continuation: bool = False,
                         previous_state: dict = None):
    detected_operation_stage = _normalize_operation_stage(user_input)

    state = {
        "input": user_input,
        "output": "",
        "current_date": current_date,
        "farm_result": {},
        "operation_type": detected_operation_stage,
        "target_date": "",
        "suggested_work_date": "",
        "is_work_date": False,
        "environment_result": {},
        "environment_data": {},
        "can_proceed_farming": False,
        "corrected_data": {},

        "remaining_steps": [],
        "past_steps": [],
        "messages": [],
        "response": "",

        "plan": [],
        "plan_operation_type": detected_operation_stage,
        "current_step": 0,
        "plan_complete": False,
        "execution_results": [],
        "needs_environment_check": False,
        "needs_farming_decision": False,
        "work_status": "not_started",
        "work_start_date": "",
        "is_work_scheduled": False,
        "work_completed": False,
        "current_session_id": 0,
        "geng_zhong_end_date": "",
        "field_management_start_date": current_date if detected_operation_stage == "田间管理" else "",
        "is_continuation": is_continuation,
        "previous_state": previous_state or {},
        "needs_preventive_spray": False,
        "query_report": "",
        "spray_decision": {},
        "preventive_spray_result": {},
        "harvest_decision": {},
        "fitted_harvest_data": {},
        "query_result": {},
        "fitted_spray_data": {},
        "shared_state": {},
        "shared_state_version": 0,
        "shared_state_id": "",
    }

    if is_continuation and previous_state:
        state.update({
            "operation_type": previous_state.get("operation_type", ""),
            "plan_operation_type": previous_state.get("plan_operation_type", ""),
            "target_date": previous_state.get("target_date", ""),
            "suggested_work_date": previous_state.get("suggested_work_date", ""),
            "work_status": previous_state.get("work_status", "not_started"),
            "work_start_date": previous_state.get("work_start_date", ""),
            "is_work_scheduled": previous_state.get("is_work_scheduled", False),
            "work_completed": previous_state.get("work_completed", False),
            "current_session_id": previous_state.get("current_session_id", 0),
            "geng_zhong_end_date": previous_state.get("geng_zhong_end_date", ""),
            "field_management_start_date": previous_state.get("field_management_start_date", ""),
        })

    return state

def run_master_agent_with_smart_detection(user_input: str):
    print("=" * 60)
    print("任务规划总Agent")
    print("=" * 60)

    input_type, processed_input = detect_input_type(user_input)

    previous_state = load_state_from_file()

    if input_type == "task_planning":
        print("执行模式: 完整任务规划")

        date_match = re.search(r'(\d{4})年(\d{1,2})月(\d{1,2})日', processed_input)
        if date_match:
            year, month, day = date_match.groups()
            current_date = f"{year}-{month.zfill(2)}-{day.zfill(2)}"
            print(f"日期: {current_date}")
            print("-" * 50)
        else:
            date_match = re.search(r'(\d{4}-\d{2}-\d{2})', processed_input)
            if date_match:
                current_date = date_match.group(1)
                print(f"日期: {current_date}")
                print("-" * 50)
            else:
                current_date = _system_time().strftime('%Y-%m-%d')
                print(f"警告: 未能从输入中提取日期，使用当前日期: {current_date}")
                print("-" * 50)

        is_continuation = False

    elif input_type == "date_only":
        print("执行模式: 日期输入延续")
        current_date = processed_input
        is_continuation = True

        if not previous_state:
            print("警告: 未找到之前的作业状态，将按新任务处理")
            is_continuation = False

    else:
        print("未识别的输入格式，请输入作业任务和日期，或输入日期以继续上一轮作业。")
        print("1. 作业任务格式为 YYYY-MM-DD 和作业类型。")
        print("2. 日期格式为 YYYY-MM-DD。")
        return

    state = create_initial_state(processed_input, current_date, is_continuation, previous_state)

    _ss_error_log = os.path.join(MASTER_AGENT_DIR, "shared_state_error.log")
    _ss_mgr = None
    session_key = None
    try:
        import uuid
        from shared_state.manager import (
            SharedStateManager, register_manager, deregister_manager,
            set_current_manager, clear_current_manager,
        )
        from shared_state.persistence import SharedStatePersistence

        _existing_ss_id = previous_state.get("shared_state_id", "") if previous_state else ""
        if is_continuation and _existing_ss_id:
            _shared_state_id = _existing_ss_id
        else:
            _shared_state_id = f"ss_{uuid.uuid4().hex[:12]}"

        state["shared_state_id"] = _shared_state_id

        _ss_persistence = SharedStatePersistence()
        _ss_mgr = SharedStateManager.restore_or_create(
            state_id=_shared_state_id,
            initial_master_state=state,
            persistence=_ss_persistence,
            is_continuation=bool(is_continuation and _existing_ss_id),
            new_date=state.get("current_date"),
        )
        session_key = str(state.get('current_session_id', 0))
        register_manager(session_key, _ss_mgr)
        set_current_manager(_ss_mgr)

        _ss_mgr.save()

    except Exception as _ss_init_err:
        try:
            import traceback as _tb
            with open(_ss_error_log, "a", encoding="utf-8") as _ef:
                _ef.write(f"[SS INIT ERROR] {_ss_init_err}\n{_tb.format_exc()}\n")
        except Exception:
            pass
        _ss_mgr = None

    _ss_strict = True
    try:
        from scheduling.alns_channel import _strict_gate_enabled as _sge_init
        _ss_strict = bool(_sge_init())
    except Exception:
        _ss_strict = True

    if _ss_mgr is None and _ss_strict:
        try:
            with open(_ss_error_log, "a", encoding="utf-8") as _ef_fc:
                _ef_fc.write(
                    "[SS INIT FAIL-CLOSED] strict mode enabled and SharedStateManager "
                    "unavailable; aborting master run to avoid state-evidence loss.\n"
                )
        except Exception:
            pass
        print("\n" + "=" * 50)
        print("共享状态初始化失败：严格模式下已中止本轮 Master 运行（未形成 typed 状态链）")
        print("=" * 50)
        _fail_result = dict(state) if isinstance(state, dict) else {}
        _fail_result["shared_state_init_failed"] = True
        _fail_result["typed_read_check_passed"] = False
        _fail_result["typed_read_check_reason"] = "shared_state_init_failed"
        return _fail_result

    master_graph = create_master_agent()

    result = None
    try:
        result = master_graph.invoke(state)

        _wake_strict = True
        try:
            from scheduling.alns_channel import _strict_gate_enabled as _sge_wake
            _wake_strict = bool(_sge_wake())
        except Exception:
            _wake_strict = True
        if _wake_strict and _ss_mgr is not None:
            _max_wakes = 8
            _wake_count = 0
            while _wake_count < _max_wakes:
                _wake_count += 1
                try:
                    _reload = getattr(_ss_mgr, "reload_latest_snapshot", None)
                    if callable(_reload):
                        _reload()
                except Exception:
                    pass
                try:
                    _wt = _ss_mgr.read_pending_feedback_triggers()
                except Exception:
                    break
                if not isinstance(_wt, dict) or not _wt.get("replan"):
                    break
                _wf = _wt.get("replan_flag") if isinstance(_wt.get("replan_flag"), dict) else {}
                _wmid = _wt.get("machine_id") or _wf.get("machine_id") or ""
                _wts = _wf.get("ts") or _wt.get("ts") or ""
                _wkey = f"{_wmid}:{_wts}" if _wts else \
                    f"{_wmid}:{_wt.get('reason') or _wt.get('trigger') or ''}"
                _wc = getattr(_ss_mgr, "is_replan_feedback_consumed", None)
                if callable(_wc) and _wc(_wkey):
                    break
                print(f"Master 唤醒重放：检测到未消费的机具反馈重规划触发（原因："
                      f"{_wt.get('reason') or _wt.get('trigger')}），重新驱动 Master 图"
                      f"（第 {_wake_count} 次）")
                _wake_input = result if isinstance(result, dict) else state
                try:
                    result = master_graph.invoke(_wake_input)
                except Exception:
                    break
    finally:
        try:
            from shared_state.manager import (
                deregister_manager, deregister_all_aliases, clear_current_manager,
            )
            if _ss_mgr is not None:
                try:
                    _ss_mgr.close()
                    if isinstance(result, dict):
                        result["shared_state_id"] = state.get("shared_state_id", "")
                        result["shared_state_version"] = _ss_mgr.version
                        try:
                            result["shared_state"] = _ss_mgr.shared_state.to_dict()
                        except Exception:
                            pass
                except Exception:
                    pass
                try:
                    deregister_all_aliases(_ss_mgr)
                except Exception:
                    pass
            if session_key is not None:
                deregister_manager(session_key)
            clear_current_manager()
        except Exception as _ss_cleanup_err:
            try:
                import traceback as _tb2
                with open(_ss_error_log, "a", encoding="utf-8") as _ef2:
                    _ef2.write(f"[SS CLEANUP ERROR] {_ss_cleanup_err}\n{_tb2.format_exc()}\n")
            except Exception:
                pass

    if isinstance(result, dict) and state.get("shared_state_id"):
        result["shared_state_id"] = state["shared_state_id"]
        if _ss_mgr is not None:
            result["shared_state_version"] = _ss_mgr.version

    if result is not None:
        save_state_to_file(result)

    print("\n" + "=" * 50)
    print("任务规划总Agent 执行完成")
    print("=" * 50)

    return result


def _async_replan_runner(state_id: str) -> bool:
    """Run one asynchronous replanning cycle for a persisted shared state."""
    try:
        if not state_id:
            return False
        from shared_state.manager import (
            SharedStateManager, register_manager, deregister_manager,
            deregister_all_aliases, set_current_manager, clear_current_manager,
        )
        from shared_state.persistence import SharedStatePersistence

        _persistence = SharedStatePersistence()
        restored = _persistence.load_latest_snapshot(str(state_id))
        if restored is None:
            return False

        _global_prev = load_state_from_file() or {}
        _global_ss_id = str(_global_prev.get("shared_state_id") or "")
        _same_cycle = bool(_global_ss_id) and _global_ss_id == str(state_id)

        _snap_op_type = None
        try:
            _a = getattr(restored, "A", None)
            _op_rec = getattr(_a, "operation_type", None) if _a is not None else None
            _snap_op_type = getattr(_op_rec, "value", None) if _op_rec is not None else None
        except Exception:
            _snap_op_type = None
        _snap_session = getattr(restored, "source_session_id", None)

        current_date = (
            getattr(restored, "current_date", None)
            or (_global_prev.get("current_date") if _same_cycle else None)
            or _system_time().strftime('%Y-%m-%d')
        )

        if _same_cycle:
            prev = _global_prev
            user_input = prev.get("input") or current_date
        else:
            prev = {
                "shared_state_id": str(state_id),
                "current_date": current_date,
            }
            if _snap_op_type:
                prev["operation_type"] = _snap_op_type
                prev["plan_operation_type"] = _snap_op_type
            if _snap_session not in (None, ""):
                try:
                    prev["current_session_id"] = int(_snap_session)
                except (TypeError, ValueError):
                    prev["current_session_id"] = _snap_session
            user_input = current_date

        state = create_initial_state(
            user_input, current_date,
            is_continuation=True, previous_state=prev,
        )
        state["shared_state_id"] = str(state_id)
        if _snap_op_type:
            state["operation_type"] = _snap_op_type
        if _snap_session not in (None, ""):
            try:
                state["current_session_id"] = int(_snap_session)
            except (TypeError, ValueError):
                state["current_session_id"] = _snap_session

        mgr = SharedStateManager.restore_or_create(
            state_id=str(state_id),
            initial_master_state=state,
            persistence=_persistence,
            is_continuation=True,
            new_date=current_date,
        )
        session_key = str(state.get('current_session_id', 0))
        register_manager(session_key, mgr)
        set_current_manager(mgr)
        try:
            graph = create_master_agent()
            _ver_before = getattr(mgr, "version", None)
            _invoke_result = graph.invoke(state)

            _runner_wake_strict = True
            try:
                from scheduling.alns_channel import _strict_gate_enabled as _sge_rw
                _runner_wake_strict = bool(_sge_rw())
            except Exception:
                _runner_wake_strict = True
            if _runner_wake_strict:
                _r_max_wakes = 8
                _r_wake_count = 0
                while _r_wake_count < _r_max_wakes:
                    _r_wake_count += 1
                    try:
                        _r_reload = getattr(mgr, "reload_latest_snapshot", None)
                        if callable(_r_reload):
                            _r_reload()
                    except Exception:
                        pass
                    try:
                        _rwt = mgr.read_pending_feedback_triggers()
                    except Exception:
                        break
                    if not isinstance(_rwt, dict) or not _rwt.get("replan"):
                        break
                    _rwf = _rwt.get("replan_flag") if isinstance(_rwt.get("replan_flag"), dict) else {}
                    _rwmid = _rwt.get("machine_id") or _rwf.get("machine_id") or ""
                    _rwts = _rwf.get("ts") or _rwt.get("ts") or ""
                    _rwkey = f"{_rwmid}:{_rwts}" if _rwts else \
                        f"{_rwmid}:{_rwt.get('reason') or _rwt.get('trigger') or ''}"
                    _rwc = getattr(mgr, "is_replan_feedback_consumed", None)
                    if callable(_rwc) and _rwc(_rwkey):
                        break
                    _r_wake_input = _invoke_result if isinstance(_invoke_result, dict) else state
                    try:
                        _invoke_result = graph.invoke(_r_wake_input)
                    except Exception:
                        break

            _ver_after = getattr(mgr, "version", None)
            _advanced = (
                isinstance(_ver_before, int)
                and isinstance(_ver_after, int)
                and _ver_after > _ver_before
            )
            return bool(_advanced or isinstance(_invoke_result, dict))
        finally:
            try:
                mgr.close()
            except Exception:
                pass
            try:
                deregister_all_aliases(mgr)
            except Exception:
                pass
            try:
                deregister_manager(session_key)
            except Exception:
                pass
            try:
                clear_current_manager()
            except Exception:
                pass
    except Exception:
        return False


def register_async_replan_runner() -> bool:
    """Register the process-level asynchronous replanning runner."""
    try:
        from shared_state.async_replan_bridge import set_replan_runner
        set_replan_runner(_async_replan_runner)
        return True
    except Exception:
        return False
