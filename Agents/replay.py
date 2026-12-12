"""Bind evidence lookups to the run date supplied by the coordinator."""
from datetime import date, timedelta
import json
from pathlib import Path


WEATHER_ARCHIVE = Path(__file__).resolve().parents[1] / "docs" / "weather"


def replay_cutoff(day):
    if not day:
        return ""
    when = date.fromisoformat(day)
    return when.isoformat() if when < date.today() else ""


def exclusive_end(day):
    return date.fromisoformat(day) + timedelta(days=1) if day else None


def archived_weather(as_of, city, kind):
    """Read the provider response issued on this date, including its forecast horizon."""
    path = WEATHER_ARCHIVE / (date.fromisoformat(as_of).isoformat() + ".json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        payload = data[city][kind]
    except (OSError, KeyError, ValueError, TypeError):
        return None
    if isinstance(payload, dict) and payload.get("error_code") == 0 and "result" in payload:
        return payload
    return None


def action_dependencies(as_of, operation, supplied=None):
    """Merge the dated, stage-specific registry with explicitly supplied action records."""
    day = date.fromisoformat(as_of).isoformat()
    path = WEATHER_ARCHIVE.parent / "dependencies" / (day + ".json")
    registered = {}
    if path.is_file():
        document = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(document, dict) or not isinstance(document.get(operation, {}), dict):
            raise ValueError("Invalid action dependency registry")
        registered = document.get(operation, {})
    combined = dict(registered)
    for key, values in (supplied or {}).items():
        if not isinstance(values, dict):
            raise ValueError("Invalid action metadata")
        combined[key] = {**registered.get(key, {}), **values}
    for key, values in combined.items():
        if not isinstance(values, dict):
            raise ValueError(f"Invalid dependency record for {key}")
        for name in ("completed_lags", "predecessors"):
            lags = values.get(name, {})
            if (not isinstance(lags, dict) or any(not isinstance(k, str) or not k.strip()
                    or type(v) not in (int, float) or not 0 <= v < float("inf") for k, v in lags.items())):
                raise ValueError(f"Invalid {name} for {key}")
        for name in ("window_start", "window_end", "due"):
            if name in values and (type(values[name]) not in (int, float)
                                   or not 0 <= values[name] < float("inf")):
                raise ValueError(f"Invalid {name} for {key}")
    return combined


def plot_detections(as_of):
    """Load dated, plot-level outputs from the external PD-TR detector."""
    day = date.fromisoformat(as_of)
    path = WEATHER_ARCHIVE.parent / "pd_tr" / (day.isoformat() + ".json")
    if not path.is_file():
        return {}
    records = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(records, list):
        raise ValueError("Expected a list of detector records")
    result = {}
    for row in records:
        if not isinstance(row, dict) or row.get("model") != "PD-TR":
            raise ValueError("Unknown detection source")
        available = date.fromisoformat(row["available_on"])
        observed = date.fromisoformat(row["observed_on"])
        if available > day:
            continue
        plot = str(row["plot_id"])
        label = row.get("disease_type")
        score = row.get("confidence")
        if (observed > available or not plot.isdecimal() or int(plot) <= 0 or plot != str(int(plot))
                or not isinstance(row.get("source_id"), str) or not row["source_id"].strip()
                or type(score) not in (int, float) or not 0 <= score <= 1
                or type(row.get("has_disease")) is not bool
                or (row["has_disease"] and (not isinstance(label, str) or not label.strip()))
                or (not row["has_disease"] and label is not None) or plot in result):
            raise ValueError("Invalid or ambiguous plot detection")
        result[plot] = {field: row.get(field) for field in
                        ("model", "source_id", "observed_on", "available_on",
                         "has_disease", "disease_type", "confidence")}
    return result


def missing_weather(as_of):
    return json.dumps({"success": False, "source": "no_dated_evidence", "as_of": as_of})


def bind_tool_dates(calls, day):
    """Override model-supplied cutoffs immediately before ToolNode execution."""
    if not day:
        return
    cutoff = replay_cutoff(day)
    for call in calls:
        name, args = call["name"], call["args"]
        if name in {"crop_growth_stage_analyzer_tool", "final_report_generator_tool",
                    "prevention_strategy_generator_tool", "anomaly_detection_tool",
                    "field_management_advice_tool", "harvest_advice_tool", "get_harvest_advice_tool"}:
            args["current_date"] = day
        elif name in {"date_tool", "data_record_tool"}:
            args["input_date"] = day
        elif name == "rag_knowledge_query_tool":
            args["as_of"] = day
        elif name in {"weather_forecast_tool", "weather_warning_tool", "weather_query_tool",
                      "get_market_demand_tool", "get_query_report_tool", "disease_pest_risk_query_tool",
                      "nutrition_deficiency_query_tool", "market_demand_query_tool",
                      "resource_query_tool"}:
            args["as_of"] = cutoff
            if name == "weather_warning_tool" and cutoff:
                args["date"] = cutoff
        elif name in {"query_field_status_tool", "query_field_status_tool_enhanced"}:
            target = date.fromisoformat(args.get("target_date") or day)
            args["target_date"] = min(target, date.fromisoformat(day)).isoformat()
