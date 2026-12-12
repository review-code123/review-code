"""Data matching. A management decision is never a field observation."""
from datetime import date
import json
import math
from statistics import median
from typing_extensions import TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph

from Agents.environment_agent import Msoil, NORMAL_RANGES, Tsoil
from shared_state.executability import MANAGEMENT, MATURITY, WEATHER, required_fields
from farm_inputs.llm_config import get_llm


FIELDS = WEATHER + MATURITY + MANAGEMENT


def numeric(name, raw):
    if isinstance(raw, list):
        raw = raw[0] if raw else None
    if isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (ValueError, TypeError, OverflowError):
        return None
    low, high = NORMAL_RANGES.get(name, (0, math.inf))
    if not math.isfinite(value) or not low <= value <= high:
        return None
    if name in MATURITY:
        return int(value) if value.is_integer() else None
    return value


def plot_observations(config):
    """Retain measured values and explicit gaps under their own plot keys."""
    observations = {}
    for plot, options in config.items():
        if not isinstance(options, dict):
            continue
        observations[str(plot)] = {name: numeric(name, options.get(name)) for name in FIELDS}
    return observations


def match_plots(observations, stage, day, neighbors=None, history=None):
    """Supplement gaps using only observed peers, dated history and the soil model."""
    required = required_fields(stage)
    cutoff = date.fromisoformat(day)
    fitted, unresolved = {}, {}
    for plot, row in observations.items():
        changes = {}
        for name in required:
            if numeric(name, row.get(name)) is not None:
                continue
            peers = {}
            for other in (neighbors or {}).get(str(plot), []):
                if str(other) == str(plot):
                    continue
                sample = numeric(name, observations.get(str(other), {}).get(name))
                if sample is not None:
                    peers[str(other)] = sample
            value = source = None
            if peers:
                value = median(peers.values())
                if name in MATURITY and len(set(peers.values())) != 1:
                    value = None
                source = {"method": "neighbor_median", "plots": sorted(peers)}
            if value is None:
                samples = []
                for record in (history or {}).get(str(plot), []):
                    try:
                        when = date.fromisoformat(record["available_on"])
                        sample = numeric(name, record["values"].get(name))
                        if when <= cutoff and sample is not None and record.get("source"):
                            samples.append((when, sample, str(record["source"])))
                    except (KeyError, ValueError, TypeError, AttributeError):
                        continue
                if samples:
                    latest = max(s[0] for s in samples)
                    recent = [s for s in samples if s[0] == latest]
                    if len({s[1] for s in recent}) == 1:
                        value = recent[0][1]
                        source = {"method": "plot_history", "available_on": latest.isoformat(),
                                  "source": recent[0][2]}
            if value is None and name in ("soil_temp", "soil_moisture"):
                air = "temperature" if name == "soil_temp" else "humidity"
                measured = numeric(air, row.get(air))
                if measured is not None:
                    model = Tsoil if name == "soil_temp" else Msoil
                    value = round(model(measured, 0.05, 0.5), 2)
                    source = {"method": model.__name__, "field": air, "alpha": 0.05, "z": 0.5}
            value = numeric(name, value)
            if value is None:
                unresolved.setdefault(plot, []).append(name)
            else:
                changes[name] = {"value": value, "provenance": source, "reliability": "fitted", "as_of": day}
        if changes:
            fitted[plot] = changes
    return {"fitted": fitted, "unresolved": unresolved}


@tool
def match_field_observations(observations: dict, stage: str, day: str,
                             neighbors: dict, history: dict) -> dict:
    """Resolve missing plot values from available observations with provenance."""
    return match_plots(observations, stage, day, neighbors, history)


class PromptGenerationState(TypedDict, total=False):
    current_date: str
    operation_type: str
    observations: dict
    neighbors: dict
    history: dict
    shared_state_read: dict
    objective: str
    gaps: dict
    fitted: dict
    unresolved: dict
    output: str


def planner_node(state):
    required = required_fields(state["operation_type"])
    return {"gaps": {p: [k for k in required if numeric(k, row.get(k)) is None]
                     for p, row in state["observations"].items()}}


def executor_node(state):
    if not any(state["gaps"].values()):
        return {"fitted": {}, "unresolved": {}}
    # The graph owns the inputs. A model cannot supply or overwrite measurements.
    return match_field_observations.invoke(dict(observations=state["observations"],
        stage=state["operation_type"], day=state["current_date"],
        neighbors=state.get("neighbors", {}), history=state.get("history", {})))


def replanner_node(state):
    summary = {"stage": state["operation_type"], "date": state["current_date"],
               "objective": state.get("objective"), "gaps": state["gaps"],
               "fitted": state["fitted"], "unresolved": state["unresolved"]}
    if any(state["gaps"].values()):
        try:
            note = get_llm().invoke([SystemMessage(content=(
                "根据所给记录说明各地块补值依据和未解决项。禁止根据作业意图反推观测。不要新增数值。")),
                HumanMessage(content=json.dumps(summary, ensure_ascii=False))]).content
            return {"output": note}
        except Exception:
            pass
    return {"output": json.dumps(summary, ensure_ascii=False)}


def create_prompt_generation_agent():
    graph = StateGraph(PromptGenerationState)
    graph.add_node("planner", planner_node)
    graph.add_node("executor", executor_node)
    graph.add_node("replanner", replanner_node)
    graph.add_edge(START, "planner")
    graph.add_edge("planner", "executor")
    graph.add_edge("executor", "replanner")
    graph.add_edge("replanner", END)
    return graph.compile()
