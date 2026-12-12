from Agents.replay import bind_tool_dates
from langchain_core.tools import tool
from langchain_core.prompts import PromptTemplate
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import START, END
from langgraph.prebuilt import ToolNode
from typing_extensions import TypedDict
from typing import List, Annotated, Any
from langgraph.graph import StateGraph
from pydantic import BaseModel, Field
import operator
import json
from Agents.query_agent import QUERY_REPORT_CACHE, report_key
from farm_inputs.llm_config import get_llm


class DecisionPlanStep(BaseModel):
    step: str = Field(description="Step name as an English identifier")
    description: str = Field(description="Detailed step description used as the executor task instruction")

class DecisionPlan(BaseModel):
    steps: List[DecisionPlanStep] = Field(description="Ordered list of execution steps")

class DecisionReplannerDecision(BaseModel):
    action: str = Field(
        description="Decision type: 'continue' keeps executing remaining steps; 'finish' marks the task complete"
    )
    remaining_steps: List[DecisionPlanStep] = Field(
        default_factory=list,
        description="Remaining steps when action='continue'; may match the original list or omit unnecessary steps"
    )
    response: str = Field(
        default="",
        description="Final user-facing summary report when action='finish'"
    )


@tool(description="Decide whether preventive or supplementary pesticide spraying is needed from weather and query evidence.")
def spray_decision_tool(weather_forecast: str, query_report: str = None) -> str:
    """Decide whether preventive or supplementary pesticide spraying is needed from weather and query evidence."""
    try:
        llm = get_llm()

        if not query_report:
            query_report = "暂无作物病虫害查询报告，请主要基于天气条件进行评估"

        prompt = PromptTemplate.from_template(
            """你是一个专业的农业植保专家。请基于以下信息，判定是否需要进行预防性或补充性喷洒农药。

未来天气预报:
{weather_forecast}

作物病虫害查询报告:
{query_report}

请综合分析以下因素：
1. 作物当前的生长阶段和健康状况（如报告中有提供）
2. 天气条件对病虫害发生的影响
3. 未来天气变化趋势（温度、湿度、降水等）
4. 病虫害风险评估结果（如报告中有提供）

判定标准：
- 预防性喷洒：当前无明显病虫害但风险较高，未来天气条件可能诱发病虫害
  * 高温高湿天气持续
  * 降雨后转晴，适合病菌繁殖
  * 作物处于敏感生长期
- 补充性喷洒：已有病虫害迹象或query报告显示病虫害风险高，需要补充防治
  * 查询报告明确指出病虫害风险
  * 天气条件将加重病虫害发展

请以JSON格式返回决策：
{{
  "need_spray": true/false,
  "target_disease": "仅填写报告明确支持的防治目标，不能从喷洒决定反推病害，依据不足则为null",
  "spray_type": "preventive"或"supplementary"或null,
  "confidence": "high"或"medium"或"low",
  "reasons": ["理由1", "理由2", "理由3"],
  "key_factors": {{
    "weather_risk": "天气风险评估",
    "disease_risk": "病虫害风险评估（如有报告）"
  }},
  "recommendations": ["建议1", "建议2", "建议3"]
}}
"""
        )

        response = llm.invoke(prompt.format(
            weather_forecast=weather_forecast,
            query_report=query_report
        )).content

        if '{' in response and '}' in response:
            json_start = response.find('{')
            json_end = response.rfind('}') + 1
            json_str = response[json_start:json_end]
            decision = json.loads(json_str)

            return json.dumps({
                'success': True,
                'decision': decision
            }, ensure_ascii=False, indent=2)
        else:
            return json.dumps({
                'success': False,
                'error': 'LLM响应格式不正确',
                'raw_response': response
            }, ensure_ascii=False)

    except Exception as e:
        return json.dumps({
            'success': False,
            'error': f'决策分析失败: {str(e)}'
        }, ensure_ascii=False)

