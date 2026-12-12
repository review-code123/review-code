from Agents.replay import archived_weather, bind_tool_dates, exclusive_end, missing_weather
import logging
from langchain_core.tools import tool
from langchain_core.prompts import PromptTemplate
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import START, END
from langgraph.prebuilt import ToolNode
from typing_extensions import TypedDict
from typing import List, Annotated, Any, Literal
from langgraph.graph import StateGraph
from pydantic import BaseModel, Field
from datetime import datetime, timedelta
import operator
import requests
import json
import ast
import re
from farm_inputs.farm_resources_config import ZD_OPERATION_CONFIG as _ZD_CFG
from farm_inputs.llm_config import get_llm, get_db_config, get_weather_forecast_config, get_weather_warning_config



class PlotAssessment(BaseModel):
    action_id: str
    label: Literal["monitor", "delay", "revise", "cancel", "activate"]
    support: List[str] = Field(description="Paths of the typed agronomic records used")
    rationale: str


class MissionAssessment(BaseModel):
    actions: List[PlotAssessment]


def assess_plot_actions(state, pending, evidence):
    """Assign intentions before the independent execution-entry check."""
    prompt = """按地块和作业评估农艺意图，返回每个候选的 action_id、label、依据字段路径和原因。
monitor 表示继续观察，delay 表示推迟已有意图，revise 表示方案或依据需要修订，
cancel 表示终止当前候选，activate 表示农艺依据支持当前作业。
依据作物、天气、地块、历史和目标判断。机器竞争、库存和路径由调度器评估。
support 中仅可填写本次输入中实际使用的字段路径。缺失或矛盾的必要农艺依据应标为 revise。"""
    data = {"objective": state.get("input"), "date": state.get("current_date"),
            "candidates": dict(pending),
            "evidence": evidence}
    try:
        result = get_llm().with_structured_output(MissionAssessment).invoke([
            SystemMessage(content=prompt),
            HumanMessage(content=json.dumps(data, ensure_ascii=False, default=str))])
        return {a.action_id: a for a in result.actions}
    except Exception as exc:
        logging.warning("农艺意图评估失败：%s", exc)
        return {}


class PlanStep(BaseModel):
    step: str = Field(description="Step name as an English identifier")
    description: str = Field(description="Detailed step description used as the executor task instruction")

class Plan(BaseModel):
    operation_type: str = Field(description="Operation type: tillage/seeding, field management, or harvest")
    input_date: str = Field(description="User-provided date in YYYY-MM-DD format")
    target_date: str = Field(description="Actual operation start date in YYYY-MM-DD format")
    strategy: str = Field(description="Strategy type: farming_preparation, field_management, or harvest")
    steps: List[PlanStep] = Field(description="Ordered list of execution steps")

class Response(BaseModel):
    response: str = Field(description="Final user-facing summary output")

class Replan(BaseModel):
    remaining_steps: List[PlanStep] = Field(description="List of remaining execution steps")

class ReplannerDecision(BaseModel):
    action: str = Field(
        description="Decision type: 'continue' keeps executing remaining steps; 'finish' marks the task complete"
    )
    remaining_steps: List[PlanStep] = Field(
        default_factory=list,
        description="Remaining steps when action='continue'; may match the original list or omit unnecessary steps"
    )
    response: str = Field(
        default="",
        description="Final user-facing summary report when action='finish'"
    )

@tool(description="Check whether the target farm-operation date has been reached.")
def date_tool(target_date: str, input_date: str = None) -> str:
    """Check whether the target farm-operation date has been reached."""
    if input_date:
        current_date = datetime.strptime(input_date, "%Y-%m-%d")
    else:
        current_date = datetime.now()

    target = datetime.strptime(target_date, "%Y-%m-%d")

    if current_date >= target:
        return f"当前日期: {current_date.strftime('%Y-%m-%d')}, 已达到作业开始日期 {target_date}"
    else:
        days_left = (target - current_date).days
        return f"当前日期: {current_date.strftime('%Y-%m-%d')}, 距离作业开始日期还有 {days_left} 天"

