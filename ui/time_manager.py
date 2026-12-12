import os
import time
from datetime import datetime, timedelta
from typing import Literal
from shared_state.state_file_utils import read_json_dict, write_json_dict


class TimeManager:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(TimeManager, cls).__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return

        self._initialized = True
        self.time_mode: Literal["system", "planning"] = "system"
        self.planning_base_time: datetime = datetime.now()
        self.planning_start_timestamp: float = time.time()

        self.load_config()

    def get_current_time(self) -> datetime:
        if self.time_mode == "system":
            return datetime.now()
        else:
            elapsed_time = time.time() - self.planning_start_timestamp
            return self.planning_base_time + timedelta(seconds=elapsed_time)

    def set_time_mode(self, mode: Literal["system", "planning"]):
        self.time_mode = mode
        self.save_config()

    def set_planning_time(self, planning_time: datetime):
        self.time_mode = "planning"
        self.planning_base_time = planning_time
        self.planning_start_timestamp = time.time()
        self.save_config()

    def get_time_mode(self) -> Literal["system", "planning"]:
        return self.time_mode

    def get_config_file_path(self) -> str:
        project_root = os.path.dirname(os.path.dirname(__file__))
        return os.path.join(project_root, "Agents", "master_agent_state.json")

    def load_config(self):
        config_file = self.get_config_file_path()

        try:
            config = read_json_dict(config_file)
            if not config:
                return

            self.time_mode = 'planning' if config.get('time_mode') == 'planning' else 'system'

            planning_base_time_str = config.get('planning_base_time', None)
            if planning_base_time_str:
                self.planning_base_time = datetime.fromisoformat(planning_base_time_str)

            planning_start_timestamp = config.get('planning_start_timestamp', None)
            if planning_start_timestamp is not None:
                self.planning_start_timestamp = planning_start_timestamp

        except Exception as e:
            print(f"加载时间配置失败: {e}")

    def save_config(self):
        config_file = self.get_config_file_path()

        config = read_json_dict(config_file)

        config['time_mode'] = self.time_mode
        config['planning_base_time'] = self.planning_base_time.isoformat()
        config['planning_start_timestamp'] = self.planning_start_timestamp

        try:
            write_json_dict(config_file, config)
        except Exception as e:
            print(f"保存时间配置失败: {e}")

time_manager = TimeManager()