@tool(description="Decide harvest timing strategy from harvest advice and market-demand evidence.")
def harvest_decision_tool(harvest_advice: str = None, market_demand_report: str = None) -> str:
    """Decide harvest timing strategy from harvest advice and market-demand evidence."""
    try:
        llm = get_llm()

        if not harvest_advice:
            harvest_advice = "暂无采收注意事项，请主要基于天气条件进行评估"

        if not market_demand_report:
            market_demand_report = "暂无市场需求报告，请主要基于天气条件进行评估"

        prompt = PromptTemplate.from_template(
            """你是一个专业的农业采收决策专家。请基于以下信息，判定作物采收策略。


采收注意事项:
{harvest_advice}

市场需求报告:
{market_demand_report}

请综合分析以下因素：
1. 作物当前的成熟度（从采收注意事项中获取）
2. 天气条件对采收作业的影响
3. 未来天气变化趋势（温度、湿度、降水等）
4. 市场需求情况（从市场需求报告中获取）

判定标准：
- 正常采收：作物已达最佳采收期，条件适宜，按计划采收
  * [已成熟，天气适宜，需求量适中]
  * [已成熟，天气适宜，无重大气象预警]
- 抢收：需要立即采收，避免损失（仅限紧急情况）
  * [初步成熟，未来2-3天内有恶劣天气预报（如大雨、强风等）]
  * [初步成熟，存在重大气象预警（如台风、暴雨、冰雹等）]
  * [初步成熟，天气适宜，市场需求量大且紧急]
- 等待：暂不采收，等待更好时机
  * [初步成熟，需求量适中或小]
  * [未成熟，任何情况]


请以JSON格式返回决策：
{{
  "harvest_strategy": "urgent"或"wait"或"normal",
  "confidence": "high"或"medium"或"low",
  "reasons": ["理由1", "理由2", "理由3"],
  "key_factors": {{
    "maturity_status": "成熟度评估",
    "weather_suitability": "天气适宜性评估",
    "market_demand": "市场需求评估"
  }},
  "recommendations": ["建议1", "建议2", "建议3"]
}}
"""
        )

        response = llm.invoke(prompt.format(
            harvest_advice=harvest_advice,
            market_demand_report=market_demand_report
        )).content

        if '{' in response and '}' in response:
            json_start = response.find('{')
            json_end = response.rfind('}') + 1
            json_str = response[json_start:json_end]
            decision = json.loads(json_str)

            return json.dumps({
                'success': True,
                'decision': decision
            }, ensure_ascii=False, indent=2)
        else:
            return json.dumps({
                'success': False,
                'error': 'LLM响应格式不正确',
                'raw_response': response
            }, ensure_ascii=False)

    except Exception as e:
        return json.dumps({
            'success': False,
            'error': f'采收决策分析失败: {str(e)}'
        }, ensure_ascii=False)

@tool(description="Retrieve the cached crop query report for a crop and planting date.")
def get_query_report_tool(crop_type: str, planting_date: str, as_of: str = "") -> str:
    """Retrieve the cached crop query report for a crop and planting date."""
    if not crop_type or not planting_date:
        return "未提供作物类型和定植日期，无法获取报告。"

    cache_key = report_key(crop_type, planting_date, as_of)
    query_report = QUERY_REPORT_CACHE.get(cache_key, "")

    if query_report:
        return f"Query Agent报告（从缓存读取）：\n{query_report}"
    else:
        return f"缓存中未找到报告（缓存键: {cache_key}）。请先运行Query Agent生成报告。"

@tool(description="Retrieve market-demand evidence for the given crop.")
def get_market_demand_tool(crop_type: str, as_of: str = "") -> str:
    """Retrieve market-demand evidence for the given crop."""
    if not crop_type:
        return "未提供作物类型，无法获取市场需求报告。"

    try:
        from Agents.query_agent import market_demand_query_tool
        result = market_demand_query_tool.invoke({"crop_type": crop_type, "as_of": as_of})
        return result
    except Exception as e:
        return f"市场需求报告获取失败: {str(e)}"

