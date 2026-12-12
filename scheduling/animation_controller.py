from PyQt5.QtCore import QObject, QTimer, pyqtSignal
from typing import List, Tuple, Dict, Callable
from enum import Enum


class PlayState(Enum):
    STOPPED = 0
    PLAYING = 1
    PAUSED = 2

class AnimationController(QObject):
    time_updated = pyqtSignal(float)
    event_triggered = pyqtSignal(float, str, dict)
    state_changed = pyqtSignal(PlayState)
    speed_changed = pyqtSignal(float)
    completed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)

        self.current_time = 0.0
        self.total_duration = 0.0
        self.time_step = 0.01

        self.play_state = PlayState.STOPPED
        self.speed_multiplier = 60.0

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._on_timer_tick)
        self.timer_interval = 100

        self.events = []
        self.triggered_events = set()

    def set_events(self, events: List[Tuple[float, str, Dict]]):
        self.events = sorted(events, key=lambda x: x[0])
        self.triggered_events.clear()

        if self.events:
            self.total_duration = max(event[0] for event in self.events)
        else:
            self.total_duration = 0.0

    def add_event(self, event_time: float, event_type: str, event_data: dict):
        event = (event_time, event_type, event_data)
        self.events.append(event)
        self.events.sort(key=lambda x: x[0])

        if event_time > self.total_duration:
            self.total_duration = event_time

    def add_events(self, events: List[Tuple[float, str, Dict]]):
        self.events.extend(events)
        self.events.sort(key=lambda x: x[0])

        if events:
            max_event_time = max(event[0] for event in events)
            if max_event_time > self.total_duration:
                self.total_duration = max_event_time

    def set_speed(self, multiplier: float):
        self.speed_multiplier = multiplier
        self.speed_changed.emit(multiplier)

    def play(self):
        if self.play_state == PlayState.PLAYING:
            return

        self.play_state = PlayState.PLAYING
        self.timer.start(self.timer_interval)
        self.state_changed.emit(self.play_state)

    def pause(self):
        if self.play_state != PlayState.PLAYING:
            return

        self.play_state = PlayState.PAUSED
        self.timer.stop()
        self.state_changed.emit(self.play_state)

    def stop(self):
        self.play_state = PlayState.STOPPED
        self.timer.stop()
        self.current_time = 0.0
        self.triggered_events.clear()
        self.state_changed.emit(self.play_state)
        self.time_updated.emit(self.current_time)

    def seek(self, time: float):
        was_playing = self.play_state == PlayState.PLAYING
        if was_playing:
            self.pause()

        self.current_time = max(0.0, min(time, self.total_duration))

        self.triggered_events.clear()
        for i, (event_time, event_type, event_data) in enumerate(self.events):
            if event_time <= self.current_time:
                self.triggered_events.add(i)
                self.event_triggered.emit(event_time, event_type, event_data)

        self.time_updated.emit(self.current_time)

        if was_playing:
            self.play()

    def _on_timer_tick(self):
        delta_time = (self.timer_interval / 1000.0) * self.speed_multiplier / 3600.0

        self.current_time += delta_time

        self._trigger_events()

        self.time_updated.emit(self.current_time)

    def _trigger_events(self):
        for i, (event_time, event_type, event_data) in enumerate(self.events):
            if event_time <= self.current_time and i not in self.triggered_events:
                self.triggered_events.add(i)
                self.event_triggered.emit(event_time, event_type, event_data)

    def get_progress(self) -> float:
        if self.total_duration == 0:
            return 0.0
        return self.current_time / self.total_duration

    def is_playing(self) -> bool:
        return self.play_state == PlayState.PLAYING

    def is_paused(self) -> bool:
        return self.play_state == PlayState.PAUSED

    def is_stopped(self) -> bool:
        return self.play_state == PlayState.STOPPED

    def get_current_time(self) -> float:
        return self.current_time

    def get_total_duration(self) -> float:
        return self.total_duration

    def format_time(self, time_hours: float) -> str:
        hours = int(time_hours)
        minutes = int((time_hours - hours) * 60)
        seconds = int(((time_hours - hours) * 60 - minutes) * 60)

        if hours > 0:
            return f"{hours}小时{minutes}分钟"
        elif minutes > 0:
            return f"{minutes}分钟{seconds}秒"
        else:
            return f"{seconds}秒"

    def trigger_completion(self):
        if self.play_state != PlayState.STOPPED:
            self.pause()
        self.completed.emit()
        print(f"[INFO] 动画控制器手动触发完成信号")
