from Agents.replay import archived_weather, bind_tool_dates, missing_weather
from langchain_core.tools import tool
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import START, END
from langgraph.prebuilt import ToolNode
from typing_extensions import TypedDict
from typing import List, Annotated
from langgraph.graph import StateGraph
from pydantic import BaseModel, Field
from datetime import datetime
import operator
import json
import re
import os
import math
from farm_inputs.farm_resources_config import ZD_OPERATION_CONFIG, get_plot_count
from farm_inputs.llm_config import get_llm, get_db_config, get_weather_forecast_config


def get_realtime_weather(city=None):
    import requests
    config = get_weather_forecast_config()
    api_url = config['api_url']
    api_key = config['api_key']
    if city is None:
        city = config['default_city']
    try:
        response = requests.get(api_url, params={'key': api_key, 'city': city})
        if response.status_code == 200:
            result = response.json()
            if result and 'result' in result and result['result']:
                return result
        return None
    except Exception as e:
        print(f"天气API请求失败: {e}")
        return None

def Tsoil(Tair, alpha, z):
    return Tair * math.exp(-alpha * z)

def Msoil(Mair, alpha, z):
    return Mair * math.exp(-alpha * z)

def Hsoil(Hx, gamma, msoil):
    return Hx * (1 - gamma * msoil)


class EnvPlanStep(BaseModel):
    step: str = Field(description="Step name as an English identifier")
    description: str = Field(description="Detailed step description used as the executor task instruction")

class EnvPlan(BaseModel):
    operation_stage: str = Field(description="Operation stage: tillage/seeding, field management, or harvest")
    current_date: str = Field(description="Current date in YYYY-MM-DD format; leave empty if unavailable")
    steps: List[EnvPlanStep] = Field(description="Ordered list of execution steps")

class EnvReplannerDecision(BaseModel):
    action: str = Field(
        description="Decision type: 'continue' keeps executing remaining steps; 'finish' marks the task complete"
    )
    remaining_steps: List[EnvPlanStep] = Field(
        default_factory=list,
        description="Remaining steps when action='continue'; may match the original list or omit unnecessary steps"
    )
    response: str = Field(
        default="",
        description="Final user-facing summary report when action='finish'"
    )

class FarmingFeasibilityDecision(BaseModel):
    feasible: bool = Field(
        description="True if the farming_decision conclusion states machinery operation can proceed; False if it states operation should be paused/held or requires manual handling"
    )
    note: str = Field(
        default="",
        description="Short explanation faithfully reflecting the conclusion text"
    )

PARAM_NAME_MAPPING = {
    'soil_ph': '土壤PH值',
    'soil_temp': '土壤温度',
    'soil_moisture': '土壤湿度',
    'soil_hardness': '土壤硬度',
    'nitrogen_content': '氮含量',
    'phosphorus_content': '磷含量',
    'potassium_content': '钾含量',
    'rainfall': '降水量',
    'temperature': '环境温度',
    'humidity': '环境湿度',
    'wind_speed': '风速',
    'light_intensity': '光照强度',
    'leaf_yellowing_levels': '叶片黄化程度',
    'root_expansion_levels': '根部膨大程度',
    'has_disease': '存在病虫害',
    'disease_type': '病虫害类型',
}


PARAM_NAME_REVERSE_MAPPING = {v: k for k, v in PARAM_NAME_MAPPING.items()}


CONFIG_KEY_MAPPING = {
    'soil_ph': 'soil_ph',
    'soil_temp': 'soil_temp',
    'soil_moisture': 'soil_moisture',
    'soil_hardness': 'soil_hardness',
    'nitrogen_content': 'nitrogen_content',
    'phosphorus_content': 'phosphorus_content',
    'potassium_content': 'potassium_content',
    'rainfall': 'rainfall',
    'temperature': 'temperature',
    'humidity': 'humidity',
    'wind_speed': 'wind_speed',
    'light_intensity': 'light_intensity',
    'leaf_yellowing_levels': 'leaf_yellowing_levels',
    'root_expansion_levels': 'root_expansion_levels',
    'has_disease': 'has_disease',
    'disease_type': 'disease_type'
}

def get_chinese_param_name(english_name):
    return PARAM_NAME_MAPPING.get(english_name, english_name)

def get_english_param_name(chinese_name):
    return PARAM_NAME_REVERSE_MAPPING.get(chinese_name, chinese_name)

def get_config_key_name(param_name):
    if param_name in CONFIG_KEY_MAPPING:
        return CONFIG_KEY_MAPPING[param_name]

    english_name = get_english_param_name(param_name)
    return CONFIG_KEY_MAPPING.get(english_name, param_name)

def find_plot_range_with_stack(content, env_options_start, plot_id):
    import re

    env_options_content = content[env_options_start:]
    plot_start_pattern = rf"\n(\s*)(?<!\d){plot_id}(?!\d):\s*\{{"
    plot_match = re.search(plot_start_pattern, env_options_content)

    if not plot_match:
        return -1, -1

    plot_start = env_options_start + plot_match.start()

    brace_start = env_options_start + plot_match.end() - 1

    stack = []
    i = brace_start

    while i < len(content):
        char = content[i]

        if char == '"' or char == "'":
            quote = char
            i += 1
            while i < len(content) and content[i] != quote:
                if content[i] == '\\':
                    i += 2
                else:
                    i += 1
            i += 1
            continue

        if char == '{':
            stack.append('{')
        elif char == '}':
            if not stack:
                return -1, -1
            stack.pop()

            if not stack:
                plot_end = i + 1

                j = i + 1
                while j < len(content) and content[j] in ' \t':
                    j += 1
                if j < len(content) and content[j] == ',':
                    plot_end = j + 1

                return plot_start, plot_end

        i += 1

    return -1, -1

def save_seeding_status_to_file(plot_id, status):
    try:
        from farm_inputs.farm_resources_config import set_seeding_status
        success = set_seeding_status(plot_id, status)
        if success:
            return True, f"成功更新地块{plot_id}的播种状态为{status} ({'已播种' if status == 1 else '未播种'})"
        else:
            return False, f"更新地块{plot_id}播种状态失败（地块不存在或状态值无效）"
    except Exception as e:
        return False, f"播种状态更新失败: {str(e)}"

def save_all_seeding_status_to_file(status_dict):
    try:
        from farm_inputs.farm_resources_config import update_plot_seeding_status
        updated, failed = update_plot_seeding_status(status_dict)
        if failed:
            return False, f"部分地块更新失败: {failed}", [(int(p.split(':')[0].replace('地块','').strip()), status_dict.get(int(p.split(':')[0].replace('地块','').strip()), 0)) for p in updated]
        return True, f"成功批量更新 {len(updated)} 个地块的播种状态", [(int(p.split(':')[0].replace('地块','').strip()), 0) for p in updated]
    except Exception as e:
        return False, f"批量播种状态更新失败: {str(e)}", []

def save_bedding_status_to_file(plot_id, status):
    try:
        from farm_inputs.farm_resources_config import set_bedding_status
        success = set_bedding_status(plot_id, status)
        if success:
            return True, f"成功更新地块{plot_id}的旋耕起垄状态为{status} ({'已完成' if status == 1 else '未完成'})"
        else:
            return False, f"更新地块{plot_id}旋耕起垄状态失败（地块不存在或状态值无效）"
    except Exception as e:
        return False, f"旋耕起垄状态更新失败: {str(e)}"

def save_all_bedding_status_to_file(status_dict):
    try:
        from farm_inputs.farm_resources_config import update_plot_bedding_status
        updated, failed = update_plot_bedding_status(status_dict)
        if failed:
            return False, f"部分地块更新失败: {failed}", []
        return True, f"成功批量更新 {len(updated)} 个地块的旋耕起垄状态", list(status_dict.items())
    except Exception as e:
        return False, f"批量旋耕起垄状态更新失败: {str(e)}", []

def save_harvest_status_to_file(plot_id, status):
    try:
        from farm_inputs.farm_resources_config import set_harvest_status
        success = set_harvest_status(plot_id, status)
        if success:
            return True, f"成功更新地块{plot_id}的采收状态为{status} ({'已采收' if status == 1 else '需要采收'})"
        else:
            return False, f"更新地块{plot_id}采收状态失败（地块不存在或状态值无效）"
    except Exception as e:
        return False, f"采收状态更新失败: {str(e)}"

def save_all_harvest_status_to_file(status_dict):
    try:
        from farm_inputs.farm_resources_config import update_plot_harvest_status
        updated, failed = update_plot_harvest_status(status_dict)
        if failed:
            return False, f"部分地块更新失败: {failed}", []
        return True, f"成功批量更新 {len(updated)} 个地块的采收状态", list(status_dict.items())
    except Exception as e:
        return False, f"批量采收状态更新失败: {str(e)}", []

@tool(description="Write corrected environmental values or operation status updates to the shared configuration.")
def auto_config_update_tool(plot_id: int, corrections_dict: dict, source: str = "environment_agent") -> str:
    """Write corrected environmental values or operation status updates to the shared configuration."""
    try:
        import importlib
        from farm_inputs.farm_resources_config import set_environment_options, get_environment_options

        update_results = []
        applied_values = {}
        error_results = []
        file_update_results = []
        verification_results = []

        for param_name, corrected_value in corrections_dict.items():
            config_key = get_config_key_name(param_name)

            if corrected_value is None or str(corrected_value).lower() == 'none':
                processed_value = 'none'
            else:
                if config_key in ['leaf_yellowing_levels', 'root_expansion_levels']:
                    try:
                        float_value = float(corrected_value)

                        if float_value.is_integer():
                            processed_value = int(float_value)
                        else:
                            processed_value = round(float_value, 2)
                    except (ValueError, TypeError):
                        processed_value = corrected_value
                else:
                    try:
                        processed_value = round(float(corrected_value), 2)
                    except (ValueError, TypeError):
                        processed_value = corrected_value

            memory_success = set_environment_options(plot_id, config_key, [processed_value])

            if memory_success:
                applied_values[param_name] = processed_value
                param_display = get_chinese_param_name(param_name) if param_name in PARAM_NAME_MAPPING else param_name
                update_results.append(f"{param_display}: {processed_value}")
            else:
                error_results.append(f"{param_name}: 更新失败")

        try:
            import farm_inputs.farm_resources_config as farm_resources_config
            importlib.reload(farm_resources_config)

            _reloaded = farm_resources_config
            if _reloaded is not None:
                import Agents.environment_agent as _self_mod
                _self_mod.ZD_OPERATION_CONFIG = _reloaded.ZD_OPERATION_CONFIG
                _self_mod.thresholds_config = _reloaded.ZD_OPERATION_CONFIG.get('thresholds', {})
            file_update_results.append("配置模块已重新加载")
        except Exception as reload_error:
            file_update_results.append(f"配置模块重载失败: {str(reload_error)}")

        report = f"地块{plot_id}:\n"

        if update_results:
            report += f"成功更新 {len(update_results)} 个参数:\n"
            for result in update_results:
                report += f"  {result}\n\n"

        if error_results:
            report += f"\n更新失败 {len(error_results)} 个参数:\n"
            for error in error_results:
                report += f"  {error}\n"

        if not update_results and not error_results:
            report += "没有需要更新的参数\n"

        result_data = {
            'plot_id': plot_id,
            'updated_count': len(update_results),
            'error_count': len(error_results),
            'updated_params': update_results,
            'applied_values': applied_values,
            'error_params': error_results,
            'file_update_results': file_update_results,
            'verification_results': verification_results,
            'source': source,
            'report': report
        }

        return json.dumps(result_data, ensure_ascii=False, indent=2)

    except Exception as e:
        error_msg = f"配置文件更新过程中出现错误: {str(e)}"
        return json.dumps({
            'plot_id': plot_id,
            'success': False,
            'error': error_msg,
            'source': source,
            'report': f"=== 地块{plot_id}配置文件自动更新失败 ===\n{error_msg}\n"
        }, ensure_ascii=False, indent=2)

