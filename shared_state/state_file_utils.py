import json
import os
import time
from typing import Any, Dict


def read_json_dict(file_path: str) -> Dict[str, Any]:
    if not os.path.exists(file_path):
        return {}

    try:
        if os.path.getsize(file_path) == 0:
            return {}

        with open(file_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}

    return data if isinstance(data, dict) else {}


def write_json_dict(file_path: str, data: Dict[str, Any]) -> None:
    directory = os.path.dirname(os.path.abspath(file_path))
    if directory:
        os.makedirs(directory, exist_ok=True)

    temp_file = f"{file_path}.{os.getpid()}.{time.time_ns()}.tmp"

    try:
        with open(temp_file, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())

        os.replace(temp_file, file_path)
    except Exception:
        try:
            if os.path.exists(temp_file):
                os.remove(temp_file)
        except OSError:
            pass
        raise
