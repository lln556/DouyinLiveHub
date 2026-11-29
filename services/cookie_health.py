"""
Cookie 健康检测服务
主动探测抖音登录态是否有效，结合被动信号（有弹幕但长时间无礼物）
判断 Cookie 是否失活。状态切换写入 system_events 全局事件。
"""
import threading
import time
from dataclasses import dataclass
from typing import Optional

import requests

import config
from models.database import get_china_now
from utils.logger import get_logger

logger = get_logger("cookie_health")

# 登录态自检接口（判定字段以 scripts/check_cookie.sh 实测为准）
PROBE_URL = 'https://live.douyin.com/webcast/user/me/?aid=6383&device_platform=web'

# tick 调度间隔(秒)：每次 tick 评估被动信号 + 判断是否到达定时探测时间
COOKIE_HEALTH_TICK_INTERVAL = 300
# 被动信号触发探测的最小间隔(秒)
PASSIVE_PROBE_MIN_INTERVAL = 900


@dataclass
class CookieProbeResult:
    """单次探测结果。outcome: alive(登录态有效) / dead(明确未登录) / inconclusive(无法判定)"""
    outcome: str
    detail: str
    account_id: Optional[str] = None


def probe_douyin_cookie(
    cookie: str,
    proxies: Optional[dict] = None,
    user_agent: Optional[str] = None,
) -> CookieProbeResult:
    """
    用给定 Cookie 请求抖音登录态自检接口，判定登录态是否有效。
    网络错误、5xx、响应不可解析 → inconclusive（不可作为失活证据）。
    """
    headers = {
        'User-Agent': (user_agent or '').strip() or config.WS_USER_AGENT,
        'Referer': 'https://live.douyin.com/',
        'Cookie': cookie,
    }
    try:
        resp = requests.get(PROBE_URL, headers=headers, proxies=proxies, timeout=(5, 15))
    except requests.RequestException as e:
        return CookieProbeResult('inconclusive', f'网络请求失败: {e}')

    if resp.status_code != 200:
        return CookieProbeResult('inconclusive', f'HTTP {resp.status_code}')

    try:
        payload = resp.json()
    except ValueError:
        return CookieProbeResult('inconclusive', '响应不是有效 JSON')

    if not isinstance(payload, dict) or 'status_code' not in payload:
        return CookieProbeResult('inconclusive', '响应缺少登录态判定字段')

    status_code = payload.get('status_code')
    user = payload.get('data') or {}
    if not isinstance(user, dict):
        return CookieProbeResult('inconclusive', '响应用户信息格式异常')
    user_id = str(user.get('id_str') or '')
    if status_code == 0 and user_id not in ('', '0'):
        return CookieProbeResult('alive', f'登录用户 id={user_id}', account_id=user_id)
    # 20003 已经由自检接口实测确认为未登录；8 保留既有判定兼容。
    if status_code in (0, 8, 20003):
        return CookieProbeResult('dead', f'未检测到登录态 (status_code={status_code})')
    return CookieProbeResult('inconclusive', f'无法判定登录态 (status_code={status_code})')