def estimate_rainfall_from_weather(weather_info: str) -> float:
    if not weather_info or not isinstance(weather_info, str):
        return 0.0

    weather_info = weather_info.lower().strip()

    weather_patterns = {
        '小雨': (0.1, 9.9),
        '中雨': (10.0, 24.9),
        '大雨': (25.0, 49.9),
        '暴雨': (50.0, 99.9),
    }

    for weather_type, (min_val, max_val) in weather_patterns.items():
        if weather_type in weather_info:
            return round((min_val + max_val) / 2, 1)

    if '雨' in weather_info and '无雨' not in weather_info and '少雨' not in weather_info:
        return 5.0

    return 0.0

NORMAL_RANGES = {
    'temperature': (-50, 60),
    'humidity': (0, 100),
    'soil_ph': (3, 11),
    'soil_temp': (-20, 50),
    'soil_moisture': (0, 100),
    'soil_hardness': (0, 200),
    'wind_speed': (0, 50),
    'rainfall': (0, 500),
    'nitrogen': (0, 1),
    'phosphorus': (0, 1),
    'potassium': (0, 1),
    'light_intensity': (0, 10),
    'leaf_yellowing_levels': (1, 5),
    'root_expansion_levels': (1, 5),
}


@tool(description="Detect abnormal, missing, or inconsistent environmental and operation-state data.")
def anomaly_detection_tool(data: str, operation_stage: str = "耕整播种", current_date: str = None) -> str:
    """Detect abnormal, missing, or inconsistent environmental and operation-state data."""
    import importlib
    import farm_inputs.farm_resources_config as farm_resources_config
    importlib.reload(farm_resources_config)

    try:
        if isinstance(data, str):
            try:
                data_dict = json.loads(data)
            except:
                data_dict = {}
                for line in data.split('\n'):
                    if ':' in line:
                        key, value = line.split(':', 1)
                        key = key.strip()
                        value = value.strip()
                        try:
                            data_dict[key] = float(value) if value.lower() != 'none' else None
                        except:
                            data_dict[key] = None if value.lower() in ['none', 'null', ''] else value
        else:
            data_dict = data

        if any(str(k).isdigit() for k in data_dict.keys()) and not ('plot_id' in data_dict and len([k for k in data_dict.keys() if str(k).isdigit()]) == 0):
            return detect_plot_based_data(data_dict, operation_stage, current_date)

    except Exception as e:
        return f"异常检测过程中出现错误: {str(e)}"

def detect_plot_based_data(data_dict, operation_stage: str = "耕整播种", current_date: str = None):
    import importlib
    import farm_inputs.farm_resources_config as farm_resources_config
    importlib.reload(farm_resources_config)
    from farm_inputs.farm_resources_config import ZD_OPERATION_CONFIG

    all_results = []
    total_anomalies = 0
    total_missing = 0

    pesticide_fertilizer_safety = None
    seeding_status_safety = None

    if current_date:
        try:
            history_data = extract_pesticide_fertilizer_history_from_stage(current_date, operation_stage)

            pesticide_fertilizer_safety = check_pesticide_fertilizer_safety(history_data, current_date)

        except Exception as e:
            print(f"用药用肥检测失败: {e}")
            import traceback
            traceback.print_exc()

            pesticide_fertilizer_safety = {"need_adjustment": False, "message": f"检测失败: {str(e)}"}

    try:
        seeding_status_safety = check_seeding_status_safety(operation_stage, current_date)
    except Exception as e:
        print(f"播种状态检测失败: {e}")

    bedding_status_safety = None
    try:
        bedding_status_safety = check_rotary_tillage_bedding_status_safety(operation_stage, current_date)
    except Exception as e:
        print(f"旋耕起垄状态检测失败: {e}")

    try:
        harvest_status_safety = check_harvest_status_safety(operation_stage, current_date)
    except Exception as e:
        print(f"采收状态检测失败: {e}")

    for plot_key, plot_data in data_dict.items():
        if isinstance(plot_data, dict):
            plot_id = plot_key if isinstance(plot_key, int) else plot_data.get('plot_id', plot_key)

            anomalies = []
            missing_values = []
            processing_missing_values = []
            normal_values = {}
            adjusted_anomalies = {}

            for param, value in plot_data.items():
                if param == 'plot_id':
                    continue

                if value is None or value == '' or str(value).lower() in ['none', 'null', 'nan']:
                    missing_values.append(param)
                    processing_missing_values.append(param)
                elif param in NORMAL_RANGES:
                    try:
                        numeric_value = float(value)
                        min_val, max_val = NORMAL_RANGES[param]
                        if numeric_value < min_val or numeric_value > max_val:
                            anomalies.append({
                                'parameter': param,
                                'value': numeric_value,
                                'normal_range': f"{min_val}-{max_val}",
                                'reason': "超出正常范围"
                            })

                            processing_missing_values.append(param)
                            adjusted_anomalies[param] = numeric_value
                        else:
                            normal_values[param] = numeric_value
                    except ValueError:
                        anomalies.append({
                            'parameter': param,
                            'value': value,
                            'normal_range': str(NORMAL_RANGES[param]),
                            'reason': "非数值类型"
                        })

                        processing_missing_values.append(param)
                        adjusted_anomalies[param] = value
                else:
                    normal_values[param] = value

            total_anomalies += len(anomalies)
            total_missing += len(missing_values)

            plot_result = {
                'plot_id': plot_id,
                'has_anomalies': len(anomalies) > 0,
                'has_missing': len(processing_missing_values) > 0,
                'anomalies': anomalies,
                'missing_values': processing_missing_values,
                'display_missing_values': missing_values,
                'normal_values': normal_values,
                'adjusted_anomalies': adjusted_anomalies,
                'pesticide_fertilizer_check': None
            }

            if pesticide_fertilizer_safety and pesticide_fertilizer_safety.get('need_adjustment'):
                adjustments = pesticide_fertilizer_safety.get('adjustments', {})
                if plot_id in adjustments:
                    plot_result['pesticide_fertilizer_check'] = adjustments[plot_id]

            if seeding_status_safety and seeding_status_safety.get('need_adjustment'):
                adjustments = seeding_status_safety.get('adjustments', {})
                if plot_id in adjustments:
                    plot_result['seeding_status_check'] = adjustments[plot_id]

            if bedding_status_safety and bedding_status_safety.get('need_adjustment'):
                adjustments = bedding_status_safety.get('adjustments', {})
                if plot_id in adjustments:
                    plot_result['bedding_status_check'] = adjustments[plot_id]

            if harvest_status_safety and harvest_status_safety.get('need_adjustment'):
                adjustments = harvest_status_safety.get('adjustments', {})
                if plot_id in adjustments:
                    plot_result['harvest_status_check'] = adjustments[plot_id]

            all_results.append(plot_result)

    report = f"=== 多地块环境数据异常检测报告 ===\n"
    report += f"检测地块数: {len(all_results)}\n"
    report += f"总异常值: {total_anomalies}\n"
    report += f"总缺失值: {total_missing}\n"

    if pesticide_fertilizer_safety and pesticide_fertilizer_safety.get('need_adjustment'):
        report += f"\n=== 用药用肥安全检测 ===\n"
        warnings = pesticide_fertilizer_safety.get('warnings', [])
        report += f"检测到 {len(warnings)} 个用药用肥安全间隔期警告:\n"
        for warning in warnings[:5]:
            report += f"  - {warning}\n"
        if len(warnings) > 5:
            report += f"  ... (还有 {len(warnings) - 5} 条警告)\n"

    if seeding_status_safety and seeding_status_safety.get('need_adjustment'):
        report += f"\n=== 播种状态检测 ===\n"
        warnings = seeding_status_safety.get('warnings', [])
        report += f"检测到 {len(warnings)} 个播种状态警告:\n"
        for warning in warnings[:5]:
            report += f"  - {warning}\n"
        if len(warnings) > 5:
            report += f"  ... (还有 {len(warnings) - 5} 条警告)\n"

    if bedding_status_safety and bedding_status_safety.get('need_adjustment'):
        report += f"\n=== 起垄状态检测 ===\n"
        warnings = bedding_status_safety.get('warnings', [])
        report += f"检测到 {len(warnings)} 个起垄状态警告:\n"
        for warning in warnings[:5]:
            report += f"  - {warning}\n"
        if len(warnings) > 5:
            report += f"  ... (还有 {len(warnings) - 5} 条警告)\n"

    if harvest_status_safety and harvest_status_safety.get('need_adjustment'):
        report += f"\n=== 采收状态检测 ===\n"
        warnings = harvest_status_safety.get('warnings', [])
        report += f"检测到 {len(warnings)} 个采收状态警告:\n"
        for warning in warnings[:5]:
            report += f"  - {warning}\n"
        if len(warnings) > 5:
            report += f"  ... (还有 {len(warnings) - 5} 条警告)\n"


    report += f"\n=== 多地块详细检测报告 ===\n"

    for plot_result in all_results:
        report += f"地块 {plot_result['plot_id']}:\n"
        if plot_result['anomalies']:
            report += f"  异常值: {len(plot_result['anomalies'])}个\n"
            for anomaly in plot_result['anomalies']:
                param_display = get_chinese_param_name(anomaly['parameter']) if anomaly['parameter'] in PARAM_NAME_MAPPING else anomaly['parameter']
                report += f"    - {param_display}: {anomaly['value']} ({anomaly['reason']})\n"
        if plot_result['display_missing_values']:
            report += f"  缺失值: {len(plot_result['display_missing_values'])}个\n"
            for param in plot_result['display_missing_values']:
                param_display = get_chinese_param_name(param) if param in PARAM_NAME_MAPPING else param
                report += f"    - {param_display}: 数据缺失\n"

        if plot_result.get('pesticide_fertilizer_check'):
            report += f"  用药用肥警告:\n"
            check_result = plot_result['pesticide_fertilizer_check']
            if check_result.get('pesticide_warning'):
                report += f"    - 农药使用间隔不足,建议延后喷药\n"
            if check_result.get('fertilizer_warning'):
                report += f"    - 施肥间隔不足，推迟施肥\n"

        if plot_result.get('seeding_status_check'):
            report += f"  播种状态警告:\n"
            check_result = plot_result['seeding_status_check']
            if check_result.get('seeding_warning'):
                report += f"    - 地块已播种,建议跳过播种作业避免重复播种\n"

        if plot_result.get('bedding_status_check'):
            report += f"  起垄状态警告:\n"
            check_result = plot_result['bedding_status_check']
            if check_result.get('bedding_warning'):
                report += f"    - 地块已完成旋耕起垄,建议跳过旋耕起垄作业避免重复作业\n"

        if plot_result.get('harvest_status_check'):
            report += f"  采收状态警告:\n"
            check_result = plot_result['harvest_status_check']
            if check_result.get('harvest_warning'):
                report += f"    - 地块已采收,建议跳过采收作业避免重复采收\n"

        if not plot_result['anomalies'] and not plot_result['display_missing_values'] and not plot_result.get('pesticide_fertilizer_check') and not plot_result.get('seeding_status_check') and not plot_result.get('bedding_status_check') and not plot_result.get('harvest_status_check'):
            report += f"  状态: 数据正常\n"
        report += "\n"

    result = {
        'has_anomalies': total_anomalies > 0,
        'has_missing': total_missing > 0,
        'plot_results': all_results,
        'total_anomalies': total_anomalies,
        'total_missing': total_missing,
        'pesticide_fertilizer_safety': pesticide_fertilizer_safety,
        'seeding_status_safety': seeding_status_safety,
        'bedding_status_safety': bedding_status_safety,
        'harvest_status_safety': harvest_status_safety,
        'report': report
    }

    return json.dumps(result, ensure_ascii=False, indent=2)