@tool(description="Evaluate weather forecast windows for farm machinery operations.")
def weather_forecast_tool(city: str = None, start_date: str = "", days: int = 5, days_continue: bool = True, as_of: str = "") -> str:
    """Evaluate weather forecast windows for farm machinery operations."""
    weather_config = get_weather_forecast_config()

    if city is None:
        city = weather_config["default_city"]

    archived = archived_weather(as_of, city, "forecast") if as_of else None
    if as_of and archived is None:
        return missing_weather(as_of)

    apiUrl = weather_config["api_url"]
    apiKey = weather_config["api_key"]

    requestParams = {
        'key': apiKey,
        'city': city,
    }

    def get_temperature_threshold_from_db():
        try:
            from farm_inputs.farm_resources_config import get_environment_threshold
            threshold = get_environment_threshold("temperature")
            if threshold and len(threshold) >= 2:
                return float(threshold[0]), float(threshold[1])
            print("未在 environment_thresholds 表中找到 temperature 阈值，使用默认温度阈值 -5°C 到 25°C")
        except Exception as e:
            print(f"读取 environment_thresholds.temperature 失败，使用默认温度阈值 -5°C 到 25°C: {e}")
        return -5.0, 25.0

    temperature_min, temperature_max = get_temperature_threshold_from_db()

    def parse_temperature_range(temperature_text):
        values = re.findall(r"-?\d+(?:\.\d+)?", str(temperature_text or ""))
        if not values:
            return None
        temperatures = [float(value) for value in values]
        return min(temperatures), max(temperatures)

    def matches_temperature_threshold(day):
        temperature_range = parse_temperature_range(day.get('temperature', ''))
        if temperature_range is None:
            return True
        min_temp, max_temp = temperature_range
        return min_temp >= temperature_min and max_temp <= temperature_max

    def apply_temperature_thresholds(suitability_list, days_data, days_continue):
        filtered = [
            bool(suitable) and matches_temperature_threshold(day)
            for day, suitable in zip(days_data, suitability_list)
        ]
        if not days_continue:
            return filtered
        return [
            suitable and (
                (index > 0 and filtered[index - 1]) or
                (index < len(filtered) - 1 and filtered[index + 1])
            )
            for index, suitable in enumerate(filtered)
        ]

    def can_do_farm_work(day):
        try:
            temp_str = day.get('temperature', '').replace('℃', '')
            weather = day.get('weather', '')

            llm = get_llm()

            prompt = PromptTemplate.from_template(
                """
                你是一位专业的农业气象专家。请根据天气预报信息，判断当日是否适宜进行农业作业。

                天气信息：
                - 温度范围: {temperature}
                - 天气状况: {weather}

                判断标准：
                1. 温度条件：
                   - 温度阈值来自数据库 environment_thresholds 表的 temperature 配置
                   - 最低温度应不低于 {temperature_min}°C
                   - 最高温度应不高于 {temperature_max}°C
                   - 适宜温度范围：{temperature_min}°C 到 {temperature_max}°C

                2. 天气状况：
                   - 晴天、多云、阴天：适宜作业（晴转多云或其他没有雨雪天气均视为适宜作业）
                   - 小雨：不适宜作业（可能影响作业质量）
                   - 中雨、大雨、暴雨：严禁作业
                   - 雪天、冰雹、大风等极端天气：严禁作业

                3. 综合考虑：
                   - 优先考虑作业安全
                   - 考虑对作业质量的影响
                   - 考虑农机设备的正常运行


                请基于以上标准，判断当日是否适宜农业作业。

                请严格按照以下格式回答（只返回True或False，不要添加其他内容）：
                True
                或
                False
                """
            )

            response = llm.invoke(prompt.format(
                temperature=temp_str if temp_str else "未知",
                weather=weather if weather else "未知",
                temperature_min=temperature_min,
                temperature_max=temperature_max
            )).content

            response = response.strip().upper()

            if 'TRUE' in response:
                return matches_temperature_threshold(day)
            elif 'FALSE' in response:
                return False
            else:
                print(f"警告: LLM返回格式不正确 - {response}")
                return False

        except Exception as e:
            print(f"LLM判断农业作业适宜性失败: {str(e)}")
            return False

    def can_do_farm_work_batch(days_data, days_continue=True):
        try:
            def to_bool(value):
                if isinstance(value, bool):
                    return value
                if isinstance(value, (int, float)):
                    return bool(value)
                if isinstance(value, str):
                    return value.strip().lower() in ("true", "1", "yes", "y", "是", "适宜")
                return bool(value)

            if not days_data:
                return []
            if len(days_data) == 1:
                single_day_result = [can_do_farm_work(days_data[0])]
                return apply_temperature_thresholds(single_day_result, days_data, days_continue)

            llm = get_llm()

            weather_info = ""
            for i, day in enumerate(days_data, 1):
                date = day.get('date', '')
                temp = day.get('temperature', '').replace('℃', '')
                weather = day.get('weather', '')
                weather_info += f"第{i}天({date}): {weather}, {temp}\n"

            prompt = PromptTemplate.from_template(
                     """
                你是一位专业的农业气象专家。请根据多日天气预报信息，判断每日是否适宜进行农业作业。

                天气信息： {weather_info}
                是否需要连续性判断：{days_continue}

                判断标准：

                1. 单日基础条件：
                   - 温度范围来自数据库 environment_thresholds 表的 temperature 配置
                   - 温度范围：{temperature_min}°C 到 {temperature_max}°C 为适宜（最低温 ≥ {temperature_min}°C 且最高温 ≤ {temperature_max}°C）
                   - 天气状况：晴天、多云、阴天为适宜；小雨、中雨、大雨、暴雨、雪天等为不适宜

                2. 连续性判断规则（当"是否需要连续性判断"为"是"时）：
                   第一步：逐天判断每天是否满足单日基础条件，得到初步结果。
                   第二步：在初步结果中，找出所有由"连续相邻且都满足基础条件的天"组成的连续段。
                   第三步：连续段长度 ≥ 2 的，段内所有天标记为"适宜"；长度 = 1 的孤立天（前后均不满足基础条件），即使自身满足基础条件也标记为"不适宜"。
                   关键原则：只要某天与其紧邻的前一天或后一天中至少一天也满足基础条件，即可形成连续段，该天就标记为"适宜"。

                   当"是否需要连续性判断"为"否"时：直接用单日基础条件判断每天，满足即"适宜"，不考虑连续性。

                3. 综合考虑：
                   - 优先考虑作业安全
                   - 根据是否需要连续性判断，灵活安排作业策略


                连续性判断示例说明：
                注意：以下示例只用于说明连续性规则；实际温度阈值必须使用数据库读取到的 {temperature_min}°C 到 {temperature_max}°C。

                示例1（全部不适宜——原因是适宜天彼此不相邻，无法构成连续段）：
                 - 第1天: 晴天, -3/7℃ → 满足基础条件，但前后均无相邻适宜天（第2天小雨不满足），孤立单天 - 不适宜作业
                 - 第2天: 小雨, -4/7℃ → 天气不满足基础条件 - 不适宜作业
                 - 第3天: 小雨, -3/3℃ → 天气不满足基础条件 - 不适宜作业
                 - 第4天: 晴天, -6/3℃ → 温度不满足基础条件（最低-6°C < -5°C）- 不适宜作业
                 - 第5天: 多云, -7/8℃ → 温度不满足基础条件（最低-7°C < -5°C）- 不适宜作业
                 预期输出：[False, False, False, False, False]

                示例2（第4-5天适宜——因为这两天相邻且都满足基础条件，构成长度≥2的连续段）：
                 - 第1天: 晴天, -3/7℃ → 满足基础条件，但第2天不满足，孤立单天 - 不适宜作业
                 - 第2天: 小雨, -4/7℃ → 天气不满足基础条件 - 不适宜作业
                 - 第3天: 小雨, -3/3℃ → 天气不满足基础条件 - 不适宜作业
                 - 第4天: 晴天, -3/3℃ → 满足基础条件，且第5天也满足，相邻构成连续段（长度2） - 适宜作业
                 - 第5天: 多云, -2/8℃ → 满足基础条件，且第4天也满足，相邻构成连续段（长度2） - 适宜作业
                 预期输出：[False, False, False, True, True]

                示例3（全部适宜——5天连续满足基础条件，构成长度=5的连续段，全部标记为适宜）：
                 - 第1天: 多云, 6/14℃ → 满足基础条件，与第2天相邻构成连续段 - 适宜作业
                 - 第2天: 阴天, 6/19℃ → 满足基础条件，与第1、3天相邻 - 适宜作业
                 - 第3天: 多云, 3/16℃ → 满足基础条件，与第2、4天相邻 - 适宜作业
                 - 第4天: 多云, 1/15℃ → 满足基础条件，与第3、5天相邻 - 适宜作业
                 - 第5天: 多云, 2/13℃ → 满足基础条件，与第4天相邻构成连续段 - 适宜作业
                 预期输出：[True, True, True, True, True]

                 非连续性判断示例说明：

                 示例1：
                 - 第1天: 晴天, -3/7℃ - 适宜作业
                 - 第2天: 小雨, -4/7℃ - 不适宜作业（小雨不满足基础条件）
                 - 第3天: 小雨, -3/3℃ - 不适宜作业（小雨不满足基础条件）
                 - 第4天: 晴天, -3/3℃ - 适宜作业
                 - 第5天: 多云, -7/8℃ - 不适宜作业（温度不满足基础条件）


                请严格按照以下Python列表格式返回（只返回列表，不要添加其他内容）：
                 [True, False, False, True, True]
                 或
                 [False, False, False, False, False]



                列表的每个元素对应每一天是否适宜作业（True=适宜，False=不适宜），顺序与输入天气信息一致。
                """
            )

            response = llm.invoke(prompt.format(
                weather_info=weather_info,
                days_continue="是" if days_continue else "否",
                temperature_min=temperature_min,
                temperature_max=temperature_max
            )).content

            response = response.strip()

            try:
                result_list = ast.literal_eval(response)
                if isinstance(result_list, tuple):
                    result_list = list(result_list)

                if isinstance(result_list, list):
                    bool_list = [to_bool(x) for x in result_list[:len(days_data)]]
                    if len(bool_list) < len(days_data):
                        bool_list.extend(
                            can_do_farm_work(day)
                            for day in days_data[len(bool_list):]
                        )
                    return apply_temperature_thresholds(bool_list, days_data, days_continue)
                else:
                    fallback_list = [can_do_farm_work(day) for day in days_data]
                    return apply_temperature_thresholds(fallback_list, days_data, days_continue)

            except Exception as parse_error:
                print(f"警告: LLM返回格式解析失败")
                print(f"  返回内容: {response}")
                print(f"  解析错误: {parse_error}")

                fallback_list = [can_do_farm_work(day) for day in days_data]
                return apply_temperature_thresholds(fallback_list, days_data, days_continue)

        except Exception as e:
            print(f"LLM批量判断失败，回退到单日判断: {str(e)}")
            fallback_list = [can_do_farm_work(day) for day in days_data]
            return apply_temperature_thresholds(fallback_list, days_data, days_continue)

    try:
        response = None if as_of else requests.get(apiUrl, params=requestParams, timeout=10)
        if as_of or response.status_code == 200:
            responseResult = archived if as_of else response.json()

            if responseResult['error_code'] == 0:
                all_weather = responseResult['result']['future']

                if start_date:
                    start_dt = datetime.strptime(start_date, "%Y-%m-%d")
                    filtered_weather = [d for d in all_weather
                                        if datetime.strptime(d['date'], "%Y-%m-%d") >= start_dt]
                    future_weather = filtered_weather[:days]
                else:
                    future_weather = all_weather[:days]

                if as_of and not future_weather:
                    return missing_weather(as_of)
                suitable_days = []
                weather_report = f"{city}从{start_date}开始未来{days}天天气预报:\n"

                suitability_list = can_do_farm_work_batch(future_weather, days_continue=days_continue)

                for i, (day, suitable) in enumerate(zip(future_weather, suitability_list), 1):
                    weather_report += f"第{i}天({day['date']}): {day['weather']}, {day['temperature']}"
                    if suitable:
                        weather_report += " - 适宜作业\n"
                        suitable_days.append(i)
                    else:
                        weather_report += " - 不适宜作业\n"

                if suitable_days:
                    first_day_date = future_weather[suitable_days[0] - 1]['date']
                    weather_report += f"\n建议作业日期: 第{suitable_days[0]}天({first_day_date})"

                return weather_report
            else:
                return f"天气API返回错误: {responseResult['reason']}"
        else:
            return f"天气API请求失败，状态码: {response.status_code}"

    except Exception as e:
        return f"天气API查询异常: {str(e)}"

_cached_resource_requirements = {}
_cached_task_cancellation_summary = None
_cached_field_status = None


def extract_resource_sections(text):
    lines = text.split('\n')
    result_lines = []
    in_resource_section = False

    for line in lines:
        if "### 资源需求清单" in line:
            in_resource_section = True
            result_lines.append(line)

        elif in_resource_section:
            if line.strip().startswith("### ") and "资源需求清单" not in line:
                break
            else:
                result_lines.append(line)

    return '\n'.join(result_lines)