@tool(description="Retrieve harvest advice from the farm-operation agent.")
def get_harvest_advice_tool(current_date: str, weather_info: str = "", weather_warning: str = "", crop_status: str = "") -> str:
    """Retrieve harvest advice from the farm-operation agent."""
    try:
        from Agents.farm_agent import harvest_advice_tool
        result = harvest_advice_tool.invoke({
            "current_date": current_date,
            "weather_info": weather_info,
            "weather_warning": weather_warning,
            "crop_status": crop_status
        })
        return result
    except Exception as e:
        return f"采收建议获取失败: {str(e)}"

@tool(description="Retrieve forecast evidence for downstream decision analysis.")
def weather_query_tool(start_date: str, days: int = 5, as_of: str = "") -> str:
    """Retrieve forecast evidence for downstream decision analysis."""
    try:
        from Agents.farm_agent import weather_forecast_tool
        weather_result = weather_forecast_tool.invoke({
            "start_date": start_date, "as_of": as_of,
            "days": days,
            "days_continue": False
        })

        processed_result = []
        for line in weather_result.split('\n'):
            if " - 适宜作业" in line or " - 不适宜作业" in line:
                line = line.split(' - ')[0]
            if line.strip().startswith("建议作业"):
                continue
            processed_result.append(line)

        return '\n'.join(processed_result)

    except Exception as e:
        return f"天气查询失败: {str(e)}"


class DecisionState(TypedDict):
    input: str
    output: str
    operation_type: str
    weather_forecast: str
    query_report: str
    spray_decision: dict
    plot_detections: dict
    harvest_advice: str
    market_demand_report: str
    harvest_decision: dict
    plan: list
    current_step: int
    plan_complete: bool
    execution_results: list
    crop_type: str
    planting_date: str
    current_date: str

    remaining_steps: list
    past_steps: Annotated[list, operator.add]
    messages: Annotated[list, operator.add]
    response: str

    shared_state_read: dict


def _format_shared_state_read(shared_state_read: Any) -> str:
    try:
        from shared_state.agent_interface import format_read_context_for_agent
        return format_read_context_for_agent(shared_state_read)
    except Exception:
        return ""


DECISION_TOOLS = [
    weather_query_tool,
    get_query_report_tool,
    spray_decision_tool,
    get_harvest_advice_tool,
    get_market_demand_tool,
    harvest_decision_tool,
]


def planner_node(state: DecisionState) -> dict:
    llm = get_llm()

    operation_type = state.get("operation_type", "田间管理")

    planner_system_prompt = """你是一个农业决策分析专家。请根据输入参数和当前作业类型制定详细的执行计划。

不同作业类型的执行策略：

田间管理（operation_type=田间管理）的步骤：
1. weather_query: 查询未来天气预报（使用 weather_query_tool）
2. get_query_report: 从缓存获取 query_agent 的作物病虫害查询报告（使用 get_query_report_tool）
3. spray_decision: 综合判定是否需要喷洒农药（使用 spray_decision_tool，传入天气和报告信息）

作物采收（operation_type=作物采收）的步骤：
1. get_harvest_advice: 获取 farm_agent 的采收建议（使用 get_harvest_advice_tool）
2. get_market_demand: 获取作物市场需求报告（使用 get_market_demand_tool）
3. harvest_decision: 综合判定采收策略（使用 harvest_decision_tool，传入采收建议和市场需求报告）

重要约束：
- 田间管理：只包含 weather_query, get_query_report, spray_decision 步骤
- 作物采收：只包含 get_harvest_advice, get_market_demand, harvest_decision 步骤
- 每个步骤的 description 要详尽具体，作为 executor 的任务指令
"""

    planner_llm = llm.with_structured_output(DecisionPlan)

    plan: DecisionPlan = planner_llm.invoke([
        SystemMessage(content=planner_system_prompt),
        HumanMessage(content=f"作业类型: {operation_type}\n输入参数: {state['input']}")
    ])

    print(f"=== Decision Agent Planner 生成计划 ===")
    print(f"作业类型: {operation_type}")
    print(f"步骤数: {len(plan.steps)}")
    for i, s in enumerate(plan.steps, 1):
        print(f"  {i}. [{s.step}] {s.description}")
    import json as _json
    print(f"##AGENT_EVENT## {_json.dumps({'type':'plan','agent':'Decision Agent','steps':[{'step':s.step,'desc':s.description} for s in plan.steps]},ensure_ascii=False)}")

    steps_as_dicts = [{"step": s.step, "description": s.description} for s in plan.steps]

    return {
        "plan": steps_as_dicts,
        "remaining_steps": steps_as_dicts,
        "past_steps": [],
        "messages": [],
        "current_step": 0,
        "plan_complete": False,
        "execution_results": [],
        "output": "",
        "response": "",
    }