@tool(description="Retrieve weather forecast data for environmental consistency checks.")
def weather_forecast_tool(city: str = None, as_of: str = "") -> str:
    """Retrieve weather forecast data for environmental consistency checks."""
    weather_config = get_weather_forecast_config()

    if city is None:
        city = weather_config["default_city"]

    try:
        weather_data = archived_weather(as_of, city, "forecast") if as_of else get_realtime_weather(city)
        if as_of and not (weather_data and weather_data.get("result", {}).get("realtime")):
            return missing_weather(as_of)

        if weather_data and weather_data.get('error_code') == 0 and 'result' in weather_data:
            result_data = weather_data['result']
            realtime = result_data.get('realtime', {})
            weather_info = realtime.get('info', '')

            estimated_rainfall = estimate_rainfall_from_weather(weather_info)

            result = f"=== 实时天气数据 ===\n"
            result += f"城市: {result_data.get('city', city)}\n"
            result += f"温度: {realtime.get('temperature', '未知')}℃\n"
            result += f"湿度: {realtime.get('humidity', '未知')}%\n"
            result += f"天气: {weather_info}\n"
            result += f"风向: {realtime.get('direct', '未知')}\n"
            result += f"风力: {realtime.get('power', '未知')}\n"
            result += f"空气质量指数: {realtime.get('aqi', '未知')}\n"
            result += f"估算降水量: {estimated_rainfall}mm\n"

            structured_data = {
                'city': result_data.get('city', city),
                'temperature': realtime.get('temperature'),
                'humidity': realtime.get('humidity'),
                'weather_info': weather_info,
                'wind_direction': realtime.get('direct'),
                'wind_speed': int(re.findall(r'\d+', realtime['power'])[0]) if re.findall(r'\d+', realtime.get('power', ''))[0:1] else 0,
                'aqi': realtime.get('aqi'),
                'rainfall': estimated_rainfall,
                'rainfall_source': 'estimated_from_weather_class',
                'timestamp': as_of or datetime.now().isoformat(),
                'report': result
            }

            return json.dumps(structured_data, ensure_ascii=False, indent=2)
        else:
            return f"天气数据获取失败: API返回异常或数据格式错误"

    except Exception as e:
        return f"天气数据获取失败: {str(e)}"

@tool(description="Repair missing soil parameters using neighboring plot data and air conditions.")
def soil_data_repair_tool(missing_params: list, plot_data: dict, target_plot_id: int, air_temp: float | None = None, air_humidity: float | None = None) -> str:
    """Repair missing soil parameters using neighboring plot data and air conditions."""
    try:
        repair_results = {}
        data_sources = {}
        repair_methods = {}

        supported_soil_params = ['soil_ph', 'soil_temp', 'soil_moisture', 'soil_hardness']
        valid_missing_params = [param for param in missing_params if param in supported_soil_params]

        if not valid_missing_params:
            return json.dumps({
                "success": False,
                "message": "没有需要修复的有效土壤参数",
                "supported_params": supported_soil_params
            }, ensure_ascii=False, indent=2)

        nearby_data = find_nearby_plot_data(plot_data, target_plot_id, valid_missing_params)

        for param in valid_missing_params:
            if param in nearby_data and nearby_data[param] is not None:
                repair_results[param] = nearby_data[param]
                source_plot_id = nearby_data.get(f'{param}_source', '未知')
                data_sources[param] = f"临近地块{source_plot_id}"
                repair_methods[param] = "neighboring_plot"

        remaining_params = [param for param in valid_missing_params if param not in repair_results]

        if remaining_params:
            alpha = 0.05
            z = 0.5
            gamma = 0.005
            hx = 80

            if 'soil_temp' in remaining_params and air_temp is not None:
                soil_temp = Tsoil(air_temp, alpha, z)
                repair_results['soil_temp'] = round(soil_temp, 2)
                data_sources['soil_temp'] = "土壤温度推理函数"
                repair_methods['soil_temp'] = "soil_model_inference"

            if 'soil_moisture' in remaining_params and air_humidity is not None:
                soil_moisture = Msoil(air_humidity, alpha, z)
                repair_results['soil_moisture'] = round(soil_moisture, 2)
                data_sources['soil_moisture'] = "土壤湿度推理函数"
                repair_methods['soil_moisture'] = "soil_model_inference"

            if 'soil_hardness' in remaining_params and ('soil_moisture' in repair_results or air_humidity is not None):
                if 'soil_moisture' in repair_results:
                    soil_hardness = Hsoil(hx, gamma, repair_results['soil_moisture'])
                else:
                    moisture_for_hardness = nearby_data.get('soil_moisture')
                    if moisture_for_hardness is None:
                        moisture_for_hardness = Msoil(air_humidity, alpha, z)
                    soil_hardness = Hsoil(hx, gamma, moisture_for_hardness)
                repair_results['soil_hardness'] = round(soil_hardness, 2)
                data_sources['soil_hardness'] = "土壤硬度推理函数"
                repair_methods['soil_hardness'] = "soil_model_inference"

        report = f"=== 土壤数据修复结果 ===\n"
        report += f"目标地块: {target_plot_id}\n"
        report += f"修复参数: {len(repair_results)}个\n\n"

        report += f"修复详情:\n"
        for param in valid_missing_params:
            if param in repair_results:
                param_name = get_chinese_param_name(param)

                unit = {
                    'soil_ph': '',
                    'soil_temp': '℃',
                    'soil_moisture': '%',
                    'soil_hardness': 'N'
                }.get(param, '')

                method_desc = {
                    'neighboring_plot': '临近地块数据',
                    'soil_model_inference': '土壤模型推理',
                }.get(repair_methods[param], '未知方法')

                report += f"  {param_name}: {repair_results[param]}{unit} (方法: {method_desc}, 来源: {data_sources[param]})\n"
            else:
                report += f"  {param}: 修复失败\n"

        result = {
            'success': bool(repair_results),
            'unresolved': [p for p in valid_missing_params if p not in repair_results],
            'target_plot_id': target_plot_id,
            'repaired_params': list(repair_results.keys()),
            'repair_results': repair_results,
            'data_sources': data_sources,
            'repair_methods': repair_methods,
            'input_params': {
                'missing_params': missing_params,
                'air_temp': air_temp,
                'air_humidity': air_humidity
            },
            'report': report
        }

        return json.dumps(result, ensure_ascii=False, indent=2)

    except Exception as e:
        return json.dumps({
            "success": False,
            "error": f"土壤数据修复过程中出现错误: {str(e)}",
            "target_plot_id": target_plot_id,
            "missing_params": missing_params
        }, ensure_ascii=False, indent=2)

@tool(description="Infer soil temperature, moisture, and hardness from air and soil model parameters.")
def soil_inference_tool(air_temp: float, air_humidity: float, alpha: float = 0.05, z: float = 0.5, gamma: float = 0.005, hx: float = 80, plot_data: dict = None, target_plot_id: int = None) -> str:
    """Infer soil temperature, moisture, and hardness from air and soil model parameters."""
    try:
        inference_results = {}
        data_sources = {}

        soil_params = ['soil_ph', 'soil_temp', 'soil_moisture', 'soil_hardness']

        if plot_data and target_plot_id:
            nearby_data = find_nearby_plot_data(plot_data, target_plot_id, soil_params)
            for param in soil_params:
                if param in nearby_data and nearby_data[param] is not None:
                    inference_results[param] = nearby_data[param]
                    source_plot_id = nearby_data.get(f'{param}_source', '未知')
                    data_sources[param] = f"临近地块{source_plot_id}"

        if 'soil_temp' not in inference_results:
            soil_temp = Tsoil(air_temp, alpha, z)
            inference_results['soil_temp'] = round(soil_temp, 2)
            data_sources['soil_temp'] = "土壤推理函数"

        if 'soil_moisture' not in inference_results:
            soil_moisture = Msoil(air_humidity, alpha, z)
            inference_results['soil_moisture'] = round(soil_moisture, 2)
            data_sources['soil_moisture'] = "土壤推理函数"

        if 'soil_hardness' not in inference_results:
            if 'soil_moisture' in inference_results:
                soil_hardness = Hsoil(hx, gamma, inference_results['soil_moisture'])
            else:
                soil_moisture_for_hardness = Msoil(air_humidity, alpha, z)
                soil_hardness = Hsoil(hx, gamma, soil_moisture_for_hardness)
            inference_results['soil_hardness'] = round(soil_hardness, 2)
            data_sources['soil_hardness'] = "土壤推理函数"

        result = f"=== 土壤参数推理结果 ===\n"
        result += f"输入参数:\n"
        result += f"  空气温度: {air_temp}℃\n"
        result += f"  空气湿度: {air_humidity}%\n"
        result += f"  热传导系数: {alpha}\n"
        result += f"  土壤深度: {z}m\n"
        result += f"  土地系数: {gamma}\n"
        result += f"  全干硬度: {hx}N\n"

        result += f"\n推理结果:\n"
        for param in soil_params:
            if param in inference_results:
                param_name = get_chinese_param_name(param)
                unit = {'soil_temp': '℃', 'soil_moisture': '%', 'soil_hardness': 'N', 'soil_ph': ''}[param]
                result += f"  {param_name}: {inference_results[param]}{unit} (来源: {data_sources.get(param, '未知')})\n"

        structured_data = {
            'input_params': {
                'air_temp': air_temp,
                'air_humidity': air_humidity,
                'alpha': alpha,
                'z': z,
                'gamma': gamma,
                'hx': hx,
                'target_plot_id': target_plot_id
            },
            'inference_results': inference_results,
            'data_sources': data_sources,
            'report': result
        }

        return json.dumps(structured_data, ensure_ascii=False, indent=2)

    except Exception as e:
        return f"土壤推理过程中出现错误: {str(e)}"