@tool(description="Query machine, material, and resource requirements for the requested operation.")
def resource_query_tool(operation_type: str, force_refresh: bool = False, as_of: str = "") -> str:
    """Query machine, material, and resource requirements for the requested operation."""
    global _cached_resource_requirements

    cache_key = (operation_type, as_of) if as_of else operation_type
    if not force_refresh and cache_key in _cached_resource_requirements:
        cached_result = _cached_resource_requirements[cache_key]

        extracted_sections = extract_resource_sections(cached_result)
        return f"【缓存的资源需求清单】\n{extracted_sections}"

    def get_plot_summary_data():
        try:
            import sys
            import os
            sys.path.append(os.path.dirname(os.path.abspath(__file__)))
            from scheduling.Geng_Zhong import DatabaseLogger

            sessions = DatabaseLogger.query_sessions()

            plot_summary_data = []

            if as_of:
                sessions = [row for row in sessions if (row[2] or row[1]) and str(row[2] or row[1])[:10] <= as_of]
            for session in sessions[:3]:
                session_id, start_time, end_time, status = session
                logs = DatabaseLogger.query_logs(session_id)
                if as_of:
                    logs = [row for row in logs if row[0] and str(row[0])[:10] <= as_of]

                session_data = {
                    "session_id": session_id,
                    "start_time": str(start_time),
                    "end_time": str(end_time),
                    "status": status,
                    "plot_summaries": []
                }

                capturing_summary = False
                current_summary = []

                for timestamp, content in logs:
                    if "=== 完成作业的地块 ===" in content:
                        capturing_summary = True
                        current_summary = [content]
                        continue

                    if capturing_summary:
                        if any(end_marker in content for end_marker in
                               ["任务完成后的仓库状态", "=== ", "所有地块的任务都成功完成，无任务被取消"]):

                            if current_summary:
                                session_data["plot_summaries"].append({
                                    "timestamp": str(timestamp),
                                    "content": "\n".join(current_summary)
                                })
                                current_summary = []
                            capturing_summary = False
                        else:
                            if any(keyword in content for keyword in ["地块", "面积", "使用物料", "使用农机具", "亩"]):
                                current_summary.append(content.strip())

                if current_summary:
                    session_data["plot_summaries"].append({
                        "timestamp": "latest",
                        "content": "\n".join(current_summary)
                    })

                if session_data["plot_summaries"]:
                    plot_summary_data.append(session_data)

            return plot_summary_data
        except Exception as e:
            print(f"获取地块作业完成总结数据失败: {e}")
            return []

    plot_summary_data = get_plot_summary_data()

    llm = get_llm()

    if plot_summary_data:
        prompt = PromptTemplate.from_template(
            """你是一个农业资源规划专家。请基于完成作业的地块的数据分析并生成{operation_type}阶段的确定资源需求清单。

            当前作业类型: {operation_type}

            地块作业完成总结数据:{plot_summary_data}

            请基于地块作业完成总结数据分析，生成一个确定的、具体的资源需求清单。要求：

            1. 统计分析历史地块总结中的物料使用模式（肥料类型、种子用量等），计算平均每亩需求量，注意：只计算用到的地块，而不是计算总量后除以总面积
            2. 统计分析历史使用的农机具配置，识别并列出所有曾经使用过的农机具（包括具体型号编号）
            3. 基于地块面积和历史数据，给出具体的物料数量需求，并体现在资源需求清单中，计算方法为平均每亩需求量乘以平均地块面积乘以地块数（地块数一般为5）
            4. 在农机具清单中列出历史数据中出现的所有农机具名称，不要遗漏任何设备

            请严格按以下格式返回确定的资源需求清单:

            ## {operation_type}阶段确定资源需求清单

            ### 历史地块作业数据分析
            - 分析的地块总数: [数量]个地块
            - 平均地块面积: [面积]亩
            - 主要作业类型: [作业类型列表]

            ### 物料需求分析（基于历史数据）
            #### 肥料需求（如适用）
            - 氮肥: 平均每亩[数量]吨
            - 磷肥: 平均每亩[数量]吨
            - 钾肥: 平均每亩[数量]吨

            #### 种子需求（如适用）
            - 种子: 平均每亩[数量]克

             ### 资源配置建议
            - 基于历史数据的最优配置方案

            ### 农机具配置分析（基于历史实际使用）
            #### 最常用农机具组合
            - [农机具名称]: 历史使用频率[百分比]%
            - [农机具名称]: 历史使用频率[百分比]%

            ### 资源需求清单
            === 物料清单 ===
            - 氮肥: [具体数量]吨（如需要）
            - 磷肥: [具体数量]吨（如需要）
            - 钾肥: [具体数量]吨（如需要）
            - 种子: [具体数量]克（如需要）

            === 农机具清单 ===
            列出历史数据中所有使用过的农机具名称,显示型号,并进行汇总分类，格式为：
            - xx机: [xx机1（型号：xx）, xx机3（型号：xx）]
            - xx机: [xx机1（型号：xx）, xx机2（型号：xx）, xx机3（型号：xx）]

            注意：物料清单必须给出具体的数字，基于历史地块总结数据进行精确计算。农机具清单必须列出历史数据中所有使用过的农机具名称（包括具体型号如"耕整机1"、"播种机2"等），并进行汇总分类，（如耕整机: [耕整机1, 耕整机3] 播种机: [播种机1, 播种机2, 播种机3]）不要遗漏任何设备。如果某类资源在历史数据中未使用，则标注"不需要"。不要在输出中体现计算过程。
            """
        )

        plot_summary_str = ""
        for session in plot_summary_data:
            plot_summary_str += f"\n会话 {session['session_id']} ({session['start_time']} - {session['end_time']}):\n"
            for summary in session['plot_summaries']:
                plot_summary_str += f"  【{summary['timestamp']}】\n"
                plot_summary_str += f"  {summary['content']}\n"

        try:
            response = llm.invoke(prompt.format(
                operation_type=operation_type,
                plot_summary_data=plot_summary_str
            )).content

            _cached_resource_requirements[cache_key] = response

            return f"【资源需求提示】\n{response}"

        except Exception as e:
            print(f"LLM分析生成资源需求失败: {e}")
            return f"LLM分析失败，但{operation_type}阶段通常需要基本的农机具和物资配置。请检查历史数据连接或联系系统管理员。"

    else:
        return f"暂无{operation_type}阶段的地块作业完成总结数据可供分析。建议首次运行系统生成历史记录后再次查询以获得更准确的资源配置建议。"

def get_cached_resource_requirements(operation_type: str, as_of: str = "") -> str:
    global _cached_resource_requirements

    key = (operation_type, as_of) if as_of else operation_type
    if key in _cached_resource_requirements:
        cached_result = _cached_resource_requirements[key]

        extracted_sections = extract_resource_sections(cached_result)
        return f"【资源需求提示】\n{extracted_sections}"
    else:
        return f"【资源需求提示】\n暂无 {operation_type} 阶段的资源需求数据，请先进行初次规划以生成资源需求清单"

@tool(description="Retrieve field status evidence for the requested operation date.")
def query_field_status_tool(target_date: str, force_refresh: bool = False) -> str:
    """Retrieve field status evidence for the requested operation date."""
    global _cached_field_status

    if not force_refresh and _cached_field_status is not None:
        cached_date = _cached_field_status.get('date', '')
        if cached_date == target_date:
            return _cached_field_status.get('data', '{}')

    try:
        import pymysql
        import re
        from datetime import datetime

        try:
            target_dt = datetime.strptime(target_date, "%Y-%m-%d")
        except ValueError:
            return json.dumps({"error": "日期格式错误，应为YYYY-MM-DD"}, ensure_ascii=False)

        db_config = get_db_config()

        conn = pymysql.connect(**db_config)
        cursor = conn.cursor()

        cursor.execute('SELECT id FROM sessions_G ORDER BY start_time DESC')
        session_results = cursor.fetchall()

        if not session_results:
            conn.close()
            result = json.dumps({"error": "未找到任何会话记录"}, ensure_ascii=False)
            return result

        all_logs = []
        for session_id_tuple in session_results:
            session_id = session_id_tuple[0]
            cursor.execute(
                'SELECT timestamp, content FROM logs_G WHERE session_id = %s AND timestamp < %s ORDER BY timestamp',
                (session_id, exclusive_end(target_date))
            )
            session_logs = cursor.fetchall()
            all_logs.extend(session_logs)

        conn.close()

        records = []
        capturing = False

        for timestamp, content in all_logs:
            log_date = timestamp.strftime("%Y-%m-%d") if hasattr(timestamp, 'strftime') else str(timestamp).split()[0]

            if len(records) == 0 and len(all_logs) > 0 and not hasattr(query_field_status_tool, '_debug_shown'):
                query_field_status_tool._debug_shown = True

            if log_date != target_date:
                continue

            if "正在处理组合" in content:
                capturing = True
                continue

            if capturing and "生成任务列表" in content:
                capturing = False
                continue

            if capturing:
                match = re.search(r'叶片黄化程度[：:]\s*(\d+)[,，]\s*根部膨大程度[：:]\s*(\d+)', content)
                if match:
                    leaf_yellowing = int(match.group(1))
                    root_expansion = int(match.group(2))

                    records.append({
                        "timestamp": timestamp.strftime("%Y-%m-%d %H:%M:%S") if hasattr(timestamp, 'strftime') else str(timestamp),
                        "leaf_yellowing": leaf_yellowing,
                        "root_expansion": root_expansion
                    })
                else:
                    pass

        result_data = {
            "date": target_date,
            "record_count": len(records),
            "records": records
        }

        result_json = json.dumps(result_data, ensure_ascii=False, indent=2)

        _cached_field_status = {
            "date": target_date,
            "data": result_json
        }

        return result_json

    except pymysql.Error as db_err:
        return json.dumps({"error": f"数据库错误: {str(db_err)}"}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"error": f"查询失败: {str(e)}"}, ensure_ascii=False)

