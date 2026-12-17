"""按房间历史开播时段调整探测间隔。"""
from datetime import timedelta

import config
from models.database import get_china_now
from utils import apply_jitter
from utils.logger import get_logger

logger = get_logger("live_poll")


class LivePollSchedule:
    def __init__(self, data_service, live_id: str):
        self.normal = max(1, config.MONITOR_STATUS_POLL_INTERVAL)
        self.peak = config.MONITOR_PEAK_POLL_INTERVAL
        self.starts = []
        if 0 < self.peak < self.normal:
            try:
                sessions = data_service.get_live_sessions(live_id=live_id, limit=30)
                self.starts = [s.start_time for s in sessions if s.start_time]
            except Exception:
                logger.warning(f"房间 {live_id} 读取开播历史失败，使用常规轮询")

    def _in_peak_window(self) -> bool:
        now = get_china_now()
        cutoff = now.date() - timedelta(days=14)
        days = set()
        for start in self.starts:
            if start.date() < cutoff:
                continue
            distance = abs((now.hour - start.hour) * 60 + now.minute - start.minute)
            if min(distance, 1440 - distance) <= 30:
                days.add(start.date())
        return len(days) >= 2

    def next_delay(self, consecutive_failures: int) -> int:
        if consecutive_failures in (1, 2):
            return min(self.normal, 3 if consecutive_failures == 1 else 5)
        if not consecutive_failures and self.starts and self._in_peak_window():
            return min(self.normal, apply_jitter(self.peak))
        return apply_jitter(self.normal)