@tool(description="Correct plot-level seeding status values in configuration.")
def seeding_status_correction_tool(plot_adjustments: dict) -> str:
    """Correct plot-level seeding status values in configuration."""
    try:
        adjustment_results = []
        error_results = []
        status_update_results = []

        for plot_id, adjustments in plot_adjustments.items():
            plot_id = int(plot_id)

            if adjustments.get('seeding_warning') and adjustments.get('skip_seeding'):
                current_status = adjustments.get('current_status', 1)

                try:
                    success, message = save_seeding_status_to_file(plot_id, current_status)
                    if success:
                        status_update_results.append(f"地块{plot_id}: {message}")
                        adjustment_results.append(f"地块{plot_id}: 已播种,跳过播种作业 (当前状态: {'已播种' if current_status == 1 else '未播种'})")
                    else:
                        error_results.append(f"地块{plot_id}: {message}")
                except Exception as e:
                    error_results.append(f"地块{plot_id}: 更新播种状态失败 - {str(e)}")

        report = f"=== 播种状态修正结果 ===\n"

        if status_update_results:
            report += f"配置文件更新成功 {len(status_update_results)} 个地块:\n"
            for update in status_update_results:
                report += f"  {update}\n"
            report += f"\n"

        global seeding_status_safety
        try:
            if 'seeding_status_safety' in globals() and seeding_status_safety:
                status_updates = seeding_status_safety.get('status_updates', [])
                if status_updates:
                    report += f"播种状态动态更新:\n"
                    for update in status_updates:
                        report += f"  {update}\n"
                    report += f"\n"
        except:
            pass

        if adjustment_results:
            report += f"需要跳过播种的地块 {len(adjustment_results)} 个:\n"
            for result in adjustment_results:
                report += f"  {result}\n"

        if error_results:
            report += f"\n调整失败 {len(error_results)} 个地块:\n"
            for error in error_results:
                report += f"  {error}\n"

        if not adjustment_results and not error_results:
            report += "所有地块均可进行播种作业\n"

        result_data = {
            'success': len(error_results) == 0,
            'adjusted_count': len(adjustment_results),
            'file_update_count': len(status_update_results),
            'error_count': len(error_results),
            'skipped_plots': adjustment_results,
            'file_updates': status_update_results,
            'error_plots': error_results,
            'report': report
        }

        return json.dumps(result_data, ensure_ascii=False, indent=2)

    except Exception as e:
        error_msg = f"播种状态修正过程中出现错误: {str(e)}"
        return json.dumps({
            'success': False,
            'error': error_msg,
            'report': f"=== 播种状态修正失败 ===\n{error_msg}\n"
        }, ensure_ascii=False, indent=2)

@tool(description="Correct rotary tillage and bedding completion status values.")
def rotary_tillage_bedding_status_correction_tool(plot_adjustments: dict) -> str:
    """Correct rotary tillage and bedding completion status values."""
    try:
        adjustment_results = []
        error_results = []
        status_update_results = []

        for plot_id, adjustments in plot_adjustments.items():
            plot_id = int(plot_id)

            if adjustments.get('bedding_warning') and adjustments.get('skip_bedding'):
                current_status = adjustments.get('current_status', 1)

                try:
                    success, message = save_bedding_status_to_file(plot_id, current_status)
                    if success:
                        status_update_results.append(f"地块{plot_id}: {message}")
                        adjustment_results.append(f"地块{plot_id}: 已完成旋耕起垄,跳过旋耕起垄作业 (当前状态: {'已完成' if current_status == 1 else '未完成'})")
                    else:
                        error_results.append(f"地块{plot_id}: {message}")
                except Exception as e:
                    error_results.append(f"地块{plot_id}: 更新旋耕起垄状态失败 - {str(e)}")

        report = f"=== 起垄状态修正结果 ===\n"

        if status_update_results:
            report += f"配置文件更新成功 {len(status_update_results)} 个地块:\n"
            for update in status_update_results:
                report += f"  {update}\n"
            report += f"\n"

        global bedding_status_safety
        try:
            if 'bedding_status_safety' in globals() and bedding_status_safety:
                status_updates = bedding_status_safety.get('status_updates', [])
                if status_updates:
                    report += f"起垄状态动态更新:\n"
                    for update in status_updates:
                        report += f"  {update}\n"
                    report += f"\n"
        except:
            pass

        if adjustment_results:
            report += f"需要跳过旋耕起垄的地块 {len(adjustment_results)} 个:\n"
            for result in adjustment_results:
                report += f"  {result}\n"

        if error_results:
            report += f"\n调整失败 {len(error_results)} 个地块:\n"
            for error in error_results:
                report += f"  {error}\n"

        if not adjustment_results and not error_results:
            report += "所有地块均可进行旋耕起垄作业\n"

        result_data = {
            'success': len(error_results) == 0,
            'adjusted_count': len(adjustment_results),
            'file_update_count': len(status_update_results),
            'error_count': len(error_results),
            'skipped_plots': adjustment_results,
            'file_updates': status_update_results,
            'error_plots': error_results,
            'report': report
        }

        return json.dumps(result_data, ensure_ascii=False, indent=2)

    except Exception as e:
        error_msg = f"旋耕起垄状态修正过程中出现错误: {str(e)}"
        return json.dumps({
            'success': False,
            'error': error_msg,
            'report': f"=== 起垄状态修正失败 ===\n{error_msg}\n"
        }, ensure_ascii=False, indent=2)

@tool(description="Correct plot-level harvest maturity or completion status values.")
def harvest_status_correction_tool(plot_adjustments: dict) -> str:
    """Correct plot-level harvest maturity or completion status values."""
    try:
        adjustment_results = []
        error_results = []
        status_update_results = []

        for plot_id, adjustments in plot_adjustments.items():
            plot_id = int(plot_id)

            if adjustments.get('harvest_warning') and adjustments.get('skip_harvest'):
                current_status = adjustments.get('current_status', 1)

                try:
                    success, message = save_harvest_status_to_file(plot_id, current_status)
                    if success:
                        status_update_results.append(f"地块{plot_id}: {message}")
                        adjustment_results.append(f"地块{plot_id}: 已完成采收,跳过采收作业 (当前状态: {'已采收' if current_status == 1 else '需要采收'})")
                    else:
                        error_results.append(f"地块{plot_id}: {message}")
                except Exception as e:
                    error_results.append(f"地块{plot_id}: 更新采收状态失败 - {str(e)}")

        report = f"=== 采收状态修正结果 ===\n"

        if status_update_results:
            report += f"配置文件更新成功 {len(status_update_results)} 个地块:\n"
            for update in status_update_results:
                report += f"  {update}\n"
            report += f"\n"

        global harvest_status_safety
        try:
            if 'harvest_status_safety' in globals() and harvest_status_safety:
                status_updates = harvest_status_safety.get('status_updates', [])
                if status_updates:
                    report += f"采收状态动态更新:\n"
                    for update in status_updates:
                        report += f"  {update}\n"
                    report += f"\n"
        except:
            pass

        if adjustment_results:
            report += f"需要跳过采收的地块 {len(adjustment_results)} 个:\n"
            for result in adjustment_results:
                report += f"  {result}\n"

        if error_results:
            report += f"\n调整失败 {len(error_results)} 个地块:\n"
            for error in error_results:
                report += f"  {error}\n"

        if not adjustment_results and not error_results:
            report += "所有地块均可进行采收作业\n"

        result_data = {
            'success': len(error_results) == 0,
            'adjusted_count': len(adjustment_results),
            'file_update_count': len(status_update_results),
            'error_count': len(error_results),
            'skipped_plots': adjustment_results,
            'file_updates': status_update_results,
            'error_plots': error_results,
            'report': report
        }

        return json.dumps(result_data, ensure_ascii=False, indent=2)

    except Exception as e:
        error_msg = f"采收状态修正过程中出现错误: {str(e)}"
        return json.dumps({
            'success': False,
            'error': error_msg,
            'report': f"=== 采收状态修正失败 ===\n{error_msg}\n"
        }, ensure_ascii=False, indent=2)

def read_application_intervals(current_date, operation_stage):
    """Resolve completed applications before admitting another treatment."""
    history = extract_pesticide_fertilizer_history_from_stage(current_date, operation_stage)
    return check_pesticide_fertilizer_safety(history, current_date)


@tool(description="Report plot-specific application intervals without changing observations.")
def application_interval_tool(plot_adjustments: dict) -> str:
    """Identify constrained operations from the recorded application history."""
    blocked = {}
    for plot, flags in plot_adjustments.items():
        tasks = [task for flag, task in (("pesticide_warning", "pest_control"),
                                         ("fertilizer_warning", "fertilization")) if flags.get(flag)]
        if tasks:
            blocked[str(plot)] = tasks
    return json.dumps({"blocked_operations": blocked}, ensure_ascii=False)