def extract_crop_status_from_logs(all_logs, target_date: str):
    import re

    records = []
    capturing = False
    current_plot_id = None

    for timestamp, content in all_logs:
        log_date = timestamp.strftime("%Y-%m-%d") if hasattr(timestamp, 'strftime') else str(timestamp).split()[0]

        if log_date != target_date:
            continue

        plot_match = re.search(r'正在处理组合\s+(\d+)/\d+[，,]\s*地块\s+(\d+)/\d+', content)
        if plot_match:
            capturing = True
            current_plot_id = int(plot_match.group(2))
            continue

        if capturing and ("生成任务列表" in content or "最终任务列表" in content):
            capturing = False
            current_plot_id = None
            continue

        if capturing and current_plot_id is not None:
            match = re.search(r'叶片黄化程度[：:]\s*(\d+)[,，]\s*根部膨大程度[：:]\s*(\d+)', content)
            if match:
                leaf_yellowing = int(match.group(1))
                root_expansion = int(match.group(2))

                records.append({
                    "timestamp": timestamp.strftime("%Y-%m-%d %H:%M:%S") if hasattr(timestamp, 'strftime') else str(timestamp),
                    "plot_id": current_plot_id,
                    "leaf_yellowing": leaf_yellowing,
                    "root_expansion": root_expansion
                })

    return records

@tool(description="Retrieve enhanced per-plot field status evidence for operation planning.")
def query_field_status_tool_enhanced(target_date: str, force_refresh: bool = False) -> str:
    """Retrieve enhanced per-plot field status evidence for operation planning."""
    global _cached_field_status

    if not force_refresh and _cached_field_status is not None:
        cached_date = _cached_field_status.get('date', '')
        if cached_date == target_date:
            return _cached_field_status.get('data', '{}')

    try:
        import pymysql
        from datetime import datetime

        try:
            target_dt = datetime.strptime(target_date, "%Y-%m-%d")
        except ValueError:
            return json.dumps({"error": "日期格式错误，应为YYYY-MM-DD"}, ensure_ascii=False)

        db_config = get_db_config()

        database_configs = [
            {"sessions_table": "sessions_G", "logs_table": "logs_G", "source": "田间管理"},
            {"sessions_table": "sessions_S", "logs_table": "logs_S", "source": "作物采收"}
        ]

        records = []
        data_source = None

        for db_conf in database_configs:
            sessions_table = db_conf["sessions_table"]
            logs_table = db_conf["logs_table"]
            source = db_conf["source"]

            try:
                conn = pymysql.connect(**db_config)
                cursor = conn.cursor()

                cursor.execute(f'SELECT id FROM {sessions_table} ORDER BY start_time DESC')
                session_results = cursor.fetchall()

                if not session_results:
                    conn.close()
                    continue

                all_logs = []
                for session_id_tuple in session_results:
                    session_id = session_id_tuple[0]
                    cursor.execute(
                        f'SELECT timestamp, content FROM {logs_table} WHERE session_id = %s AND timestamp < %s ORDER BY timestamp',
                        (session_id, exclusive_end(target_date))
                    )
                    session_logs = cursor.fetchall()
                    all_logs.extend(session_logs)

                conn.close()

                records = extract_crop_status_from_logs(all_logs, target_date)

                if records:
                    data_source = source
                    break

            except pymysql.Error as db_err:
                continue

        if records:
            result_data = {
                "date": target_date,
                "source": data_source,
                "record_count": len(records),
                "records": records
            }
        else:
            result_data = {
                "date": target_date,
                "source": "无",
                "record_count": 0,
                "records": [],
                "message": f"在田间管理和作物采收数据库中均未找到 {target_date} 的作物状态数据"
            }

        result_json = json.dumps(result_data, ensure_ascii=False, indent=2)

        _cached_field_status = {
            "date": target_date,
            "data": result_json
        }

        return result_json

    except Exception as e:
        return json.dumps({"error": f"查询失败: {str(e)}"}, ensure_ascii=False)

def extract_and_save_task_cancellation_summary(extraction_time=None, target_session_id=None, operation_type=None):
    global _cached_task_cancellation_summary

    try:
        import sys
        import os
        import pymysql
        sys.path.append(os.path.dirname(os.path.abspath(__file__)))

        if operation_type and "田间管理" in operation_type:
            sessions_table = "sessions_G"
            logs_table = "logs_G"
        elif operation_type and "作物采收" in operation_type:
            sessions_table = "sessions_S"
            logs_table = "logs_S"
        else:
            sessions_table = "sessions"
            logs_table = "logs"

        db_config = get_db_config()

        conn = pymysql.connect(**db_config)
        cursor = conn.cursor()
        cutoff = exclusive_end(extraction_time.date().isoformat()) if extraction_time else None
        cursor.execute(f'SELECT id, start_time, end_time, status FROM {sessions_table} '
                       'WHERE (%s IS NULL OR COALESCE(end_time, start_time) < %s) ORDER BY start_time DESC',
                       (cutoff, cutoff))
        sessions = cursor.fetchall()
        conn.close()

        if not sessions:
            _cached_task_cancellation_summary = None

            return None

        if target_session_id:
            target_session = None
            for session in sessions:
                session_id, start_time, end_time, status = session
                if session_id == target_session_id:
                    target_session = session
                    break

            if not target_session:
                _cached_task_cancellation_summary = None
                return None

            session_id, start_time, end_time, status = target_session
        else:
            latest_session = sessions[0]
            session_id, start_time, end_time, status = latest_session

        conn = pymysql.connect(**db_config)
        cursor = conn.cursor()
        cursor.execute(f'SELECT timestamp, content FROM {logs_table} WHERE session_id = %s '
                       'AND (%s IS NULL OR timestamp < %s) ORDER BY timestamp', (session_id, cutoff, cutoff))
        logs = cursor.fetchall()
        conn.close()

        completed_plots_info = ""
        capturing_completed_plots = False

        for timestamp, content in logs:
            if "=== 完成作业的地块 ===" in content:
                capturing_completed_plots = True
                completed_plots_info += content + "\n"
                continue

            if capturing_completed_plots:
                if any(marker in content for marker in [
                    "=== 任务完成后的仓库状态 ===",
                    "=== 任务取消统计汇总 ===",
                ]):
                    break
                else:
                    completed_plots_info += content + "\n"

        task_cancellation_summary = ""
        capturing_summary = False

        for timestamp, content in logs:
            if "=== 任务取消统计汇总 ===" in content:
                capturing_summary = True
                task_cancellation_summary += content + "\n"
                continue

            if capturing_summary:
                if any(end_marker in content for end_marker in
                       ["=== 农机决策系统运行结束 ===", "=================================================="]):
                    break
                else:
                    task_cancellation_summary += content + "\n"

        if task_cancellation_summary.strip() or completed_plots_info.strip():
            actual_extraction_time = extraction_time if extraction_time else datetime.now()

            combined_content = ""
            if completed_plots_info.strip():
                combined_content += completed_plots_info.strip() + "\n\n"
            if task_cancellation_summary.strip():
                combined_content += task_cancellation_summary.strip()

            _cached_task_cancellation_summary = {
                'session_id': session_id,
                'extraction_time': actual_extraction_time,
                'content': combined_content.strip()
            }

            return
        else:
            _cached_task_cancellation_summary = None
            print(f"未在会话 {session_id} 的日志中找到相关信息")
            return None

    except pymysql.Error as db_err:
        print(f"数据库访问错误: {db_err}")

        _cached_task_cancellation_summary = None
        return None
    except Exception as e:
        print(f"提取任务取消统计汇总信息失败: {e}")

        _cached_task_cancellation_summary = None
        return None

