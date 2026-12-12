import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _load_dotenv():
    env_path = PROJECT_ROOT / ".env"
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)

def _getenv(name, default=""):
    return os.getenv(name, default)

def _getenv_int(name, default):
    value = os.getenv(name)
    if value in (None, ""):
        return default
    return int(value)

def _getenv_float(name, default):
    value = os.getenv(name)
    if value in (None, ""):
        return default
    return float(value)

_load_dotenv()


DEFAULT_CITY = _getenv("DEFAULT_CITY", "")
DEFAULT_CROP_TYPE = _getenv("DEFAULT_CROP_TYPE", "白萝卜")

LLM_MODEL = _getenv("LLM_MODEL", "deepseek-chat")
LLM_API_KEY = _getenv("LLM_API_KEY")
LLM_TEMPERATURE = _getenv_float("LLM_TEMPERATURE", 0)
LLM_TOP_P = _getenv_float("LLM_TOP_P", 1)
LLM_MAX_TOKENS = _getenv_int("LLM_MAX_TOKENS", 4096)

HF_TOKEN = _getenv("HF_TOKEN")
WEATHER_FORECAST_CONFIG = {
    "api_url": _getenv("WEATHER_FORECAST_API_URL", "http://apis.juhe.cn/simpleWeather/query"),
    "api_key": _getenv("WEATHER_FORECAST_API_KEY"),
    "default_city": DEFAULT_CITY,
}

WEATHER_WARNING_CONFIG = {
    "api_url": _getenv("WEATHER_WARNING_API_URL", "http://apis.juhe.cn/fapig/alarm/queryV2"),
    "api_key": _getenv("WEATHER_WARNING_API_KEY"),
    "default_city": DEFAULT_CITY,
    "province_code": _getenv("WEATHER_WARNING_PROVINCE_CODE", ""),
    "city_code": _getenv("WEATHER_WARNING_CITY_CODE", ""),
}

SEARCH_CONFIG = {
    "api_url": _getenv("SEARCH_API_URL"),
    "api_key": _getenv("SEARCH_API_KEY"),
    "default_count": _getenv_int("SEARCH_DEFAULT_COUNT", 10),
    "default_freshness": _getenv("SEARCH_DEFAULT_FRESHNESS", "noLimit"),
}

DB_CONFIG = {
    "host": _getenv("DB_HOST", "localhost"),
    "user": _getenv("DB_USER", "root"),
    "password": _getenv("DB_PASSWORD"),
    "database": _getenv("DB_NAME", "farming_logs"),
    "port": _getenv_int("DB_PORT", 3306),
    "charset": _getenv("DB_CHARSET", "utf8mb4"),
}


def get_llm():
    from langchain_deepseek import ChatDeepSeek
    return ChatDeepSeek(
        model=LLM_MODEL,
        api_key=LLM_API_KEY,
        temperature=LLM_TEMPERATURE,
        top_p=LLM_TOP_P,
        max_tokens=LLM_MAX_TOKENS,
        extra_body={"thinking": {"type": "disabled"}},
        **({"base_url": os.environ["LLM_BASE_URL"]} if os.getenv("LLM_BASE_URL") else {}),
    )

def get_db_config():
    return {
        "host":     _getenv("DB_HOST", "localhost"),
        "user":     _getenv("DB_USER", "root"),
        "password": _getenv("DB_PASSWORD"),
        "database": _getenv("DB_NAME", "farming_logs"),
        "port":     _getenv_int("DB_PORT", 3306),
        "charset":  _getenv("DB_CHARSET", "utf8mb4"),
    }

def get_weather_forecast_config():
    return WEATHER_FORECAST_CONFIG.copy()

def get_weather_warning_config():
    return WEATHER_WARNING_CONFIG.copy()

def get_search_config():
    return SEARCH_CONFIG.copy()

def get_crop_type():
    return DEFAULT_CROP_TYPE

def get_hf_token():
    return HF_TOKEN