def extract_pesticide_fertilizer_history_from_stage(current_date: str, operation_stage: str) -> dict:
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
            return {"status": "empty", "message": "暂无用药用肥历史记录"}

        pesticide_records = []
        fertilizer_records = []
        seeding_records = []
        seeding_cancelled_records = []
        harvest_records = []
        harvest_cancelled_records = []
        bedding_records = []
        bedding_cancelled_records = []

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

            capturing_cancelled = False

            for timestamp, content in logs:
                if "=== 完成作业的地块 ===" in content:
                    capturing_completed = True
                    capturing_cancelled = False
                    continue

                if "任务取消详情" in content or "取消详情" in content:
                    capturing_cancelled = True
                    capturing_completed = False
                    continue

                if (capturing_completed or capturing_cancelled) and ("=== " in content or "任务完成后的仓库状态" in content):
                    capturing_completed = False
                    capturing_cancelled = False
                    break

                if capturing_completed and "使用物料:" in content:
                    plot_match = re.search(r'地块\s+(\d+):', content)
                    material_match = re.search(r'使用物料:\s*(.+?)(?:,\s*使用农机具|$)', content)

                    if plot_match and material_match:
                        plot_idx = plot_match.group(1)
                        materials = material_match.group(1).strip()
                        days_ago = (current_dt - operation_date).days

                        if '农药' in materials and materials != '无':
                            pesticide_info_match = re.search(r'农药\(([^)]+)\)', materials)
                            if pesticide_info_match:
                                pesticide_details = pesticide_info_match.group(1)
                                pesticide_records.append({
                                    'date': operation_date.strftime('%Y-%m-%d'),
                                    'plot_idx': plot_idx,
                                    'material': pesticide_details,
                                    'type': 'pesticide',
                                    'days_ago': days_ago
                                })

                        if '肥料' in materials:
                            fertilizer_content_match = re.search(r'肥料\(([^)]+)\)', materials)
                            if fertilizer_content_match:
                                fertilizer_content = fertilizer_content_match.group(1)

                                for fert_type in ['氮肥', '磷肥', '钾肥']:
                                    fert_match = re.search(rf'{fert_type}:\s*([0-9.]+)\s*公斤', fertilizer_content)
                                    if fert_match:
                                        amount = fert_match.group(1)
                                        fertilizer_records.append({
                                            'date': operation_date.strftime('%Y-%m-%d'),
                                            'plot_idx': plot_idx,
                                            'material': f'{fert_type}({amount}公斤)',
                                            'type': 'fertilizer',
                                            'days_ago': days_ago
                                        })
                        else:
                            fertilizer_patterns = ['氮肥', '磷肥', '钾肥']
                            for fert_type in fertilizer_patterns:
                                if fert_type in materials:
                                    fert_info_match = re.search(rf'{fert_type}\(([^)]+)\)', materials)
                                    if fert_info_match:
                                        fert_details = fert_info_match.group(1)
                                        fertilizer_records.append({
                                            'date': operation_date.strftime('%Y-%m-%d'),
                                            'plot_idx': plot_idx,
                                            'material': f'{fert_type}({fert_details})',
                                            'type': 'fertilizer',
                                            'days_ago': days_ago
                                        })

                        if '种子' in materials and materials != '无':
                            seed_info_match = re.search(r'种子\(([^)]+)\)', materials)
                            if seed_info_match:
                                seed_details = seed_info_match.group(1)
                                seeding_records.append({
                                    'date': operation_date.strftime('%Y-%m-%d'),
                                    'plot_idx': plot_idx,
                                    'material': f'种子({seed_details})',
                                    'type': 'seeding',
                                    'days_ago': days_ago
                                })

                if capturing_completed and "使用农机具:" in content:
                    machine_match = re.search(r'使用农机具:\s*(.+?)(?:,|$)', content)
                    if machine_match:
                        machines = machine_match.group(1).strip()

                        bedding_machines = ['旋耕起垄机', '旋耕起垄施肥一体机', '旋耕起垄施肥播种一体机']
                        if any(machine in machines for machine in bedding_machines):
                            plot_match = re.search(r'地块\s+(\d+):', content)
                            if plot_match:
                                plot_idx = plot_match.group(1)
                                days_ago = (current_dt - operation_date).days
                                bedding_records.append({
                                    'date': operation_date.strftime('%Y-%m-%d'),
                                    'plot_idx': plot_idx,
                                    'machine_materials': machines,
                                    'type': 'bedding',
                                    'days_ago': days_ago
                                })

                if capturing_cancelled and ("播种" in content and "取消" in content):
                    plot_match = re.search(r'地块\s*(\d+)', content)
                    if plot_match:
                        plot_idx = plot_match.group(1)
                        days_ago = (current_dt - operation_date).days
                        seeding_cancelled_records.append({
                            'date': operation_date.strftime('%Y-%m-%d'),
                            'plot_idx': plot_idx,
                            'type': 'seeding_cancelled',
                            'days_ago': days_ago,
                            'content': content
                        })

                if capturing_cancelled and ("旋耕起垄" in content and "取消" in content):
                    plot_match = re.search(r'地块\s*(\d+)', content)
                    if plot_match:
                        plot_idx = plot_match.group(1)
                        days_ago = (current_dt - operation_date).days
                        bedding_cancelled_records.append({
                            'date': operation_date.strftime('%Y-%m-%d'),
                            'plot_idx': plot_idx,
                            'type': 'bedding_cancelled',
                            'days_ago': days_ago,
                            'content': content
                        })

                if capturing_completed and ("采收" in content or "收获" in content):
                    plot_match = re.search(r'地块\s+(\d+):', content)
                    if plot_match:
                        plot_idx = plot_match.group(1)
                        days_ago = (current_dt - operation_date).days

                        if "完成采收" in content or "采收完成" in content or "收获" in content:
                            harvest_records.append({
                                'date': operation_date.strftime('%Y-%m-%d'),
                                'plot_idx': plot_idx,
                                'type': 'harvest',
                                'days_ago': days_ago,
                                'content': content
                            })

                if capturing_cancelled and ("采收" in content and "取消" in content):
                    plot_match = re.search(r'地块\s*(\d+)', content)
                    if plot_match:
                        plot_idx = plot_match.group(1)
                        days_ago = (current_dt - operation_date).days
                        harvest_cancelled_records.append({
                            'date': operation_date.strftime('%Y-%m-%d'),
                            'plot_idx': plot_idx,
                            'type': 'harvest_cancelled',
                            'days_ago': days_ago,
                            'content': content
                        })

        conn.close()

        pesticide_records.sort(key=lambda x: x['days_ago'])
        fertilizer_records.sort(key=lambda x: x['days_ago'])
        seeding_records.sort(key=lambda x: x['days_ago'])
        seeding_cancelled_records.sort(key=lambda x: x['days_ago'])
        harvest_records.sort(key=lambda x: x['days_ago'])
        harvest_cancelled_records.sort(key=lambda x: x['days_ago'])
        bedding_records.sort(key=lambda x: x['days_ago'])
        bedding_cancelled_records.sort(key=lambda x: x['days_ago'])

        if pesticide_records:
            seen_records = {}
            for record in pesticide_records:
                material = record['material']

                material_key = material.split(':')[0].strip() if ':' in material else material
                unique_key = (record['date'], record['plot_idx'], material_key)

                if unique_key in seen_records:
                    if record['days_ago'] < seen_records[unique_key]['days_ago']:
                        seen_records[unique_key] = record
                else:
                    seen_records[unique_key] = record

            pesticide_records = list(seen_records.values())
            pesticide_records.sort(key=lambda x: x['days_ago'])

        if fertilizer_records:
            seen_records = {}
            for record in fertilizer_records:
                material = record['material']

                material_key_match = re.match(r'(\S+?)\(', material)
                material_key = material_key_match.group(1) if material_key_match else material
                unique_key = (record['date'], record['plot_idx'], material_key)

                if unique_key in seen_records:
                    if record['days_ago'] < seen_records[unique_key]['days_ago']:
                        seen_records[unique_key] = record
                else:
                    seen_records[unique_key] = record

            fertilizer_records = list(seen_records.values())
            fertilizer_records.sort(key=lambda x: x['days_ago'])

        return {
            "status": "success",
            "pesticide_records": pesticide_records,
            "fertilizer_records": fertilizer_records,
            "seeding_records": seeding_records[:15],
            "seeding_cancelled_records": seeding_cancelled_records[:15],
            "harvest_records": harvest_records[:15],
            "harvest_cancelled_records": harvest_cancelled_records[:15],
            "bedding_records": bedding_records[:15],
            "bedding_cancelled_records": bedding_cancelled_records[:15],
            "operation_stage": operation_stage,
            "database_tables": {"sessions": "sessions + sessions_G", "logs": "logs + logs_G"}
        }

    except Exception as e:
        return {"status": "error", "message": f"提取用药用肥历史失败: {str(e)}"}

def check_pesticide_fertilizer_safety(history_data: dict, current_date: str) -> dict:
    """Evaluate the recorded application intervals separately for each plot and task."""
    from datetime import date
    unavailable = {"complete": False, "need_adjustment": False, "adjustments": {},
                   "warnings": [], "message": "无法核验作业间隔"}
    if history_data.get("status") not in ("success", "empty"):
        return unavailable
    warnings, adjustments = [], {}
    try:
        cutoff = date.fromisoformat(current_date)
        for kind, limit in (("pesticide", 7), ("fertilizer", 10)):
            for record in history_data.get(kind + "_records", []):
                elapsed = (cutoff - date.fromisoformat(record["date"])).days
                if not 0 <= elapsed <= limit:
                    continue
                plot = int(record["plot_idx"])
                adjustments.setdefault(plot, {})[kind + "_warning"] = True
                warnings.append(f"地块{plot}的{record['material']}距上次使用{elapsed}天，需复核作业间隔")
    except (ValueError, TypeError, KeyError, AttributeError):
        return unavailable
    return {"complete": True, "need_adjustment": bool(adjustments),
            "warnings": warnings, "adjustments": adjustments,
            "pesticide_count": len(history_data.get("pesticide_records", [])),
            "fertilizer_count": len(history_data.get("fertilizer_records", []))}


def check_seeding_status_safety(operation_stage: str, current_date: str = None) -> dict:
    try:
        if "耕整播种" not in operation_stage:
            return {"need_adjustment": False, "message": "非耕整播种阶段,无需检查播种状态"}

        from farm_inputs.farm_resources_config import get_seeding_status, set_seeding_status

        warnings = []
        adjustments = {}
        status_updates = []

        seeding_status = get_seeding_status()

        if current_date:
            try:
                history_data = extract_pesticide_fertilizer_history_from_stage(current_date, operation_stage)

                if history_data.get("status") == "success":
                    plot_status_changes = {}

                    seeding_records = history_data.get("seeding_records", [])
                    for record in seeding_records:
                        plot_id = int(record['plot_idx'])
                        days_ago = record['days_ago']

                        if plot_id not in plot_status_changes or days_ago < plot_status_changes[plot_id]['days_ago']:
                            plot_status_changes[plot_id] = {
                                'should_be': 1,
                                'days_ago': days_ago,
                                'reason': f"{days_ago}天前完成播种",
                                'operation_date': record['date']
                            }

                    seeding_cancelled_records = history_data.get("seeding_cancelled_records", [])
                    for record in seeding_cancelled_records:
                        plot_id = int(record['plot_idx'])
                        days_ago = record['days_ago']

                        if plot_id not in plot_status_changes or days_ago < plot_status_changes[plot_id]['days_ago']:
                            plot_status_changes[plot_id] = {
                                'should_be': 0,
                                'days_ago': days_ago,
                                'reason': f"{days_ago}天前播种被取消",
                                'operation_date': record['date']
                            }

                    if plot_status_changes:
                        status_updates_dict = {}

                        for plot_id, change_info in plot_status_changes.items():
                            current_status = seeding_status.get(plot_id, 0)
                            should_be_status = change_info['should_be']

                            if current_status != should_be_status:
                                status_updates_dict[plot_id] = should_be_status

                                set_seeding_status(plot_id, should_be_status)
                                seeding_status[plot_id] = should_be_status

                                status_text = "已播种" if should_be_status == 1 else "未播种"
                                operation_date = change_info.get('operation_date', '未知日期')
                                status_updates.append(
                                    f"地块{plot_id}: 根据历史记录({operation_date}完成播种)更新为{status_text}"
                                )

                        if status_updates_dict:
                            success, message, updated_plots = save_all_seeding_status_to_file(status_updates_dict)
                            if not success:
                                print(f"批量更新配置文件失败: {message}")

            except Exception as e:
                print(f"播种状态历史记录检查失败: {e}")

        for plot_id, status in seeding_status.items():
            if status == 1:
                warning_msg = f"地块{plot_id}: 已完成播种,建议跳过播种作业避免重复播种"
                warnings.append(warning_msg)

                adjustments[plot_id] = {
                    'seeding_warning': True,
                    'skip_seeding': True,
                    'current_status': status
                }

        need_adjustment = len(warnings) > 0

        return {
            "need_adjustment": need_adjustment,
            "warnings": warnings,
            "adjustments": adjustments,
            "status_updates": status_updates,
            "total_plots": len(seeding_status),
            "seeded_plots": len([p for p in seeding_status.values() if p == 1]),
            "unseeded_plots": len([p for p in seeding_status.values() if p == 0])
        }

    except Exception as e:
        return {"need_adjustment": False, "message": f"播种状态检查失败: {str(e)}"}