@tool(description="Retrieve weather warning information for the requested city and date.")
def weather_warning_tool(city: str = None, date: str = "", as_of: str = "") -> str:
    """Retrieve weather warning information for the requested city and date."""
    warning_config = get_weather_warning_config()

    if city is None:
        city = warning_config["default_city"]

    archived = archived_weather(as_of, city, "warning") if as_of else None
    if as_of and archived is None:
        return missing_weather(as_of)

    apiUrl = warning_config["api_url"]
    apiKey = warning_config["api_key"]

    requestParams = {
        'key': apiKey,
        'province_code': warning_config["province_code"],
        'city_code': warning_config["city_code"],
        'date': as_of or date or datetime.now().strftime('%Y-%m-%d'),
    }

    try:
        response = None if as_of else requests.get(apiUrl, params=requestParams, timeout=10)
        if as_of or response.status_code == 200:
            responseResult = archived if as_of else response.json()

            if responseResult['error_code'] == 0:
                warnings = responseResult.get('result', [])

                valid_warnings = [w for w in warnings if w.get('content', '').strip()]

                if not valid_warnings:
                    return f"{city} {requestParams['date']} 无气象预警信息\n天气条件良好，适宜进行农业作业"

                warning_report = f"{city} {requestParams['date']} 气象预警信息:\n\n"

                for warning in valid_warnings:
                    district = warning.get('district', '未知区域')
                    content = warning.get('content', '无详细信息')

                    warning_report += f"【{district}】\n{content}\n\n"
                    warning_report += "-" * 50 + "\n"

                return warning_report.rstrip()
            else:
                return f"天气预警API返回错误: {responseResult.get('reason', '未知错误')}"
        else:
            return f"天气预警API请求失败，状态码: {response.status_code}"

    except Exception as e:
        return f"天气预警查询异常: {str(e)}"

@tool(description="Generate field-management advice from operation type, dates, weather, and history.")
def field_management_advice_tool(operation_type: str, current_date: str = None, planting_date: str = None,
                                 weather_warning: str = "", application_history: str = "", weather_info: str = "") -> str:

    """Generate field-management advice from operation type, dates, weather, and history."""
    if operation_type != "田间管理":
        return f"此工具专用于田间管理阶段,当前作业类型为:{operation_type}"

    llm = get_llm()

    if current_date:
        current_dt = datetime.strptime(current_date, "%Y-%m-%d")
    else:
        current_dt = datetime.now()

    growth_stage_info = ""
    if planting_date and planting_date.strip():
        try:
            planting_dt = datetime.strptime(planting_date, "%Y-%m-%d")
            days_since_planting = (current_dt - planting_dt).days
            growth_stage_info = f"距离定植已过 {days_since_planting} 天"
        except:
            growth_stage_info = "无法确定生长阶段"
    else:
        growth_stage_info = "定植日期缺失，无法确定生长阶段"

    prompt = PromptTemplate.from_template(
        """
        你是一位专业的无人农场农机具操作专家和农业植保专家，请基于当前的田间管理情况、当天天气信息、气象预警信息和喷药施肥历史记录，提供无人农场农机具作业难度评估和注意事项。
        注意：喷药和施肥历史记录严格按照历史记录中的日期来计算，不能假设历史记录中的日期偏移。

        田间管理信息：
        - 当前日期: {current_date}
        - 生长阶段: {growth_stage_info}
        - 作业类型: {operation_type}
        - 当天天气信息: {weather_info}
        - 气象预警信息: {weather_warning}
        - 喷药和施肥历史记录: {application_history}

        请基于以上信息，提供以下方面的专业分析：

        ## 农机具作业难度与注意事项

        ### 1. 作业难度评估
        - 根据当前生长阶段评估田间作业的整体难度等级
        - 分析土壤条件和作物密度对农机具操作的影响
        - **综合考虑当天天气（温度、降雨、风力等）和气象预警对作业难度的影响**

        ### 2. 操作注意事项
        - 农机具操作的安全要求和技术要点
        - **基于当天天气状况和气象预警的特殊操作注意事项**
        - 设备维护和保养建议

        ### 3. 风险防控措施
        - 潜在的作业风险识别
        - **针对当天天气和预警情况的风险防控策略**

        ### 4. 农药化肥使用决策
        **基于当天天气和喷药施肥历史记录进行决策，避免短期内重复使用农药或化肥造成作物伤害：**

        决策规则：
        - **首先评估当天天气是否适宜喷药施肥作业（避免雨天、大风天进行喷洒）**
        - 分析喷药施肥历史记录，识别最近使用过的农药/化肥类型和使用日期
        - 计算距离上次使用的时间间隔
        - **安全间隔期要求：**
          * 同一种农药：至少间隔7-10天
          * 同类农药（如杀虫剂、杀菌剂）：至少间隔5-7天
          * 化肥施用（氮肥/磷肥/钾肥）：至少间隔10-14天
          * 除草剂：至少间隔14-21天
        - 如果间隔时间不足，给出明确警告并建议延后喷药或施肥
        - 如果间隔时间充足或暂无历史记录，**结合当天天气判断是否适合喷药或施肥**
        - 提供替代方案：如果某种农药使用过于频繁，建议轮换使用其他同类农药

        **请在输出中明确说明：**
        1. **当天天气是否适宜农药/化肥喷洒作业**
        2. 如果可以，推荐使用哪些农药/化肥
        3. 如果不可以，说明原因（天气原因或间隔期原因）和建议等待的时间
        4. 给出具体的安全用药用肥建议

        请确保所有建议都基于农机具操作和植保的实际经验，注重安全性、实用性和作物健康。
        """
    )

    try:
        response = llm.invoke(prompt.format(
            current_date=current_dt.strftime('%Y-%m-%d'),
            growth_stage_info=growth_stage_info,
            operation_type=operation_type,
            weather_info=weather_info if weather_info else "无当天天气信息",
            weather_warning=weather_warning if weather_warning else "无预警信息",
            application_history=application_history if application_history else "暂无喷药和施肥历史记录"
        )).content

        return f"【注意事项】\n{response}"

    except Exception as e:
        return f"生成农机具作业分析失败: {str(e)}。建议进行常规农机具检查：确保设备状态良好、操作人员熟练、注意作业安全、合理安排作业时间。同时注意避免短期内重复使用农药或化肥。"

@tool(description="Generate harvest advice from weather, warning, and crop-status evidence.")
def harvest_advice_tool(current_date: str, weather_info: str, weather_warning: str, crop_status: str) -> str:
    """Generate harvest advice from weather, warning, and crop-status evidence."""
    llm = get_llm()

    prompt = PromptTemplate.from_template(
        """
        你是一位专业的无人农场采收专家，请基于作物状态信息、天气预报和气象预警信息，提供全面的采收建议。

        采收信息：
        - 当前日期: {current_date}
        - 作物状态信息: {crop_status}
        - 未来5天天气预报: {weather_info}
        - 气象预警信息: {weather_warning}

        请基于以上信息，提供以下方面的专业分析：

        ## 采收建议分析

        ### 1. 采收难度评估
        - 根据作物状态信息和天气状况评估采收作业的整体难度等级（容易/中等/困难）
        - 分析土壤湿度、作物状态对采收作业的影响
        - **综合考虑未来天气（温度、降雨、风力等）和气象预警对采收难度的影响**

        ### 2. 最佳采收时间建议
        - **结合作物成熟度和未来5天天气预报，推荐最佳采收日期/时间段**
        - 如果有预警信息，说明需要避开的危险时段
        - 如果作物未成熟或天气不利，给出具体的等待建议和预计可采收时间
        - 考虑采收后的储存和运输条件

        ### 3. 天气风险预警
        - **分析未来天气对采收作业的潜在风险（降雨、高温、大风等）**
        - **基于气象预警信息，识别需要特别注意的天气灾害**
        - 提供应对不利天气的防控措施
        - 建议避开不适宜采收的天气窗口

        ### 4. 采收操作注意事项
        - 采收技术要点和质量控制标准
        - 农机具操作的安全要求和技术规范
        - **基于天气状况的特殊操作注意事项（如雨天、高温天的特殊处理）**
        - 采收后的处理和储存建议
        - 设备维护和保养要点

        建议原则：
        - **如果作物未成熟（成熟度等级为"未成熟"），明确建议等待，不建议采收**
        - **如果天气预报显示未来有持续降雨或恶劣天气，建议提前采收或延后采收**
        - **如果有红色或橙色气象预警，强烈建议暂停采收作业**
        - 优先保证采收质量和安全，避免因抢收造成损失

        请确保所有建议都基于农业采收的实际经验，注重时效性、安全性、实用性和农产品质量。
        """
    )

    try:
        response = llm.invoke(prompt.format(
            current_date=current_date,
            crop_status=crop_status,
            weather_info=weather_info if weather_info else "无天气预报信息",
            weather_warning=weather_warning if weather_warning else "无预警信息"
        )).content

        return response

    except Exception as e:
        return f"生成采收建议失败: {str(e)}。建议进行常规采收准备：检查作物成熟度、确保采收设备状态良好、注意天气变化、合理安排采收时间和人员。"