class CookieHealthService:
    """
    Cookie 健康状态机（内存态，重启后回到初始状态由首次探测刷新）。
    支持传统单 Cookie 与多 Cookie 池（CookiePoolService）两种模式。
    状态: unconfigured / unknown / healthy / suspect / dead
    """

    def __init__(self, room_manager, data_service, cookie_pool=None):
        self.room_manager = room_manager
        self.data_service = data_service
        self.cookie_pool = cookie_pool
        self._lock = threading.RLock()
        self._probe_lock = threading.Lock()  # 串行探测，避免并发结果打乱防抖计数
        has_cookie = bool(config.DOUYIN_COOKIE) or bool(cookie_pool and cookie_pool.has_enabled_entries())
        self.status = 'unknown' if has_cookie else 'unconfigured'
        self.last_check_time = None
        self.last_ok_time = None
        self.last_error = None
        self.last_trigger = None
        self.fail_count = 0
        self._last_probe_at = None  # time.time()，tick 调度与被动信号限流用
        self._recovery_pending = False

    def _use_pool(self) -> bool:
        return self.cookie_pool is not None and self.cookie_pool.has_entries()

    def snapshot(self) -> dict:
        """当前健康状态快照（API 返回值）。"""
        with self._lock:
            snap = {
                'status': self.status,
                'last_check_time': self.last_check_time,
                'last_ok_time': self.last_ok_time,
                'last_error': self.last_error,
                'trigger': self.last_trigger,
            }
        if self._use_pool():
            pool_summary = self.cookie_pool.summary()
            snap['pool'] = {
                'strategy': pool_summary['strategy'],
                'total_count': pool_summary['total_count'],
                'enabled_count': pool_summary['enabled_count'],
                'healthy_count': pool_summary['healthy_count'],
                'suspect_count': pool_summary['suspect_count'],
                'dead_count': pool_summary['dead_count'],
                'cooling_count': pool_summary['cooling_count'],
            }
        return snap

    def sync_from_pool(self, trigger: str = 'pool_updated') -> dict:
        """根据多 Cookie 池当前聚合状态刷新全局健康状态，不发网络请求。"""
        if not self._use_pool():
            with self._lock:
                if not config.DOUYIN_COOKIE:
                    self._set_unconfigured()
                elif self.status == 'unconfigured':
                    self.status = 'unknown'
            return self.snapshot()

        summary = self.cookie_pool.summary()
        agg = summary['aggregate_status']
        now_str = get_china_now().strftime('%Y-%m-%d %H:%M:%S')
        with self._lock:
            self.last_trigger = trigger
            if agg == 'unconfigured':
                self._set_unconfigured()
            elif agg == 'healthy':
                self.fail_count = 0
                self.last_error = None
                if any(e.get('last_ok_time') for e in summary['entries']):
                    self.last_ok_time = max(
                        (e['last_ok_time'] for e in summary['entries'] if e.get('last_ok_time')),
                        default=self.last_ok_time or now_str,
                    )
                self._transition('healthy', trigger, f"可用 {summary['healthy_count']}/{summary['enabled_count']}")
            elif agg == 'dead':
                last_err = next((e['last_error'] for e in summary['entries'] if e.get('last_error')), '池内可用 Cookie 均已失活')
                self.last_error = last_err
                self._transition('dead', trigger, last_err)
            elif agg == 'suspect':
                last_err = next((e['last_error'] for e in summary['entries'] if e.get('last_error')), None)
                self.last_error = last_err
                self._transition('suspect', trigger, last_err or 'Cookie 状态待确认')
            else:
                self.status = 'unknown'
        return self.snapshot()

    def _apply_pool_failover(self, newly_dead_ids: list) -> int:
        """当池内某个 Cookie 刚失活且开启自动切换时，将该 Cookie 绑定的房间切至其它可用 Cookie。"""
        if not newly_dead_ids or not self.cookie_pool or not self.cookie_pool.auto_failover:
            return 0
        rotator = getattr(self.room_manager, 'rotate_cookie_for_rooms', None)
        if not callable(rotator):
            return 0
        rotated_total = 0
        for dead_id in newly_dead_ids:
            try:
                rotated = rotator(dead_cookie_id=dead_id, reconnect_active=True)
                rotated_total += rotated
                if rotated > 0:
                    self.data_service.log_system_event(
                        None,
                        'cookie_failover',
                        message=f'Cookie({dead_id}) 失活，已自动切换 {rotated} 个监控房间到备用 Cookie',
                    )
            except Exception as exc:
                logger.error(f'Cookie({dead_id}) 自动故障切换失败: {exc}')
        return rotated_total

    def probe_pool_entry(self, cookie_id: str, trigger: str = 'manual', skip_debounce: bool = True) -> Optional[dict]:
        """探测多 Cookie 池中的单个条目，并在失活时触发自动故障切换。"""
        if not self.cookie_pool:
            return None
        with self._probe_lock:
            result = self.cookie_pool.probe_entry(cookie_id, trigger=trigger, skip_debounce=skip_debounce)
            if result is None:
                return None
            with self._lock:
                self._last_probe_at = time.time()
                self.last_check_time = get_china_now().strftime('%Y-%m-%d %H:%M:%S')
            rotated = 0
            if result.get('transitioned_to_dead'):
                rotated = self._apply_pool_failover([cookie_id])
            config.DOUYIN_COOKIE = self.cookie_pool.primary_cookie()
            health = self.sync_from_pool(trigger=trigger)
            return {
                'entry': result['entry'],
                'outcome': result['outcome'],
                'detail': result['detail'],
                'rotated_rooms': rotated,
                'health': health,
            }

    def run_probe(self, trigger: str, skip_debounce: bool = False) -> dict:
        """
        执行一次主动探测并推进状态机。
        :param trigger: scheduled / passive / manual / cookie_updated
        :param skip_debounce: True 时单次明确未登录即判 dead（人工确认场景）
        """
        if self._use_pool():
            with self._probe_lock:
                with self._lock:
                    if not self.cookie_pool.has_enabled_entries():
                        self._set_unconfigured()
                        return self.snapshot()
                    self._last_probe_at = time.time()
                batch = self.cookie_pool.probe_all(trigger=trigger, skip_debounce=skip_debounce)
                now_str = get_china_now().strftime('%Y-%m-%d %H:%M:%S')
                with self._lock:
                    self.last_check_time = now_str
                if batch['newly_dead_ids']:
                    self._apply_pool_failover(batch['newly_dead_ids'])
                config.DOUYIN_COOKIE = self.cookie_pool.primary_cookie()
                return self.sync_from_pool(trigger=trigger)

        with self._probe_lock:
            with self._lock:
                cookie = config.DOUYIN_COOKIE
                if not cookie:
                    self._set_unconfigured()
                    return self.snapshot()
                self._last_probe_at = time.time()
            # 状态锁不跨越阻塞网络 I/O，snapshot 和 tick 仍然可以及时返回。
            result = probe_douyin_cookie(cookie, config.get_proxy_config())
            now_str = get_china_now().strftime('%Y-%m-%d %H:%M:%S')
            logger.info(f"Cookie 探测完成: trigger={trigger}, outcome={result.outcome}, detail={result.detail}")
            with self._lock:
                if cookie != config.DOUYIN_COOKIE:
                    if not config.DOUYIN_COOKIE:
                        self._set_unconfigured()
                    return self.snapshot()
                self.last_check_time = now_str
                self.last_trigger = trigger
                if result.outcome == 'alive':
                    self.fail_count = 0
                    self.last_error = None
                    self.last_ok_time = now_str
                    self._transition('healthy', trigger, result.detail)
                elif result.outcome == 'dead':
                    self.fail_count += 1
                    self.last_error = result.detail
                    if skip_debounce or self.fail_count >= 2:
                        self._transition('dead', trigger, result.detail)
                    else:
                        self._transition('suspect', trigger, result.detail)
                else:  # inconclusive: 不可作为失活证据，只记录错误
                    self.last_error = result.detail
                return self.snapshot()

    def _set_unconfigured(self):
        with self._lock:
            self._recovery_pending = self._recovery_pending or self.status == 'dead'
            self.status = 'unconfigured'
            self.fail_count = 0
            self.last_error = None

    def _transition(self, new_status: str, trigger: str, detail: str):
        """状态切换；跨越 dead 边界时写全局系统事件。"""
        with self._lock:
            old = self.status
            if old == new_status:
                return
            self.status = new_status
            if new_status == 'dead':
                self._recovery_pending = True
                self.data_service.log_system_event(
                    None, 'cookie_dead',
                    message=f'抖音 Cookie 已失活（触发: {trigger}）: {detail}')
                logger.warning(f"抖音 Cookie 已失活: {detail}")
            elif new_status == 'healthy' and self._recovery_pending:
                self.data_service.log_system_event(
                    None, 'cookie_recovered',
                    message=f'抖音 Cookie 已恢复（触发: {trigger}）')
                self._recovery_pending = False
                logger.info("抖音 Cookie 已恢复")

    def _passive_signal_hit(self) -> bool:
        """
        被动信号：存在"连接足够久 + 近期有弹幕 + 长时间无礼物"的房间。
        任一房间近期收到礼物则直接否决（Cookie 显然有效）。
        """
        now = time.time()
        hit = False
        with self.room_manager.lock:
            rooms = list(self.room_manager.active_rooms.values())
        for monitored_room in rooms:
            fetcher = getattr(monitored_room, 'fetcher', None)
            if fetcher is None:
                continue
            last_gift = getattr(fetcher, 'last_gift_time', None)
            if last_gift and now - last_gift <= config.COOKIE_HEALTH_GIFT_SILENCE:
                return False
            ws_open = getattr(fetcher, 'ws_open_time', None)
            last_chat = getattr(fetcher, 'last_chat_time', None)
            connected_long_enough = ws_open and now - ws_open > config.COOKIE_HEALTH_GIFT_SILENCE
            chat_active = last_chat and now - last_chat <= config.COOKIE_HEALTH_CHAT_ACTIVE
            if connected_long_enough and chat_active:
                hit = True
        return hit

    def tick(self):
        """定时入口（APScheduler 每 COOKIE_HEALTH_TICK_INTERVAL 秒调用一次）。"""
        try:
            with self._lock:
                has_cookie = (
                    self.cookie_pool.has_enabled_entries()
                    if self._use_pool()
                    else bool(config.DOUYIN_COOKIE)
                )
                if not has_cookie:
                    self._set_unconfigured()
                    return
                interval = config.COOKIE_HEALTH_CHECK_INTERVAL
                if interval <= 0:
                    return
                now = time.time()
                probe_due = (self._last_probe_at is None
                             or now - self._last_probe_at >= interval)
                passive_allowed = (self._last_probe_at is None
                                   or now - self._last_probe_at >= PASSIVE_PROBE_MIN_INTERVAL)
            if passive_allowed and self._passive_signal_hit():
                self.run_probe(trigger='passive')
            elif probe_due:
                self.run_probe(trigger='scheduled')
        except Exception as e:
            logger.error(f"Cookie 健康检查 tick 出错: {e}")


if __name__ == '__main__':
    # 手动验证入口：打印原始响应 + 判定结果，用于校准判定字段
    import sys

    if not config.DOUYIN_COOKIE:
        print('未配置 DOUYIN_COOKIE')
        sys.exit(1)
    _headers = {
        'User-Agent': config.WS_USER_AGENT,
        'Referer': 'https://live.douyin.com/',
        'Cookie': config.DOUYIN_COOKIE,
    }
    _resp = requests.get(PROBE_URL, headers=_headers, proxies=config.get_proxy_config(), timeout=(5, 15))
    print(f'HTTP {_resp.status_code}')
    print(_resp.text[:2000])
    _result = probe_douyin_cookie(config.DOUYIN_COOKIE, config.get_proxy_config())
    print(f'判定: {_result.outcome} ({_result.detail})')