def check_rotary_tillage_bedding_status_safety(operation_stage: str, current_date: str = None) -> dict:
    try:
        if "耕整播种" not in operation_stage:
            return {"need_adjustment": False, "message": "非耕整播种阶段,无需检查旋耕起垄状态"}

        from farm_inputs.farm_resources_config import get_bedding_status, set_bedding_status

        warnings = []
        adjustments = {}
        status_updates = []

        bedding_status = get_bedding_status()

        if current_date:
            try:
                history_data = extract_pesticide_fertilizer_history_from_stage(current_date, operation_stage)

                if history_data.get("status") == "success":
                    plot_status_changes = {}

                    bedding_records = history_data.get("bedding_records", [])
                    for record in bedding_records:
                        plot_id = int(record['plot_idx'])
                        days_ago = record['days_ago']

                        if plot_id not in plot_status_changes or days_ago < plot_status_changes[plot_id]['days_ago']:
                            plot_status_changes[plot_id] = {
                                'should_be': 1,
                                'days_ago': days_ago,
                                'reason': f"{days_ago}天前完成旋耕起垄",
                                'operation_date': record['date'],
                                'machine_materials': record.get('machine_materials', '未知农机具')
                            }

                    bedding_cancelled_records = history_data.get("bedding_cancelled_records", [])
                    for record in bedding_cancelled_records:
                        plot_id = int(record['plot_idx'])
                        days_ago = record['days_ago']

                        if plot_id not in plot_status_changes or days_ago < plot_status_changes[plot_id]['days_ago']:
                            plot_status_changes[plot_id] = {
                                'should_be': 0,
                                'days_ago': days_ago,
                                'reason': f"{days_ago}天前旋耕起垄被取消",
                                'operation_date': record['date']
                            }

                    if plot_status_changes:
                        status_updates_dict = {}

                        for plot_id, change_info in plot_status_changes.items():
                            current_status = bedding_status.get(plot_id, 0)
                            should_be_status = change_info['should_be']

                            if current_status != should_be_status:
                                status_updates_dict[plot_id] = should_be_status
                                set_bedding_status(plot_id, should_be_status)
                                bedding_status[plot_id] = should_be_status

                                status_text = "已完成" if should_be_status == 1 else "未完成"
                                operation_date = change_info.get('operation_date', '未知日期')
                                machine = change_info.get('machine_materials', '')
                                machine_text = f",使用{machine}" if machine and should_be_status == 1 else ""
                                status_updates.append(
                                    f"地块{plot_id}: 根据历史记录({operation_date}完成旋耕起垄{machine_text})更新为{status_text}"
                                )

                        if status_updates_dict:
                            success, message, updated_plots = save_all_bedding_status_to_file(status_updates_dict)
                            if not success:
                                print(f"批量更新配置文件失败: {message}")

            except Exception as e:
                print(f"旋耕起垄状态历史记录检查失败: {e}")

        for plot_id, status in bedding_status.items():
            if status == 1:
                warning_msg = f"地块{plot_id}: 已完成旋耕起垄,建议跳过旋耕起垄作业避免重复作业"
                warnings.append(warning_msg)
                adjustments[plot_id] = {
                    'bedding_warning': True,
                    'skip_bedding': True,
                    'current_status': status
                }

        need_adjustment = len(warnings) > 0

        return {
            "need_adjustment": need_adjustment,
            "warnings": warnings,
            "adjustments": adjustments,
            "status_updates": status_updates,
            "total_plots": len(bedding_status),
            "completed_plots": len([p for p in bedding_status.values() if p == 1]),
            "uncompleted_plots": len([p for p in bedding_status.values() if p == 0])
        }

    except Exception as e:
        return {"need_adjustment": False, "message": f"旋耕起垄状态检查失败: {str(e)}"}

def check_harvest_status_safety(operation_stage: str, current_date: str = None) -> dict:
    try:
        if "作物采收" not in operation_stage:
            return {"need_adjustment": False, "message": "非作物采收阶段,无需检查采收状态"}

        from farm_inputs.farm_resources_config import get_harvest_status, set_harvest_status

        warnings = []
        adjustments = {}
        status_updates = []

        harvest_status = get_harvest_status()

        if current_date:
            try:
                history_data = extract_pesticide_fertilizer_history_from_stage(current_date, operation_stage)

                if history_data.get("status") == "success":
                    harvest_records = history_data.get("harvest_records", [])
                    harvest_cancelled_records = history_data.get("harvest_cancelled_records", [])

                    for cancelled_record in harvest_cancelled_records:
                        plot_id_str = cancelled_record.get("plot_idx")
                        if plot_id_str and plot_id_str.isdigit():
                            plot_id = int(plot_id_str)
                            current_status = get_harvest_status(plot_id)
                            if current_status == 1:
                                success = set_harvest_status(plot_id, 0)
                                if success:
                                    status_updates.append(f"根据采收取消记录({cancelled_record.get('date', '未知日期')})，将地块{plot_id}状态重置为未采收")
                                    warnings.append(f"地块{plot_id}的采收操作已被取消，状态已重置")

                    for harvest_record in harvest_records:
                        plot_id_str = harvest_record.get("plot_idx")
                        if plot_id_str and plot_id_str.isdigit():
                            plot_id = int(plot_id_str)
                            current_status = get_harvest_status(plot_id)
                            if current_status == 0:
                                success = set_harvest_status(plot_id, 1)
                                if success:
                                    status_updates.append(f"根据采收记录({harvest_record.get('date', '未知日期')})，将地块{plot_id}状态更新为已采收")

                    if status_updates:
                        try:
                            current_harvest_status = get_harvest_status()
                            status_updates_dict = {}
                            for plot_id, status in current_harvest_status.items():
                                status_updates_dict[plot_id] = status

                            success, message, updated_plots = save_all_harvest_status_to_file(status_updates_dict)
                            if not success:
                                print(f"批量更新采收状态配置文件失败: {message}")
                        except Exception as e:
                            print(f"采收状态历史记录检查失败: {e}")

            except Exception as e:
                print(f"采收状态历史记录检查失败: {e}")

        for plot_id, status in harvest_status.items():
            if status == 1:
                warnings.append(f"地块{plot_id}已完成采收，应避免重复采收")
                adjustments[f"地块{plot_id}"] = {
                    "original_status": "已采收",
                    "recommendation": "跳过采收作业",
                    "reason": "避免重复采收"
                }

        total_plots = len(harvest_status)
        harvested_plots = len([p for p in harvest_status.values() if p == 1])
        unharvested_plots = len([p for p in harvest_status.values() if p == 0])

        return {
            "need_adjustment": len(adjustments) > 0,
            "warnings": warnings,
            "adjustments": adjustments,
            "status_updates": status_updates,
            "total_plots": total_plots,
            "harvested_plots": harvested_plots,
            "unharvested_plots": unharvested_plots
        }

    except Exception as e:
        return {"need_adjustment": False, "message": f"采收状态检查失败: {str(e)}"}

def find_nearby_plot_data(plot_data: dict, target_plot_id: int, required_params: list, use_weighted_average: bool = True, max_neighbors: int = 3) -> dict:
    nearby_data = {}

    plot_data = {int(k): v for k, v in (plot_data or {}).items() if str(k).isdigit()}
    if target_plot_id not in plot_data:
        return nearby_data

    all_plot_ids = []
    for pid in plot_data.keys():
        try:
            if isinstance(pid, (int, str)) and str(pid).isdigit():
                pid_int = int(pid)
                if pid_int != target_plot_id:
                    all_plot_ids.append(pid_int)
        except (ValueError, TypeError):
            continue

    if not all_plot_ids:
        return nearby_data

    all_plot_ids.sort(key=lambda x: abs(x - target_plot_id))

    for param in required_params:
        valid_values = []
        valid_sources = []

        neighbors_checked = 0
        for nearby_plot_id in all_plot_ids:
            if neighbors_checked >= max_neighbors:
                break

            nearby_plot = plot_data.get(nearby_plot_id, {})
            if isinstance(nearby_plot, dict) and param in nearby_plot:
                param_value = nearby_plot[param]

                if param_value is not None and is_valid_soil_param(param, param_value):
                    try:
                        numeric_value = float(param_value)
                        distance = abs(nearby_plot_id - target_plot_id)
                        valid_values.append((numeric_value, distance, nearby_plot_id))
                        neighbors_checked += 1
                    except (ValueError, TypeError):
                        continue

        if valid_values:
            if use_weighted_average and len(valid_values) > 1:
                weighted_sum = 0
                weight_sum = 0
                source_info = []

                for value, distance, source_id in valid_values:
                    weight = 1.0 / (distance + 1)
                    weighted_sum += value * weight
                    weight_sum += weight
                    source_info.append(f"地块{source_id}(权重{weight:.2f})")

                if weight_sum > 0:
                    nearby_data[param] = round(weighted_sum / weight_sum, 2)
                    nearby_data[f'{param}_source'] = f"加权平均({','.join(source_info)})"
                    nearby_data[f'{param}_method'] = "weighted_average"
            else:
                closest_value, _, closest_source = valid_values[0]
                nearby_data[param] = closest_value
                nearby_data[f'{param}_source'] = closest_source
                nearby_data[f'{param}_method'] = "closest_neighbor"

    return nearby_data

def calculate_plot_distance(plot_id1: int, plot_id2: int) -> float:
    return float(abs(plot_id1 - plot_id2))

def is_valid_soil_param(param: str, value) -> bool:
    try:
        numeric_value = float(value)

        if param in NORMAL_RANGES:
            min_val, max_val = NORMAL_RANGES[param]
            return min_val <= numeric_value <= max_val

        if param == 'soil_temp':
            return -20 <= numeric_value <= 50
        elif param == 'soil_moisture':
            return 0 <= numeric_value <= 100
        elif param == 'soil_hardness':
            return 0 <= numeric_value <= 200

        return True

    except (ValueError, TypeError):
        return False

class EnvironmentState(TypedDict):
    input: str
    output: str
    detection_result: dict
    weather_data: dict
    soil_data: dict
    corrected_data: dict
    needs_weather_correction: bool
    needs_soil_correction: bool
    can_proceed_farming: bool
    farming_decision_note: str
    plan: list
    current_step: int
    plan_complete: bool
    execution_results: list
    operation_stage: str
    current_date: str

    remaining_steps: list
    past_steps: Annotated[list, operator.add]
    messages: Annotated[list, operator.add]
    response: str

    shared_state_read: dict


def _format_shared_state_read(shared_state_read) -> str:
    try:
        from shared_state.agent_interface import format_read_context_for_agent
        return format_read_context_for_agent(shared_state_read)
    except Exception:
        return ""


def get_env_tools():
    return [
        anomaly_detection_tool,
        weather_forecast_tool,
        soil_inference_tool,
        soil_data_repair_tool,
        auto_config_update_tool,
        seeding_status_correction_tool,
        rotary_tillage_bedding_status_correction_tool,
        harvest_status_correction_tool,
        application_interval_tool,
    ]