def executor_node(state: DecisionState) -> dict:
    remaining = state.get("remaining_steps", [])
    if not remaining:
        return {"plan_complete": True}

    current_step = remaining[0]
    step_name = current_step.get("step", "")
    step_description = current_step.get("description", "")

    total_steps = len(state.get("plan", []))
    completed_steps = len(state.get("past_steps", []))
    step_index = completed_steps + 1

    print(f"\n=== Decision Agent Executor: [{step_name}] {step_description} ===")
    import json as _json
    print(f"##AGENT_EVENT## {_json.dumps({'type':'step_start','agent':'Decision Agent','step_name':step_name,'step_index':step_index,'total':total_steps,'desc':step_description},ensure_ascii=False)}")

    context_parts = [
        f"作业类型: {state.get('operation_type', '')}",
        f"当前日期: {state.get('current_date', '')}",
        f"作物类型: {state.get('crop_type', '')}",
        f"定植日期: {state.get('planting_date', '')}",
    ]

    past_steps = state.get("past_steps", [])
    if past_steps:
        context_parts.append("\n已完成的步骤摘要:")
        for ps in past_steps[-3:]:
            result_preview = str(ps.get("result", ""))[:300]
            context_parts.append(f"  [{ps['step']}]: {result_preview}")

    if state.get("weather_forecast"):
        context_parts.append(f"\n天气预报信息(已查询):\n{state['weather_forecast']}")
    if state.get("plot_detections"):
        context_parts.append("地块病害观测（PD-TR）：" + json.dumps(state["plot_detections"], ensure_ascii=False))
    if state.get("query_report"):
        context_parts.append(f"\n病虫害报告(已获取):\n{state['query_report'][:200]}...")
    if state.get("harvest_advice"):
        context_parts.append(f"\n采收建议(已获取):\n{state['harvest_advice'][:200]}...")
    if state.get("market_demand_report"):
        context_parts.append(f"\n市场需求报告(已获取):\n{state['market_demand_report'][:200]}...")

    _ss_read_ctx = _format_shared_state_read(state.get("shared_state_read"))
    if _ss_read_ctx:
        context_parts.append(_ss_read_ctx)

    context = "\n".join(context_parts)

    tool_hints = ""
    if step_name == "get_query_report":
        tool_hints = (
            f"\n调用 get_query_report_tool 时请使用以下参数:\n"
            f"  - crop_type: '{state.get('crop_type', '')}'\n"
            f"  - planting_date: '{state.get('planting_date', '')}'"
        )
    elif step_name == "weather_query":
        tool_hints = (
            f"\n调用 weather_query_tool 时请使用以下参数:\n"
            f"  - start_date: '{state.get('current_date', '')}'\n"
            f"  - days: 5"
        )
    elif step_name == "get_harvest_advice":
        tool_hints = (
            f"\n调用 get_harvest_advice_tool 时请使用以下参数:\n"
            f"  - current_date: '{state.get('current_date', '')}'\n"
            f"  - weather_info: (使用已查询的天气预报信息，如有)\n"
            f"  - weather_warning: ''\n"
            f"  - crop_status: ''"
        )
    elif step_name == "get_market_demand":
        tool_hints = (
            f"\n调用 get_market_demand_tool 时请使用以下参数:\n"
            f"  - crop_type: '{state.get('crop_type', '')}'"
        )
    elif step_name == "spray_decision":
        tool_hints = (
            f"\n调用 spray_decision_tool 时请使用以下参数:\n"
            f"  - weather_forecast: (使用已查询到的天气预报信息)\n"
            f"  - query_report: (使用已获取的病虫害报告)"
        )
    elif step_name == "harvest_decision":
        tool_hints = (
            f"\n调用 harvest_decision_tool 时请使用以下参数:\n"
            f"  - harvest_advice: (使用已获取的采收建议)\n"
            f"  - market_demand_report: (使用已获取的市场需求报告)"
        )

    executor_system_prompt = f"""你是一个无人农场决策 Agent，正在执行农业决策分析任务。

## 任务背景
{context}

## 当前步骤任务
步骤名称: [{step_name}]
任务描述: {step_description}
{tool_hints}

## 执行要求
1. 仔细阅读任务描述，选择合适的工具完成当前步骤
2. 可以连续调用多个工具，直到完成当前步骤的目标
3. 根据工具返回的结果进行推理和判断
4. 完成后给出清晰的结论和关键信息摘要
"""

    llm = get_llm()
    llm_with_tools = llm.bind_tools(DECISION_TOOLS)

    messages = [
        SystemMessage(content=executor_system_prompt),
        HumanMessage(content=f"请执行步骤 [{step_name}]: {step_description}")
    ]

    tool_node = ToolNode(DECISION_TOOLS)
    max_iterations = 8
    iteration = 0
    step_result = ""

    while iteration < max_iterations:
        iteration += 1
        model_reply = llm_with_tools.invoke(messages)
        messages.append(model_reply)

        if not model_reply.tool_calls:
            step_result = model_reply.content
            print(f"  [步骤完成] {step_result}")
            break

        print(f"  [工具调用] LLM 选择调用 {len(model_reply.tool_calls)} 个工具:")
        for tc in model_reply.tool_calls:
            print(f"    - {tc['name']}({json.dumps(tc['args'], ensure_ascii=False)})")

        bind_tool_dates(model_reply.tool_calls, state.get("current_date"))
        tool_results = tool_node.invoke({"messages": messages})
        tool_messages = tool_results["messages"]

        for tm in tool_messages:
            messages.append(tm)
            if hasattr(tm, 'content'):
                print(f"  [工具结果] {str(tm.content)[:200]}...")

        _extract_and_update_state_from_tool_results(state, model_reply.tool_calls, tool_messages)

    else:
        step_result = messages[-1].content if messages else "执行超时"
        print(f"  [警告] 步骤执行超过 {max_iterations} 次迭代")

    print()

    completed_step_record = {
        "step": step_name,
        "description": step_description,
        "result": step_result
    }

    step_header = f"=== Decision Agent 执行计划: {step_description} ===\n"
    new_output = state.get("output", "") + step_header + step_result + "\n\n"

    new_execution_results = state.get("execution_results", []) + [completed_step_record]

    return {
        "past_steps": [completed_step_record],
        "remaining_steps": remaining[1:],
        "messages": messages,
        "output": new_output,
        "execution_results": new_execution_results,
        "current_step": step_index,

        "weather_forecast": state.get("weather_forecast", ""),
        "query_report": state.get("query_report", ""),
        "harvest_advice": state.get("harvest_advice", ""),
        "market_demand_report": state.get("market_demand_report", ""),
        "spray_decision": state.get("spray_decision", {}),
        "harvest_decision": state.get("harvest_decision", {}),
    }