def get_cached_task_cancellation_summary(as_of=None):
    summary = _cached_task_cancellation_summary
    if summary and as_of and str(summary.get("extraction_time") or "unknown")[:10] > as_of:
        return None
    return summary

@tool(description="Record operation decisions, dates, and session metadata into the database.")
def data_record_tool(record_info: str, input_date: str = None, suggested_work_date: str = None, session_id: int = None,
                     field_management_start_date: str = None) -> str:

    """Record operation decisions, dates, and session metadata into the database."""
    try:
        parts = record_info.split(',')
        if len(parts) != 3:
            return "参数格式错误，应为: 'start_date,operation_type,duration_days'"

        start_date, operation_type, duration_days = parts[0].strip(), parts[1].strip(), int(parts[2].strip())

        actual_work_date = suggested_work_date if suggested_work_date else start_date

        if not actual_work_date:
            actual_work_date = input_date if input_date else datetime.now().strftime("%Y-%m-%d")

        actual_work_dt = datetime.strptime(actual_work_date, "%Y-%m-%d")

        if input_date:
            current_date = datetime.strptime(input_date, "%Y-%m-%d")
        else:
            current_date = datetime.now()

        if actual_work_dt.date() != current_date.date():
            return f"数据记录条件不满足：建议作业日期为 {actual_work_date}，当前日期为 {current_date.strftime('%Y-%m-%d')}。只有当天开始的作业才会记录数据。"

        end_date = actual_work_dt + timedelta(days=duration_days)

        stage_sequence = ["耕整播种", "田间管理", "作物采收"]

        try:
            current_index = stage_sequence.index(operation_type)
            record = f"====== 作业记录 ======\n"
            record += f"作业日期: {actual_work_date}\n"

            if operation_type == "田间管理":
                planting_date = field_management_start_date

                if not planting_date:
                    task_cancellation_summary = get_cached_task_cancellation_summary(input_date)
                    if task_cancellation_summary and task_cancellation_summary.get('content'):
                        import re
                        content = task_cancellation_summary['content']

                        planting_pattern = r'耕整播种.*?完成日期.*?(\d{4}-\d{2}-\d{2})'
                        match = re.search(planting_pattern, content)
                        if match:
                            planting_date = match.group(1)

                if planting_date:
                    try:
                        planting_dt = datetime.strptime(planting_date, "%Y-%m-%d")
                        days_since_planting = (current_date - planting_dt).days

                        if field_management_start_date and planting_date == field_management_start_date:
                            record += f"定植日期: {planting_date}\n"
                        else:
                            record += f"定植日期: {planting_date}\n"
                        record += f"定植天数: {days_since_planting}天\n"
                    except:
                        record += f"定植日期: 日期格式错误\n"
                else:
                    record += "定植日期缺失，定植天数未知\n"

            if current_date.date() < end_date.date():
                pass
            else:
                task_cancellation_info = extract_and_save_task_cancellation_summary(current_date, session_id)
                if task_cancellation_info:
                    record += f"\n{task_cancellation_info}"

        except ValueError:
            record = f"未知作业类型: {operation_type}"

        return record

    except Exception as e:
        return f"记录数据时出错: {str(e)}"

class FarmState(TypedDict):
    input: str
    output: str
    operation_type: str
    target_date: str
    input_date: str
    suggested_work_date: str
    strategy: str
    weather_warning_info: str
    weather_unavailable: bool
    weather_info: str
    harvest_advice: str
    crop_status_info: str
    needs_weather_check: bool
    needs_resource_check: bool
    needs_record: bool
    plan: list
    current_step: int
    plan_complete: bool
    execution_results: list
    field_management_start_date: str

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


def planner_node(state: FarmState) -> dict:
    llm = get_llm()

    planner_system_prompt = """你是一个农业任务规划专家。请根据用户输入制定详细的执行计划，并根据作业类型智能选择最优策略。

请分析以下内容并生成结构化的执行计划：
1. 解析作业类型 (耕整播种/田间管理/作物采收)
2. 根据作业类型智能计算作业开始日期：
   - 耕整播种：输入日期+3天（需要准备时间）
   - 田间管理：当天开始（即输入日期，及时响应作物需求）
   - 作物采收：当天开始（即输入日期，及时响应作物需求）
3. 根据作业类型制定专门的执行步骤序列，每个步骤的 description 要详尽具体，作为 executor 的任务指令

不同作业类型的执行策略：

耕整播种（strategy=farming_preparation）的步骤：
1. task_analysis: 解析并确认作业类型、输入日期、目标作业开始日期（输入日期+3天）
2. date_check: 使用 date_tool 检查当前日期与作业开始日期的关系，判断是否到达作业时间
3. weather_check: 使用 weather_forecast_tool 查询从 target_date 起的未来5天天气预报，找出适宜连续作业的天气窗口（days_continue=True）
4. weather_decision: 综合天气预报结果，判断是否存在适宜作业的天气窗口，决定是否继续执行
5. resource_query: 使用 resource_query_tool 查询耕整播种所需的详细物资和农机具需求清单
6. data_record: 使用 data_record_tool 记录本次作业数据（仅当建议作业日期与当前日期一致时记录）

田间管理（strategy=field_management）的步骤：
1. task_analysis: 解析并确认作业类型、日期（田间管理当天开始）
2. date_check: 使用 date_tool 检查当前日期，确认作业时间已到
3. weather_warning: 同时使用 weather_forecast_tool（days=1，days_continue=False）获取当天天气，以及 weather_warning_tool 获取气象预警，评估安全风险
4. planting_advice: 使用 field_management_advice_tool，结合当天天气、气象预警、喷药施肥历史，生成农机具作业难度评估和用药建议
5. data_record: 使用 data_record_tool 记录田间管理作业数据和定植日期

作物采收（strategy=harvest）的步骤：
1. task_analysis: 解析并确认作业类型、日期（采收当天开始）
2. date_check: 使用 date_tool 检查当前日期，确认采收时间已到
3. weather_warning_check: 同时使用 weather_forecast_tool（days=5）获取未来5天天气，以及 weather_warning_tool 获取气象预警
4. status_query: 使用 query_field_status_tool_enhanced 查询前一天的作物状态（叶片黄化和根部膨大程度）
5. planting_advice: 使用 harvest_advice_tool，结合天气预报、气象预警、作物状态，生成采收建议
6. data_record: 使用 data_record_tool 记录采收作业数据

示例：
- "2025年9月8日开始耕整播种作业" → input_date=2025-09-08，target_date=2025-09-11，strategy=farming_preparation
- "2025年9月8日进行田间管理作业" → input_date=2025-09-08，target_date=2025-09-08，strategy=field_management
- "2025年9月8日开始作物采收作业" → input_date=2025-09-08，target_date=2025-09-08，strategy=harvest
"""

    planner_llm = llm.with_structured_output(Plan)

    plan: Plan = planner_llm.invoke([
        SystemMessage(content=planner_system_prompt),
        HumanMessage(content=state["input"])
    ])

    print(f"=== Planner 生成计划 ===")
    print(f"作业类型: {plan.operation_type}, 策略: {plan.strategy}")
    print(f"输入日期: {plan.input_date}, 目标日期: {plan.target_date}")
    print(f"步骤数: {len(plan.steps)}")
    for i, s in enumerate(plan.steps, 1):
        print(f"  {i}. [{s.step}] {s.description}")
    import json as _json
    print(f"##AGENT_EVENT## {_json.dumps({'type':'plan','agent':'Farm Agent','steps':[{'step':s.step,'desc':s.description} for s in plan.steps]},ensure_ascii=False)}")

    steps_as_dicts = [{"step": s.step, "description": s.description} for s in plan.steps]

    return {
        "operation_type": plan.operation_type,
        "input_date": state.get("input_date") or plan.input_date,
        "target_date": plan.target_date,
        "strategy": plan.strategy,
        "remaining_steps": steps_as_dicts,
        "past_steps": [],
        "messages": [],
        "plan": steps_as_dicts,
        "current_step": 0,
        "plan_complete": False,
        "execution_results": [],
        "output": "",
        "suggested_work_date": "",
        "needs_weather_check": True,
        "needs_resource_check": True,
        "needs_record": True,
        "weather_warning_info": "",
        "weather_info": "",
        "harvest_advice": "",
        "crop_status_info": "",
        "response": "",
    }


def process_weather_result(weather_result: str) -> str:
    processed_result = []
    for line in weather_result.split('\n'):
        if " - 适宜作业" in line or " - 不适宜作业" in line:
            line = line.split(' - ')[0]
        if line.strip().startswith("建议作业"):
            continue
        processed_result.append(line)
    return '\n'.join(processed_result)