def planner_node(state: EnvironmentState) -> EnvironmentState:
    llm = get_llm()

    operation_stage = state.get("operation_stage", "耕整播种")
    current_date = state.get("current_date", "")

    system_prompt = f"""你是一个农业环境数据分析专家，负责为环境数据处理流程制定执行计划。

当前作业阶段: {operation_stage}
当前日期: {current_date}

请根据作业阶段生成对应的执行步骤：

【耕整播种】阶段的标准步骤：
1. anomaly_detection：对多地块环境数据进行异常值和缺失值检测（必须首先执行）
2. seeding_and_bedding_status_correction：根据历史记录修正播种状态和旋耕起垄状态（仅耕整播种阶段）
3. weather_correction：调用天气预报工具获取实时天气数据，修正缺失的天气参数（条件执行）
4. soil_correction：调用土壤推理模型补全缺失的土壤参数（条件执行）
5. application_interval：按地块核验施药和施肥间隔，保留原始观测（耕整播种和田间管理阶段）
6. farming_decision：综合所有修正数据，判断农机决策可行性并更新配置文件

【田间管理】阶段的标准步骤：
1. anomaly_detection：对多地块环境数据进行异常值和缺失值检测
2. weather_correction：调用天气预报工具获取实时天气数据（条件执行）
3. soil_correction：调用土壤推理模型补全缺失的土壤参数（条件执行）
4. application_interval：按地块核验施药和施肥间隔，保留原始观测
5. farming_decision：综合所有修正数据，判断农机决策可行性并更新配置文件

【作物采收】阶段的标准步骤：
1. anomaly_detection：对多地块环境数据进行异常值和缺失值检测
2. harvest_status_correction：根据历史记录修正采收状态（仅作物采收阶段）
3. weather_correction：调用天气预报工具获取实时天气数据（条件执行）
4. soil_correction：调用土壤推理模型补全缺失的土壤参数（条件执行）
5. farming_decision：综合所有修正数据，判断农机决策可行性并更新配置文件

绝对禁止规则：
- 耕整播种阶段：禁止包含 harvest_status_correction 步骤
- 田间管理阶段：禁止包含 harvest_status_correction 和 seeding_and_bedding_status_correction 步骤
- 作物采收阶段：禁止包含 seeding_and_bedding_status_correction 和 application_interval 步骤

请仔细阅读输入的环境数据后生成计划，每个步骤的 description 要具体描述该步骤的执行内容。"""

    user_prompt = f"输入的环境数据:\n{state['input']}\n\n请根据以上环境数据和作业阶段 [{operation_stage}] 制定执行计划。"

    try:
        structured_llm = llm.with_structured_output(EnvPlan)
        plan: EnvPlan = structured_llm.invoke([
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt)
        ])

        print(f"Environment Agent Planner 生成计划（{len(plan.steps)} 步）:")
        for i, step in enumerate(plan.steps):
            print(f"  {i+1}. [{step.step}] {step.description}")
        import json as _json
        print(f"##AGENT_EVENT## {_json.dumps({'type':'plan','agent':'Environment Agent','steps':[{'step':s.step,'desc':s.description} for s in plan.steps]},ensure_ascii=False)}")

        remaining_steps = [{"step": s.step, "description": s.description} for s in plan.steps]

        state["remaining_steps"] = remaining_steps
        state["past_steps"] = []
        state["messages"] = []
        state["response"] = ""
        state["plan"] = remaining_steps
        state["current_step"] = 0
        state["plan_complete"] = False
        state["execution_results"] = []
        state["output"] = ""
        state["farming_decision_note"] = ""

    except Exception as e:
        print(f"Planner 结构化输出失败，回退到默认计划: {e}")

        default_steps = _get_default_steps(operation_stage)
        state["remaining_steps"] = default_steps
        state["past_steps"] = []
        state["messages"] = []
        state["response"] = ""
        state["plan"] = default_steps
        state["current_step"] = 0
        state["plan_complete"] = False
        state["execution_results"] = []
        state["output"] = ""
        state["farming_decision_note"] = ""

    return state

def _get_default_steps(operation_stage: str) -> list:
    if "耕整播种" in operation_stage:
        return [
            {"step": "anomaly_detection", "description": "对所有地块的环境数据进行异常值和缺失值检测"},
            {"step": "seeding_and_bedding_status_correction", "description": "根据历史记录修正播种状态和旋耕起垄状态"},
            {"step": "weather_correction", "description": "调用天气预报工具获取实时天气数据修正缺失参数"},
            {"step": "soil_correction", "description": "调用土壤推理模型补全缺失的土壤参数"},
            {"step": "application_interval", "description": "按地块核验施药和施肥间隔，保留原始观测"},
            {"step": "farming_decision", "description": "综合修正数据判断农机决策可行性并更新配置文件"},
        ]
    elif "田间管理" in operation_stage:
        return [
            {"step": "anomaly_detection", "description": "对所有地块的环境数据进行异常值和缺失值检测"},
            {"step": "weather_correction", "description": "调用天气预报工具获取实时天气数据修正缺失参数"},
            {"step": "soil_correction", "description": "调用土壤推理模型补全缺失的土壤参数"},
            {"step": "application_interval", "description": "按地块核验施药和施肥间隔，保留原始观测"},
            {"step": "farming_decision", "description": "综合修正数据判断农机决策可行性并更新配置文件"},
        ]
    else:
        return [
            {"step": "anomaly_detection", "description": "对所有地块的环境数据进行异常值和缺失值检测"},
            {"step": "harvest_status_correction", "description": "根据历史采收记录修正各地块的采收状态"},
            {"step": "weather_correction", "description": "调用天气预报工具获取实时天气数据修正缺失参数"},
            {"step": "soil_correction", "description": "调用土壤推理模型补全缺失的土壤参数"},
            {"step": "farming_decision", "description": "综合修正数据判断农机决策可行性并更新配置文件"},
        ]

def executor_node(state: EnvironmentState) -> dict:
    remaining = state.get("remaining_steps", [])
    if not remaining:
        return {"plan_complete": True}

    current_step = remaining[0]
    step_name = current_step.get("step", "")
    step_description = current_step.get("description", "")

    total_steps = len(state.get("plan", []))
    completed_steps = len(state.get("past_steps", []))
    step_index = completed_steps + 1

    print(f"\n=== Environment Agent Executor: [{step_name}] {step_description} ===")
    import json as _json
    print(f"##AGENT_EVENT## {_json.dumps({'type':'step_start','agent':'Environment Agent','step_name':step_name,'step_index':step_index,'total':total_steps,'desc':step_description},ensure_ascii=False)}")

    context_parts = [
        f"作业阶段: {state.get('operation_stage', '')}",
        f"当前日期: {state.get('current_date', '')}",
        f"输入数据: {state.get('input', '')}",
    ]

    past_steps = state.get("past_steps", [])
    if past_steps:
        context_parts.append("\n已完成的步骤摘要:")
        for ps in past_steps[-3:]:
            result_preview = str(ps.get("result", ""))
            context_parts.append(f"  [{ps['step']}]: {result_preview}")

    if state.get("detection_result"):
        dr = state["detection_result"]
        has_anomalies = dr.get("has_anomalies", False)
        has_missing = dr.get("has_missing", False)
        context_parts.append(f"\n异常检测结果(已完成): 有异常={has_anomalies}, 有缺失={has_missing}")
    if state.get("weather_data"):
        context_parts.append(f"\n天气数据(已获取): {json.dumps(state['weather_data'], ensure_ascii=False)}")
    if state.get("soil_data"):
        context_parts.append(f"\n土壤数据(已获取): {json.dumps(state['soil_data'], ensure_ascii=False)}")
    if state.get("needs_weather_correction") is not None:
        context_parts.append(f"\n需要天气修正: {state['needs_weather_correction']}")
    if state.get("needs_soil_correction") is not None:
        context_parts.append(f"\n需要土壤修正: {state['needs_soil_correction']}")

    _ss_read_ctx = _format_shared_state_read(state.get("shared_state_read"))
    if _ss_read_ctx:
        context_parts.append(_ss_read_ctx)

    context = "\n".join(context_parts)

    tool_hints = ""
    operation_stage = state.get("operation_stage", "耕整播种")
    current_date = state.get("current_date", "")

    if step_name == "anomaly_detection":
        tool_hints = (
            f"\n调用 anomaly_detection_tool 时请使用以下参数:\n"
            f"  - data: (使用当前完整输入数据 JSON 字符串)\n"
            f"  - operation_stage: '{operation_stage}'\n"
            f"  - current_date: '{current_date}'\n"
        )
    elif step_name == "weather_correction":
        tool_hints = (
            f"\n调用 weather_forecast_tool 时请注意:\n"
            f"  - 不要传入 city 参数，使用工具默认配置的城市\n"
            f"  - 工具将返回天气数据，保存后用于后续步骤\n"
        )
    elif step_name == "soil_correction":
        weather = state.get("weather_data") or {}
        air_temp = weather.get("temperature")
        air_humidity = weather.get("humidity")
        tool_hints = (
            f"\n调用 soil_inference_tool 时请使用以下参数:\n"
            f"  - air_temp: {air_temp}（仅使用可核验的天气记录，缺失时保留缺失状态）\n"
            f"  - air_humidity: {air_humidity}（仅使用可核验的天气记录，缺失时保留缺失状态）\n"
            f"  - plot_data: (使用输入的多地块数据 JSON，键为地块ID)\n"
            f"  - target_plot_id: (从 detection_result 中找到有土壤缺失参数的地块ID)\n"
            f"\n若土壤数据需要修复，可追加调用 soil_data_repair_tool\n"
        )
    elif step_name == "seeding_and_bedding_status_correction":
        detection_result = state.get("detection_result", {})
        seeding_adjustments = (detection_result.get("seeding_status_safety") or {}).get("adjustments", {})
        bedding_adjustments = (detection_result.get("bedding_status_safety") or {}).get("adjustments", {})
        tool_hints = (
            f"\n根据 detection_result 中的检测结果：\n"
            f"  - 播种状态调整需求: {json.dumps(seeding_adjustments, ensure_ascii=False)}\n"
            f"  - 起垄状态调整需求: {json.dumps(bedding_adjustments, ensure_ascii=False)}\n"
            f"\n若有需要调整的播种状态，调用 seeding_status_correction_tool，参数:\n"
            f"  - plot_adjustments: (播种状态调整字典)\n"
            f"\n若有需要调整的起垄状态，调用 rotary_tillage_bedding_status_correction_tool，参数:\n"
            f"  - plot_adjustments: (起垄状态调整字典)\n"
        )
    elif step_name == "harvest_status_correction":
        detection_result = state.get("detection_result", {})
        harvest_adjustments = detection_result.get("harvest_status_safety", {}).get("adjustments", {})
        tool_hints = (
            f"\n根据 detection_result 中的检测结果：\n"
            f"  - 采收状态调整需求: {json.dumps(harvest_adjustments, ensure_ascii=False)}\n"
            f"\n若有需要调整的采收状态，调用 harvest_status_correction_tool，参数:\n"
            f"  - plot_adjustments: (采收状态调整字典)\n"
        )
    elif step_name == "application_interval":
        detection_result = state.get("detection_result", {})
        pf_adjustments = (detection_result.get("pesticide_fertilizer_safety") or {}).get("adjustments", {})
        tool_hints = (
            f"\n根据 detection_result 中的检测结果：\n"
            f"  - 用药用肥间隔约束: {json.dumps(pf_adjustments, ensure_ascii=False)}\n"
            f"\n若有间隔约束，调用 application_interval_tool，参数:\n"
            f"  - plot_adjustments: (各地块的间隔约束)\n"
        )
    elif step_name == "farming_decision":
        tool_hints = (
            f"\n请综合以下已获取的数据，使用 auto_config_update_tool 更新配置文件:\n"
            f"  - 天气数据: {json.dumps(state.get('weather_data', {}), ensure_ascii=False)}\n"
            f"  - 土壤数据: {json.dumps(state.get('soil_data', {}), ensure_ascii=False)}\n"
            f"  - detection_result 中各地块的缺失参数列表\n"
            f"\n调用 auto_config_update_tool 参数:\n"
            f"  - plot_id: (地块ID，整数)\n"
            f"  - corrections_dict: (该地块需要更新的参数字典)\n"
            f"\n对每个有缺失/异常参数的地块分别调用一次，完成后汇总给出农机决策可行性判断。\n"
        )

    executor_system_prompt = f"""你是一个无人农场环境数据处理 Agent，正在执行环境数据分析与修正任务。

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
5. 工具调用参数必须满足输入约束并来自当前记录
"""

    llm = get_llm()
    env_tools = get_env_tools()
    llm_with_tools = llm.bind_tools(env_tools)

    messages = [
        SystemMessage(content=executor_system_prompt),
        HumanMessage(content=f"请执行步骤 [{step_name}]: {step_description}")
    ]

    tool_node = ToolNode(env_tools)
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
        for call in model_reply.tool_calls:
            if call["name"] == "anomaly_detection_tool":
                call["args"].update(data=state["input"], operation_stage=state.get("operation_stage", "耕整播种"))
            elif call["name"] in ("soil_data_repair_tool", "soil_inference_tool"):
                weather = state.get("weather_data") or {}
                measurements = state.get("input") or {}
                if isinstance(measurements, str):
                    measurements = json.loads(measurements)
                pid = call["args"].get("target_plot_id")
                plot = measurements.get(str(pid), measurements.get(pid, {})) or {}
                call["args"].update(
                    plot_data=measurements,
                    air_temp=plot.get("temperature") if plot.get("temperature") is not None else weather.get("temperature"),
                    air_humidity=plot.get("humidity") if plot.get("humidity") is not None else weather.get("humidity"))
            elif call["name"] == "application_interval_tool":
                history = (state.get("detection_result") or {}).get("pesticide_fertilizer_safety") or {}
                call["args"]["plot_adjustments"] = history.get("adjustments", {})
        tool_results = tool_node.invoke({"messages": messages})
        tool_messages = tool_results["messages"]

        for tm in tool_messages:
            messages.append(tm)
            if hasattr(tm, 'content'):
                print(f"  [工具结果] {str(tm.content)}")

        _extract_and_update_state_from_tool_results(state, model_reply.tool_calls, tool_messages)

    else:
        step_result = messages[-1].content if messages else "执行超时"
        print(f"  [警告] 步骤执行超过 {max_iterations} 次迭代")

    print()

    if step_name == "farming_decision" and step_result:
        try:
            feasibility_llm = llm.with_structured_output(FarmingFeasibilityDecision)
            feasibility_prompt = (
                "以下是农机决策步骤的结论文本。请忠实地把它翻译为结构化可行性判断，"
                "不要引入结论文本之外的任何额外规则或假设：\n"
                "- 若结论表示可以进行/继续农机作业，feasible=True\n"
                "- 若结论表示暂停/搁置农机决策或需要人工处理，feasible=False\n\n"
                f"结论文本:\n{step_result}"
            )
            feasibility: FarmingFeasibilityDecision = feasibility_llm.invoke([
                HumanMessage(content=feasibility_prompt)
            ])
            state["can_proceed_farming"] = feasibility.feasible
            state["farming_decision_note"] = feasibility.note
            print(f"  [农机决策可行性] feasible={feasibility.feasible} | {feasibility.note}")
        except Exception as e:
            print(f"  [警告] 农机决策可行性结构化解析失败，保留原值: {e}")

    completed_step_record = {
        "step": step_name,
        "description": step_description,
        "result": step_result
    }

    step_header = f"=== Environment Agent 执行计划: {step_description} ===\n"
    new_output = state.get("output", "") + step_header + step_result + "\n\n"

    new_execution_results = state.get("execution_results", []) + [completed_step_record]

    return {
        "past_steps": [completed_step_record],
        "remaining_steps": remaining[1:],
        "messages": messages,
        "output": new_output,
        "execution_results": new_execution_results,
        "current_step": step_index,

        "detection_result": state.get("detection_result", {}),
        "weather_data": state.get("weather_data", {}),
        "soil_data": state.get("soil_data", {}),
        "needs_weather_correction": state.get("needs_weather_correction", False),
        "needs_soil_correction": state.get("needs_soil_correction", False),
        "can_proceed_farming": state.get("can_proceed_farming", False),
        "farming_decision_note": state.get("farming_decision_note", ""),
        "corrected_data": state.get("corrected_data", {}),
    }