def _extract_and_update_state_from_tool_results(state: dict, tool_calls: list, tool_messages: list):
    for i, tc in enumerate(tool_calls):
        tool_name = tc.get("name", "")
        if i >= len(tool_messages):
            break
        tool_content = str(tool_messages[i].content) if hasattr(tool_messages[i], 'content') else ""

        if tool_name == "weather_query_tool":
            state["weather_forecast"] = tool_content

        elif tool_name == "get_query_report_tool":
            state["query_report"] = tool_content

        elif tool_name == "get_harvest_advice_tool":
            state["harvest_advice"] = tool_content

        elif tool_name == "get_market_demand_tool":
            state["market_demand_report"] = tool_content

        elif tool_name == "spray_decision_tool":
            try:
                result_data = json.loads(tool_content)
                if result_data.get('success'):
                    state["spray_decision"] = result_data.get('decision', {})
            except Exception:
                pass

        elif tool_name == "harvest_decision_tool":
            try:
                result_data = json.loads(tool_content)
                if result_data.get('success'):
                    state["harvest_decision"] = result_data.get('decision', {})
            except Exception:
                pass


def replanner_node(state: DecisionState) -> dict:
    remaining = state.get("remaining_steps", [])

    if not remaining:
        past_steps = state.get("past_steps", [])
        summary_parts = [
            f"=== 农业决策分析完成 ===",
            f"作业类型: {state.get('operation_type', '')}",
            f"作物类型: {state.get('crop_type', '')}",
            f"当前日期: {state.get('current_date', '')}",
            f"共完成 {len(past_steps)} 个步骤\n"
        ]
        for ps in past_steps:
            preview = str(ps.get("result", ""))
            summary_parts.append(f"【{ps['step']}】{ps['description']}\n{preview}\n")

        final_response = "\n".join(summary_parts)
        return {
            "response": final_response,
            "plan_complete": True,
            "output": state.get("output", "") + final_response
        }

    llm = get_llm()

    past_steps = state.get("past_steps", [])
    past_summary = "\n".join([
        f"[{ps['step']}] {ps['description']}: {str(ps.get('result', ''))[:200]}"
        for ps in past_steps
    ])

    remaining_summary = "\n".join([
        f"[{rs['step']}] {rs['description']}"
        for rs in remaining
    ])

    replanner_system_prompt = """你是农业决策分析的复核专家。请评估已完成的步骤结果，决定是继续执行剩余步骤还是提前结束任务。

判断规则：
1. 如果天气查询失败，仍需继续执行决策步骤（使用已有信息）
2. 如果某关键步骤失败（工具调用错误），继续执行剩余步骤，但在结果中注明
3. 一般情况下，应继续执行所有剩余步骤
4. 只有在所有步骤都完成后，才输出 action='finish' 并生成最终汇总报告

请根据已完成步骤的结果，输出决策：
- 若还有剩余步骤需执行：action='continue'，remaining_steps 填入剩余步骤列表（可删减不需要的步骤），response 留空
- 若任务全部完成：action='finish'，response 填入最终汇总报告，remaining_steps 留空"""

    replanner_llm = llm.with_structured_output(DecisionReplannerDecision)

    result: DecisionReplannerDecision = replanner_llm.invoke([
        SystemMessage(content=replanner_system_prompt),
        HumanMessage(content=f"""
已完成步骤:
{past_summary}

剩余待执行步骤:
{remaining_summary}

请输出决策（action='continue' 继续执行 / action='finish' 任务完成）。
""")
    ])

    if result.action == "finish":
        print(f"=== Decision Agent Replanner 决定结束 ===")
        return {
            "response": result.response,
            "plan_complete": True,
            "output": state.get("output", "") + "\n" + result.response
        }
    else:
        new_remaining = [{"step": s.step, "description": s.description} for s in result.remaining_steps]

        if not new_remaining:
            new_remaining = remaining
        print(f"=== Decision Agent Replanner 决定继续，剩余 {len(new_remaining)} 步 ===")
        return {
            "remaining_steps": new_remaining,
        }

def should_end(state: DecisionState) -> str:
    if state.get("plan_complete") or not state.get("remaining_steps"):
        return END
    return "executor"


def create_decision_agent():
    workflow = StateGraph(DecisionState)

    workflow.add_node("planner", planner_node)
    workflow.add_node("executor", executor_node)
    workflow.add_node("replanner", replanner_node)

    workflow.add_edge(START, "planner")
    workflow.add_edge("planner", "executor")
    workflow.add_edge("executor", "replanner")

    workflow.add_conditional_edges(
        "replanner",
        should_end,
        {
            "executor": "executor",
            END: END
        }
    )

    return workflow.compile()