def format_crop_status_by_plot(crop_status_json: str) -> str:
    try:
        data = json.loads(crop_status_json)

        if 'error' in data:
            return f"查询失败: {data['error']}"

        if data.get('record_count', 0) == 0:
            message = data.get('message', '暂无作物状态数据')
            return f"=== 作物状态查询结果 ===\n{message}"

        plot_data = {}
        for record in data.get('records', []):
            plot_id = record.get('plot_id', 0)
            if plot_id not in plot_data:
                plot_data[plot_id] = []
            plot_data[plot_id].append(record)

        result = f"=== {data['date']} 作物状态查询结果 ===\n"
        result += f"数据来源：{data['source']}数据库\n"
        result += f"共查询到 {data['record_count']} 条记录，涉及 {len(plot_data)} 个地块\n\n"

        for plot_id in sorted(plot_data.keys()):
            records = plot_data[plot_id]
            result += f"地块 {plot_id}:\n"

            for i, record in enumerate(records, 1):
                leaf_yellowing = record['leaf_yellowing']
                root_expansion = record['root_expansion']
                timestamp = record['timestamp']

                date_only = timestamp.split()[0] if ' ' in timestamp else timestamp

                if leaf_yellowing == 0 or root_expansion == 0:
                    maturity = "未成熟"
                elif leaf_yellowing >= 2 and root_expansion >= 2:
                    maturity = "已成熟"
                else:
                    maturity = "初步成熟"

                if len(records) > 1:
                    result += f"  记录 {i} ({date_only}):\n"
                    result += f"    - 叶片黄化程度: {leaf_yellowing} 级\n"
                    result += f"    - 根部膨大程度: {root_expansion} 级\n"
                    result += f"    - 成熟度评估: {maturity}\n"
                else:
                    result += f"  检测日期: {date_only}\n"
                    result += f"  - 叶片黄化程度: {leaf_yellowing} 级\n"
                    result += f"  - 根部膨大程度: {root_expansion} 级\n"
                    result += f"  - 成熟度评估: {maturity}\n"

            result += "\n"

        return result

    except json.JSONDecodeError:
        return "数据格式错误，无法解析"
    except Exception as e:
        return f"格式化失败: {str(e)}"