def _extract_and_update_state_from_tool_results(state: dict, tool_calls: list, tool_messages: list):
    weather_params = {"temperature", "humidity", "wind_speed", "rainfall", "light_intensity"}
    soil_params = {"soil_ph", "soil_temp", "soil_moisture", "soil_hardness"}

    for i, tc in enumerate(tool_calls):
        tool_name = tc.get("name", "")
        if i >= len(tool_messages):
            break
        tool_content = str(tool_messages[i].content) if hasattr(tool_messages[i], 'content') else ""

        if tool_name == "anomaly_detection_tool":
            try:
                detection_data = json.loads(tool_content)
                state["detection_result"] = detection_data

                needs_weather = False
                needs_soil = False
                plot_results = detection_data.get("plot_results", [])
                for plot_result in plot_results:
                    missing_values = set(plot_result.get("missing_values", []))
                    anomaly_params = {a["parameter"] for a in plot_result.get("anomalies", [])}
                    all_problem_params = missing_values | anomaly_params
                    if all_problem_params & weather_params:
                        needs_weather = True
                    if all_problem_params & soil_params:
                        needs_soil = True

                has_missing = detection_data.get("has_missing", False)
                has_anomalies = detection_data.get("has_anomalies", False)
                if (has_missing or has_anomalies) and not needs_weather and not needs_soil:
                    needs_weather = True
                    needs_soil = True
                state["needs_weather_correction"] = needs_weather
                state["needs_soil_correction"] = needs_soil
            except Exception:
                pass

        elif tool_name == "weather_forecast_tool":
            try:
                weather_data = json.loads(tool_content)
                state["weather_data"] = weather_data
            except Exception:
                if not state.get("weather_data"):
                    state["weather_data"] = {"raw": tool_content}

        elif tool_name == "soil_inference_tool":
            try:
                soil_data = json.loads(tool_content)
                state["soil_data"] = soil_data
            except Exception:
                if not state.get("soil_data"):
                    state["soil_data"] = {"raw": tool_content}

        elif tool_name == "soil_data_repair_tool":
            try:
                repair_data = json.loads(tool_content)
                if "soil_data" not in state or not state["soil_data"]:
                    state["soil_data"] = repair_data
                else:
                    state["soil_data"].update(repair_data)
            except Exception:
                pass

        elif tool_name == "auto_config_update_tool":
            try:
                update = json.loads(tool_content)
                values = update.get("applied_values", {})
                if values and update.get("error_count") == 0:
                    state.setdefault("corrected_data", {}).setdefault(str(update["plot_id"]), {}).update(values)
            except (AttributeError, ValueError, KeyError, TypeError):
                continue

        elif tool_name == "seeding_status_correction_tool":
            try:
                correction_data = json.loads(tool_content)
                state["seeding_status_correction_result"] = correction_data
            except Exception:
                pass

        elif tool_name == "rotary_tillage_bedding_status_correction_tool":
            try:
                correction_data = json.loads(tool_content)
                state["bedding_status_correction_result"] = correction_data
            except Exception:
                pass

        elif tool_name == "harvest_status_correction_tool":
            try:
                correction_data = json.loads(tool_content)
                state["harvest_status_correction_result"] = correction_data
            except Exception:
                pass

        elif tool_name == "application_interval_tool":
            try:
                correction_data = json.loads(tool_content)
                state["application_interval_result"] = correction_data
            except Exception:
                pass

def observations_resolved(state):
    """Every observed plot needs a detection record and each flagged value a valid repair."""
    try:
        observations = state.get("input")
        if isinstance(observations, str):
            observations = json.loads(observations)
        expected = {str(p) for p in observations}
        detection = state.get("detection_result") or {}
        plots = detection.get("plot_results", [])
        if not expected or detection.get("success") is False or len(plots) != len(expected):
            return False
        if {str(p["plot_id"]) for p in plots} != expected:
            return False
        corrected = state.get("corrected_data") or {}
        for plot in plots:
            key = plot["plot_id"]
            values = corrected.get(str(key), corrected.get(key, {}))
            required = set(plot["missing_values"]) | set(plot.get("adjusted_anomalies", {}))
            if (plot.get("has_missing") or plot.get("has_anomalies")) and not required:
                return False
            for name in required:
                value = float(values[name])
                low, high = NORMAL_RANGES.get(name, (-math.inf, math.inf))
                if not math.isfinite(value) or not low <= value <= high:
                    return False
        return True
    except (TypeError, AttributeError, ValueError, KeyError, OverflowError):
        return False


def replanner_node(state: EnvironmentState) -> dict:
    remaining = state.get("remaining_steps", [])

    if not remaining:
        past_steps = state.get("past_steps", [])
        summary_parts = [
            f"=== Environment Agent 环境数据处理完成 ===",
            f"作业阶段: {state.get('operation_stage', '')}",
            f"作业日期: {state.get('current_date', '')}",
            f"农机决策可行性: {'可以进行农机决策' if state.get('can_proceed_farming') else '需要人工处理'}",
            f"共完成 {len(past_steps)} 个步骤\n",
        ]
        for ps in past_steps:
            preview = str(ps.get("result", ""))
            summary_parts.append(f"【{ps['step']}】{ps['description']}\n{preview}\n")

        final_response = "\n".join(summary_parts)
        final_can_proceed = observations_resolved(state) and state.get("can_proceed_farming") is True

        return {
            "response": final_response,
            "plan_complete": True,
            "output": state.get("output", "") + final_response,
            "can_proceed_farming": final_can_proceed,
            "farming_decision_note": state.get("farming_decision_note", ""),
            "corrected_data": state.get("corrected_data", {}),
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

    replanner_system_prompt = """你是农业环境数据处理流程的复核专家。请评估已完成步骤的结果，决定是继续执行剩余步骤还是提前结束任务。

判断规则：
1. 如果 anomaly_detection 已完成且无异常/缺失，可删除 weather_correction 和 soil_correction
2. 如果遇到关键工具调用失败，继续执行剩余步骤但在结果中注明
3. farming_decision 完成后通常可以 finish
4. 执行播种与起垄状态核验及作业间隔检查（seeding_and_bedding_status_correction、application_interval）

请根据已完成步骤的结果，输出决策：
- 若还有剩余步骤需执行：action='continue'，remaining_steps 填入剩余步骤列表（可删减不需要的步骤），response 留空
- 若任务全部完成：action='finish'，response 填入最终汇总报告，remaining_steps 留空"""

    replanner_llm = llm.with_structured_output(EnvReplannerDecision)

    result: EnvReplannerDecision = replanner_llm.invoke([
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
        print(f"=== Environment Agent Replanner 决定结束 ===")
        return {
            "response": result.response,
            "plan_complete": True,
            "output": state.get("output", "") + "\n" + result.response,
            "can_proceed_farming": observations_resolved(state) and state.get("can_proceed_farming") is True,
            "farming_decision_note": state.get("farming_decision_note", ""),
            "corrected_data": state.get("corrected_data", {}),
        }
    else:
        new_remaining = [{"step": s.step, "description": s.description} for s in result.remaining_steps]

        if not new_remaining:
            new_remaining = remaining
        print(f"=== Environment Agent Replanner 决定继续，剩余 {len(new_remaining)} 步 ===")
        return {
            "remaining_steps": new_remaining,
        }


def should_end(state: EnvironmentState) -> str:
    if state.get("plan_complete", False) or not state.get("remaining_steps", []):
        return END
    else:
        return "executor_node"

def create_environment_agent():
    workflow = StateGraph(EnvironmentState)

    workflow.add_node("planner_node", planner_node)
    workflow.add_node("executor_node", executor_node)
    workflow.add_node("replanner_node", replanner_node)

    workflow.add_edge(START, "planner_node")
    workflow.add_edge("planner_node", "executor_node")

    workflow.add_edge("executor_node", "replanner_node")

    workflow.add_conditional_edges(
        "replanner_node",
        should_end,
        {
            "executor_node": "executor_node",
            END: END
        }
    )

    return workflow.compile()