def extract_pesticide_fertilizer_history(current_date: str) -> str:
    try:
        import pymysql
        import re
        from datetime import datetime, timedelta

        current_dt = datetime.strptime(current_date, "%Y-%m-%d")

        db_config = get_db_config()

        conn = pymysql.connect(**db_config)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT id, start_time, end_time, 'sessions' as source
            FROM sessions
            WHERE start_time >= %s AND COALESCE(end_time, start_time) < %s
            UNION ALL
            SELECT id, start_time, end_time, 'sessions_G' as source
            FROM sessions_G
            WHERE start_time >= %s AND COALESCE(end_time, start_time) < %s
            ORDER BY start_time DESC
        ''', (current_dt - timedelta(days=30), current_dt + timedelta(days=1)) * 2)

        sessions = cursor.fetchall()

        if not sessions:
            conn.close()
            return "暂无喷药和施肥历史记录"

        application_records = []

        for session_id, start_time, end_time, source in sessions:
            operation_date = end_time if end_time else start_time

            if source == 'sessions':
                cursor.execute('''
                    SELECT timestamp, content
                    FROM logs
                    WHERE session_id = %s AND timestamp < %s
                    ORDER BY timestamp
                ''', (session_id, current_dt + timedelta(days=1)))
            else:
                cursor.execute('''
                    SELECT timestamp, content
                    FROM logs_G
                    WHERE session_id = %s AND timestamp < %s
                    ORDER BY timestamp
                ''', (session_id, current_dt + timedelta(days=1)))

            logs = cursor.fetchall()

            capturing_completed = False
            for timestamp, content in logs:
                if "=== 完成作业的地块 ===" in content:
                    capturing_completed = True
                    continue

                if capturing_completed and ("=== " in content or "任务完成后的仓库状态" in content):
                    capturing_completed = False
                    break

                if capturing_completed and "使用物料:" in content:
                    plot_match = re.search(r'地块\s+(\d+):', content)

                    material_match = re.search(r'使用物料:\s*(.+?)(?:,\s*使用农机具|$)', content)

                    if plot_match and material_match:
                        plot_idx = plot_match.group(1)
                        materials = material_match.group(1).strip()

                        if '农药' in materials and materials != '无':
                            pesticide_info_match = re.search(r'农药\(([^)]+)\)', materials)
                            if pesticide_info_match:
                                pesticide_details = pesticide_info_match.group(1)

                                days_ago = (current_dt - operation_date).days

                                application_records.append({
                                    'date': operation_date.strftime('%Y-%m-%d'),
                                    'plot_idx': plot_idx,
                                    'material': pesticide_details,
                                    'type': 'pesticide',
                                    'days_ago': days_ago
                                })

                        if '肥料' in materials and materials != '无':
                            fertilizer_content_match = re.search(r'肥料\(([^)]+)\)', materials)
                            if fertilizer_content_match:
                                fertilizer_content = fertilizer_content_match.group(1)

                                for fert_type in ['氮肥', '磷肥', '钾肥']:
                                    fert_match = re.search(rf'{fert_type}:\s*([0-9.]+)\s*公斤', fertilizer_content)
                                    if fert_match:
                                        amount = fert_match.group(1)

                                        days_ago = (current_dt - operation_date).days

                                        application_records.append({
                                            'date': operation_date.strftime('%Y-%m-%d'),
                                            'plot_idx': plot_idx,
                                            'material': f'{fert_type}({amount}公斤)',
                                            'type': 'fertilizer',
                                            'days_ago': days_ago
                                        })

        conn.close()

        if not application_records:
            return "暂无喷药和施肥历史记录"

        seen_records = {}

        for record in application_records:
            material = record['material']

            if record['type'] == 'fertilizer':
                material_key_match = re.match(r'(\S+?)\(', material)
                material_key = material_key_match.group(1) if material_key_match else material
            else:
                material_key = material.split(':')[0].strip() if ':' in material else material

            unique_key = (record['date'], record['plot_idx'], record['type'], material_key)

            if unique_key in seen_records:
                if record['days_ago'] < seen_records[unique_key]['days_ago']:
                    seen_records[unique_key] = record
            else:
                seen_records[unique_key] = record

        application_records = list(seen_records.values())

        application_records.sort(key=lambda x: x['days_ago'])

        history_str = "最近30天喷药和施肥历史记录（按日期从近到远）:\n"
        for record in application_records[:15]:
            days_ago = record['days_ago']
            time_desc = "今天" if days_ago == 0 else f"{days_ago}天前"
            record_type = "农药" if record['type'] == 'pesticide' else "肥料"
            history_str += f"- {record['date']} ({time_desc}) 地块{record['plot_idx']}: {record['material']}\n"

        return history_str

    except Exception as e:
        print(f"提取喷药和施肥历史失败: {e}")
        return "喷药和施肥历史提取失败，将不考虑历史施用记录"


FARM_TOOLS = [
    date_tool,
    weather_forecast_tool,
    weather_warning_tool,
    resource_query_tool,
    query_field_status_tool,
    query_field_status_tool_enhanced,
    field_management_advice_tool,
    harvest_advice_tool,
    data_record_tool,
]


def executor_node(state: FarmState) -> dict:
    remaining = state.get("remaining_steps", [])
    if not remaining:
        return {"plan_complete": True}

    current_step = remaining[0]
    step_name = current_step.get("step", "")
    step_description = current_step.get("description", "")

    total_steps = len(state.get("plan", []))
    completed_steps = len(state.get("past_steps", []))
    step_index = completed_steps + 1

    print(f"\n=== Farm Agent Executor: [{step_name}] {step_description} ===")
    import json as _json
    print(f"##AGENT_EVENT## {_json.dumps({'type':'step_start','agent':'Farm Agent','step_name':step_name,'step_index':step_index,'total':total_steps,'desc':step_description},ensure_ascii=False)}")

    context_parts = [
        f"作业类型: {state.get('operation_type', '')}",
        f"策略: {state.get('strategy', '')}",
        f"输入日期(current_date): {state.get('input_date', '')}",
        f"目标作业日期(target_date): {state.get('target_date', '')}",
        f"田间管理定植日期: {state.get('field_management_start_date', '未指定')}",
    ]

    past_steps = state.get("past_steps", [])
    if past_steps:
        context_parts.append("\n已完成的步骤摘要:")
        for ps in past_steps[-3:]:
            result_preview = str(ps.get("result", ""))
            context_parts.append(f"  [{ps['step']}]: {result_preview}")

    if state.get("weather_info"):
        context_parts.append(f"\n当天天气信息(已查询):\n{state['weather_info']}")
    if state.get("weather_warning_info"):
        context_parts.append(f"\n气象预警信息(已查询):\n{state['weather_warning_info']}")
    if state.get("crop_status_info"):
        context_parts.append(f"\n作物状态信息(已查询):\n{state['crop_status_info']}")
    if state.get("suggested_work_date"):
        context_parts.append(f"\n天气预报建议作业日期: {state['suggested_work_date']}")

    _ss_read_ctx = _format_shared_state_read(state.get("shared_state_read"))
    if _ss_read_ctx:
        context_parts.append(_ss_read_ctx)

    context = "\n".join(context_parts)

    tool_hints = ""
    strategy = state.get("strategy", "")
    if step_name in ("planting_advice",) and strategy == "field_management":
        input_date = state.get("input_date", datetime.now().strftime('%Y-%m-%d'))
        application_history = extract_pesticide_fertilizer_history(input_date)

        planting_date = state.get("field_management_start_date", "")
        if not planting_date:
            task_cancellation_summary = get_cached_task_cancellation_summary(input_date)
            if task_cancellation_summary and task_cancellation_summary.get('content'):
                dates_found = re.findall(r'(\d{4}-\d{2}-\d{2})', task_cancellation_summary['content'])
                if dates_found:
                    planting_date = dates_found[0]
        tool_hints = (
            f"\n调用 field_management_advice_tool 时请使用以下参数:\n"
            f"  - operation_type: {state.get('operation_type', '田间管理')}\n"
            f"  - current_date: {input_date}\n"
            f"  - planting_date: {planting_date}\n"
            f"  - weather_warning: (使用已查询的气象预警信息)\n"
            f"  - weather_info: (使用已查询的天气信息)\n"
            f"  - application_history: 以下是喷药施肥历史:\n{application_history}"
        )
    elif step_name in ("data_record",):
        suggested = state.get("suggested_work_date", "")
        tool_hints = (
            f"\n调用 data_record_tool 时请使用以下参数:\n"
            f"  - record_info: '{state.get('target_date', '')},{state.get('operation_type', '')},10'\n"
            f"  - input_date: '{state.get('input_date', '')}'\n"
            f"  - suggested_work_date: '{suggested}'\n"
            f"  - field_management_start_date: '{state.get('field_management_start_date', '')}'"
        )

    executor_system_prompt = f"""你是一个无人农场管理 Agent，正在执行农业作业规划任务。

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
5. 对于 weather_forecast_tool 的 start_date 参数，使用 target_date（即 {state.get('target_date', '')}）
6. 对于天气预警查询，date 参数使用 input_date（即 {state.get('input_date', '')}）
7. 对于 query_field_status_tool_enhanced，查询前一天的日期：{
    (datetime.strptime(state['input_date'], '%Y-%m-%d') - timedelta(days=1)).strftime('%Y-%m-%d')
    if state.get('input_date') else '请根据input_date计算前一天'
}
8. 调用 weather_forecast_tool 时，不要传入 city 参数，让工具自动使用配置中的默认城市
9. 调用 weather_forecast_tool 时，days_continue 参数必须严格按以下规则传入：
   - 耕整播种阶段（strategy=farming_preparation）：days_continue=True
   - 田间管理阶段（strategy=field_management）：days_continue=False
   - 作物采收阶段（strategy=harvest）：days_continue=False
   当前策略为：{state.get('strategy', '')}，因此 days_continue={state.get('strategy', '') == 'farming_preparation'}
"""

    llm = get_llm()
    llm_with_tools = llm.bind_tools(FARM_TOOLS)

    messages = [
        SystemMessage(content=executor_system_prompt),
        HumanMessage(content=f"请执行步骤 [{step_name}]: {step_description}")
    ]

    tool_node = ToolNode(FARM_TOOLS)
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

        bind_tool_dates(model_reply.tool_calls, state.get("input_date"))
        tool_results = tool_node.invoke({"messages": messages})
        tool_messages = tool_results["messages"]

        for tm in tool_messages:
            messages.append(tm)
            if hasattr(tm, 'content'):
                print(f"  [工具结果] {str(tm.content)}...")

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

    step_header = f"=== Farm Agent 执行计划: {step_description} ===\n"
    new_output = state.get("output", "") + step_header + step_result + "\n\n"

    new_execution_results = state.get("execution_results", []) + [completed_step_record]

    return {
        "past_steps": [completed_step_record],
        "remaining_steps": remaining[1:],
        "messages": messages,
        "output": new_output,
        "execution_results": new_execution_results,
        "current_step": step_index,

        "weather_info": state.get("weather_info", ""),
        "weather_warning_info": state.get("weather_warning_info", ""),
        "weather_unavailable": state.get("weather_unavailable", False),
        "crop_status_info": state.get("crop_status_info", ""),
        "suggested_work_date": state.get("suggested_work_date", ""),
        "harvest_advice": state.get("harvest_advice", ""),
    }

def _extract_and_update_state_from_tool_results(state: dict, tool_calls: list, tool_messages: list):
    for i, tc in enumerate(tool_calls):
        tool_name = tc.get("name", "")
        if i >= len(tool_messages):
            break
        tool_content = str(tool_messages[i].content) if hasattr(tool_messages[i], 'content') else ""

        if tool_name == "weather_forecast_tool":
            state["weather_unavailable"] = ("no_dated_evidence" in tool_content or
                                              tool_content.startswith(("天气API", "天气查询", "天气预报查询")))
            if state["weather_unavailable"]:
                state["weather_info"] = ""
                state["suggested_work_date"] = ""
                continue
            processed = process_weather_result(tool_content)
            state["weather_info"] = processed

            match = re.search(r'建议作业日期:\s*第(\d+)天\((\d{4}-\d{2}-\d{2})\)', tool_content)
            if match:
                state["suggested_work_date"] = match.group(2)
            else:
                match2 = re.search(r'建议作业日期:\s*第(\d+)天', tool_content)
                if match2 and state.get("target_date"):
                    day_num = int(match2.group(1))
                    try:
                        base_dt = datetime.strptime(state["target_date"], "%Y-%m-%d")
                        state["suggested_work_date"] = (base_dt + timedelta(days=day_num - 1)).strftime("%Y-%m-%d")
                    except Exception:
                        pass

        elif tool_name == "weather_warning_tool":
            state["weather_warning_info"] = "" if "no_dated_evidence" in tool_content else tool_content

        elif tool_name in ("query_field_status_tool", "query_field_status_tool_enhanced"):
            try:
                formatted = format_crop_status_by_plot(tool_content)
                state["crop_status_info"] = formatted
            except Exception:
                state["crop_status_info"] = tool_content

        elif tool_name == "harvest_advice_tool":
            state["harvest_advice"] = tool_content


def replanner_node(state: FarmState) -> dict:
    remaining = state.get("remaining_steps", [])

    if not remaining:
        past_steps = state.get("past_steps", [])
        summary_parts = [f"=== 农业作业规划完成 ===",
                         f"作业类型: {state.get('operation_type', '')}",
                         f"作业日期: {state.get('target_date', '')}",
                         f"共完成 {len(past_steps)} 个步骤\n"]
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
        f"[{ps['step']}] {ps['description']}: {str(ps.get('result', ''))}"
        for ps in past_steps
    ])

    remaining_summary = "\n".join([
        f"[{rs['step']}] {rs['description']}"
        for rs in remaining
    ])

    replanner_system_prompt = """你是农业作业规划的复核专家。请评估已完成的步骤结果，决定是继续执行剩余步骤还是提前结束任务。

判断规则：
1. 如果天气检查结果显示"未来几天均不适宜作业"且无建议作业日期，可以跳过资源查询步骤，但仍需执行数据记录
2. 如果遇到红色/橙色气象预警，可以跳过作业相关步骤
3. 如果某关键步骤失败（工具调用错误），继续执行剩余步骤，但在结果中注明
4. 一般情况下，应继续执行所有剩余步骤，只在明确不适合作业时才跳过

请根据已完成步骤的结果，输出决策：
- 若还有剩余步骤需执行：action='continue'，remaining_steps 填入剩余步骤列表（可删减不需要的步骤），response 留空
- 若任务全部完成：action='finish'，response 填入最终汇总报告，remaining_steps 留空"""

    replanner_llm = llm.with_structured_output(ReplannerDecision)

    result: ReplannerDecision = replanner_llm.invoke([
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
        print(f"=== Farm Agent Replanner 决定结束 ===")
        return {
            "response": result.response,
            "plan_complete": True,
            "output": state.get("output", "") + "\n" + result.response
        }
    else:
        new_remaining = [{"step": s.step, "description": s.description} for s in result.remaining_steps]

        if not new_remaining:
            new_remaining = remaining
        print(f"=== Farm Agent Replanner 决定继续，剩余 {len(new_remaining)} 步 ===")
        return {
            "remaining_steps": new_remaining,
        }

def should_end(state: FarmState) -> str:
    if state.get("plan_complete") or not state.get("remaining_steps"):
        return END
    return "executor"


def create_farm_agent():
    workflow = StateGraph(FarmState)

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
