"""按周门控：让某个流程「每周只跑一次、且只在指定星期几跑」。

目前用于演习商店：每周兑换一次演习卷（商店周一刷新），当周兑换过就不再兑换。

状态存在项目根目录的 data/weekly_state.json，形如：
    {"演习商店": {"week": "2026-W43", "at": "2026-10-20T21:59:00"}}

pipeline 里这样用：
    "商店检查（演习）": {
        "recognition": {
            "type": "Custom",
            "param": {
                "custom_recognition": "weekly_pending",
                "custom_recognition_param": { "state_key": "演习商店", "weekday": 0 }
            }
        },
        "action": {
            "type": "Custom",
            "param": {
                "custom_action": "mark_weekly_done",
                "custom_action_param": { "state_key": "演习商店" }
            }
        },
        "next": ["演习_副本1"]
    }
weekday：0=周一 … 6=周日。
"""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path
from typing import Any

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from maa.custom_recognition import CustomRecognition

_AGENT_DIR = Path(__file__).resolve().parent
ROOT = (
    _AGENT_DIR.parent.parent
    if _AGENT_DIR.parent.name == "assets"
    else _AGENT_DIR.parent
)
STATE_FILE = ROOT / "data" / "weekly_state.json"
WEEKDAY_NAMES = "一二三四五六日"


def _parse_param(raw: Any) -> dict:
    """客户端传进来的 param 可能是 dict，也可能是 JSON 字符串。"""
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(str(raw))
    except json.JSONDecodeError:
        print(f"[weekly] 无法解析参数：{raw!r}")
        return {}


def _load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def week_key(day: dt.date | None = None) -> str:
    """ISO 周标识，例如 2026-W43。"""
    day = day or dt.date.today()
    iso = day.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


# 同一个判定只打一次日志：这个识别每轮轮询都会被调用，全打会刷屏
_LAST_LOG: dict[str, tuple[bool, str]] = {}


def _log_once(state_key: str, ok: bool, reason: str) -> None:
    """判定结果没变化就不再打印。"""
    if _LAST_LOG.get(state_key) == (ok, reason):
        return
    _LAST_LOG[state_key] = (ok, reason)
    print(f"[weekly] {'继续' if ok else '跳过'}：{reason}")


def week_done(state_key: str, today: dt.date | None = None) -> bool:
    """这个 state_key 本周是否已经完成过。"""
    today = today or dt.date.today()
    last = (_load_state().get(state_key) or {}).get("week")
    return last == week_key(today)


def should_run(
    state_key: str, weekday: int | None = None, today: dt.date | None = None
) -> tuple[bool, str]:
    """这一周该不该跑：只看这周有没有跑过。

    商店每周一刷新，但"兑换一次"不限星期几——周一没空、周二补上也算这一周。
    weekday 传具体 0~6 时才额外限制只在那一天跑，默认不限制。
    """
    today = today or dt.date.today()

    if weekday is not None and today.weekday() != weekday:
        return (
            False,
            f"今天是周{WEEKDAY_NAMES[today.weekday()]}，设定为只在周{WEEKDAY_NAMES[weekday]}兑换",
        )

    last = (_load_state().get(state_key) or {}).get("week")
    current = week_key(today)
    if last == current:
        return False, f"本周已兑换（{current}），跳过本次"

    return True, f"本周未兑换（{current}），开始兑换"


@AgentServer.custom_recognition("weekly_pending_after")
class WeeklyPendingAfter(CustomRecognition):
    """两个条件同时满足才命中：

    1. require_state_key 本周**已经**完成（比如"演习商店"已经兑换过）
    2. state_key 本周**还没有**完成（比如"补充演习卷"本周没补过）

    用于"某个流程跑过之后，另一个流程才允许每周触发一次"这种场景。
    """

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult:
        param = _parse_param(argv.custom_recognition_param)
        state_key = str(param.get("state_key", "default"))
        require = str(param.get("require_state_key", ""))

        log_key = f"{state_key}|{require}"
        if require and not week_done(require):
            reason = f"{require} 本周还没完成，跳过 {state_key}"
            _log_once(log_key, False, reason)
            return CustomRecognition.AnalyzeResult(box=None, detail=reason)

        ok, reason = should_run(state_key, None)
        _log_once(log_key, ok, reason)
        if not ok:
            return CustomRecognition.AnalyzeResult(box=None, detail=reason)

        return CustomRecognition.AnalyzeResult(box=(0, 0, 0, 0), detail=reason)


@AgentServer.custom_recognition("weekly_pending")
class WeeklyPending(CustomRecognition):
    """命中表示"这周还没跑，该跑了"；不命中表示这周已经跑过。"""

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult:
        param = _parse_param(argv.custom_recognition_param)
        state_key = str(param.get("state_key", "default"))
        weekday = param.get("weekday")
        weekday = int(weekday) if weekday is not None else None

        ok, reason = should_run(state_key, weekday)
        _log_once(state_key, ok, reason)

        if not ok:
            return CustomRecognition.AnalyzeResult(box=None, detail=reason)

        # box 非 None 即视为命中；这里不需要真实坐标
        return CustomRecognition.AnalyzeResult(box=(0, 0, 0, 0), detail=reason)


@AgentServer.custom_action("log_message")
class LogMessage(CustomAction):
    """把 custom_action_param.msg 打到日志里，供流水线在关键节点留痕。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        param = _parse_param(argv.custom_action_param)
        msg = str(param.get("msg", ""))
        if msg:
            print(f"[haze] {msg}")
        return True


GACHA_LOG_FILE = ROOT / "data" / "gacha_log.txt"


def _gacha_log(line: str) -> None:
    """把抽卡数据追加到 data/gacha_log.txt（客户端不转发 stdout 也能查）。"""
    try:
        GACHA_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with GACHA_LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(f"[{stamp}] {line}\n")
    except OSError:
        pass


# 抽卡计数：按 task_id 分组，任务一换自动归零
_DRAW_STATE: dict[str, object] = {"task_id": None, "count": 0, "coin": "", "first_coin": ""}

# 滑动次数（按 task_id 分组，任务一换自动归零）
_SLIDE_STATE: dict[str, object] = {"task_id": None, "counts": {}}


def _slide_counts(task_id):
    if _SLIDE_STATE["task_id"] != task_id:
        _SLIDE_STATE["task_id"] = task_id
        _SLIDE_STATE["counts"] = {}
    return _SLIDE_STATE["counts"]


def _draw_counter(task_id):
    if _DRAW_STATE["task_id"] != task_id:
        _DRAW_STATE["task_id"] = task_id
        _DRAW_STATE["count"] = 0
        _DRAW_STATE["coin"] = ""
        _DRAW_STATE["first_coin"] = ""
    return _DRAW_STATE


@AgentServer.custom_action("log_coin")
class LogCoin(CustomAction):
    """把本节点的 OCR 结果打出来（用于日志显示抽卡币数量）。

    OCR 节点自身命中后才会执行动作，所以没命中时不会刷日志。
    """

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        param = _parse_param(argv.custom_action_param)
        label = str(param.get("label", "抽卡币"))

        texts = []
        detail = argv.reco_detail
        if detail:
            for item in (getattr(detail, "all_results", None) or [])[:3]:
                text = getattr(item, "text", None)
                if text:
                    texts.append(text)

        value = " / ".join(texts) if texts else "?"
        print(f"[gacha] {label} = {value}")
        st = _draw_counter(argv.task_detail.task_id)
        st["coin"] = value
        _gacha_log(f"{label} = {value}")
        return True


@AgentServer.custom_action("count_draw")
class CountDraw(CustomAction):
    """每抽一次卡 +1，并打一行"第几次"。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        st = _draw_counter(argv.task_detail.task_id)
        if not st["first_coin"] and st["coin"]:
            st["first_coin"] = st["coin"]
        st["count"] = int(st["count"]) + 1
        print(f"[gacha] 第 {st['count']} 次抽卡")
        _gacha_log(f"第 {st['count']} 次抽卡（余额 {st['coin'] or '?'}）")
        return True


@AgentServer.custom_action("report_draw")
class ReportDraw(CustomAction):
    """任务收尾时汇总本次一共抽了多少次。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        st = _draw_counter(argv.task_detail.task_id)
        count = int(st["count"])
        coin = st["coin"] or "?"
        first = st["first_coin"] or "?"
        try:
            spent = int(first) - int(coin)
        except (TypeError, ValueError):
            spent = count
        print(f"[gacha] 本次活动共消耗抽卡币 {spent}")
        _gacha_log(f"抽卡结束：消耗 {spent}（{first} → {coin}）")
        st["count"] = 0
        st["coin"] = ""
        st["first_coin"] = ""
        return True


@AgentServer.custom_recognition("expedition_same")
class ExpeditionSame(CustomRecognition):
    """检查远征队伍是否和上次一致：一致命中（沿用再次派遣），不同失败（重新选）。"""

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult:
        param = _parse_param(argv.custom_recognition_param)
        team1 = str(param.get("team1", "")).strip()
        team2 = str(param.get("team2", "")).strip()

        path = ROOT / "data" / "expedition.json"
        last: dict = {}
        try:
            last = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            last = {}

        same = bool(team1 and team2) and last.get("team1") == team1 and last.get("team2") == team2

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"team1": team1, "team2": team2}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        if same:
            print(f"[exp] 队伍未变（{team1} + {team2}），沿用上次派遣")
            return CustomRecognition.AnalyzeResult(box=(0, 0, 0, 0), detail="same")
        print(f"[exp] 队伍已更改（{team1} + {team2}），重新选择")
        return CustomRecognition.AnalyzeResult(box=None, detail="changed")


@AgentServer.custom_recognition("slide_limit")
class SlideLimit(CustomRecognition):
    """滑动次数限制：每次调用 +1，达到上限后识别失败（触发结束）。"""

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult:
        param = _parse_param(argv.custom_recognition_param)
        key = str(param.get("key", "default"))
        limit = int(param.get("limit", 5))
        counts = _slide_counts(argv.task_detail.task_id)
        count = int(counts.get(key, 0)) + 1
        counts[key] = count
        print(f"[slide] {key} 第 {count}/{limit} 次滑动")
        if count < limit:
            return CustomRecognition.AnalyzeResult(box=(0, 0, 0, 0), detail=f"滑动 {count}")
        print(f"[slide] {key} 已达到 {limit} 次，停止查找")
        return CustomRecognition.AnalyzeResult(box=None, detail="滑动次数用尽")


@AgentServer.custom_action("mark_weekly_done")
class MarkWeeklyDone(CustomAction):
    """把"这一周已经跑过"记下来，供下次判断。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        param = _parse_param(argv.custom_action_param)
        state_key = str(param.get("state_key", "default"))

        state = _load_state()
        entry = state.setdefault(state_key, {})
        entry["week"] = week_key()
        entry["at"] = dt.datetime.now().isoformat(timespec="seconds")
        _save_state(state)

        print(f"[weekly] 已记录 {state_key} -> {entry['week']}")
        return True


# ===== 补卷（演习券）状态 =====
# 状态键固定，存最近补卷日期与"本周跳过补卷"标记：
#     {"supply_paper": {"dates": ["2026-12-13"], "skip_week": "2026-12-07"}}
# 规则：
#   - 每次补卷成功（点到演习卷补充-确认）由 mark_supply_done 记录当天日期；
#   - supply_pending 判断今天该不该补：本周已跳过 → 不补；
#     最近两个自然日都没有补卷记录 → 标记本周跳过、不补；否则该补。
SUPPLY_STATE_KEY = "supply_paper"
SUPPLY_KEEP_DAYS = 7


def _supply_entry(state: dict) -> dict:
    entry = state.setdefault(SUPPLY_STATE_KEY, {})
    entry.setdefault("dates", [])
    entry.setdefault("skip_week", "")
    return entry


@AgentServer.custom_recognition("supply_pending")
class SupplyPending(CustomRecognition):
    """命中 = 今天该补演习券；不命中 = 本周已跳过补卷。"""

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult:
        state = _load_state()
        entry = _supply_entry(state)
        today = dt.date.today()
        current_week = week_key(today)

        # 今天已经补过卷（当天晚些时候又跑演习）→ 不再补，也不标记跳过
        if today.isoformat() in set(entry.get("dates") or []):
            print(f"[supply] 今天（{today.isoformat()}）已补过卷，不再补")
            return CustomRecognition.AnalyzeResult(box=None, detail="今天已补卷")

        # 每周一刷新：新的一周重新判定，清掉上周的跳过标记，直接补一次
        if today.weekday() == 0:
            if entry.get("skip_week"):
                entry["skip_week"] = ""
                _save_state(state)
            print("[supply] 周一刷新，今天补卷")
            return CustomRecognition.AnalyzeResult(box=(0, 0, 0, 0), detail="周一刷新补卷")

        if entry.get("skip_week") == current_week:
            print(f"[supply] 本周（{current_week}）已跳过补卷，直接跑演习")
            return CustomRecognition.AnalyzeResult(box=None, detail="本周已跳过补卷")

        dates = set(entry.get("dates") or [])
        if not dates:
            print("[supply] 首次运行，今天先补卷")
            return CustomRecognition.AnalyzeResult(box=(0, 0, 0, 0), detail="首次补卷")
        yesterday = (today - dt.timedelta(days=1)).isoformat()
        before_yesterday = (today - dt.timedelta(days=2)).isoformat()
        if yesterday not in dates and before_yesterday not in dates:
            entry["skip_week"] = current_week
            _save_state(state)
            print(
                f"[supply] 连续两天（{before_yesterday}、{yesterday}）未补卷，"
                f"本周（{current_week}）跳过补卷"
            )
            return CustomRecognition.AnalyzeResult(
                box=None, detail="连续两天未补卷，本周跳过"
            )

        recent = sorted(dates)[-3:]
        print(f"[supply] 今天需要补卷（最近记录：{recent if recent else '无'}）")
        return CustomRecognition.AnalyzeResult(box=(0, 0, 0, 0), detail="今天需要补卷")


@AgentServer.custom_action("mark_supply_done")
class MarkSupplyDone(CustomAction):
    """补卷成功（点到演习卷补充-确认）后记录当天日期，并清掉本周跳过标记。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        state = _load_state()
        entry = _supply_entry(state)
        today = dt.date.today().isoformat()
        dates = entry.get("dates") or []
        if today not in dates:
            dates.append(today)
        entry["dates"] = sorted(set(dates))[-SUPPLY_KEEP_DAYS:]
        entry["skip_week"] = ""
        entry["at"] = dt.datetime.now().isoformat(timespec="seconds")
        _save_state(state)
        print(f"[supply] 已记录补卷成功：{today}")
        return True


ACTIVITY_FILE = ROOT / "data" / "activity.json"


@AgentServer.custom_recognition("activity_active")
class ActivityActive(CustomRecognition):
    """活动是否还在进行：按 data/activity.json 的 end 判断。

    命中 = 活动进行中（继续跑活动任务）；不命中 = 已结束（跳过）。
    """

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult:
        try:
            cfg = json.loads(ACTIVITY_FILE.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return CustomRecognition.AnalyzeResult(
                box=(0, 0, 0, 0), detail="未找到活动配置，按进行中处理"
            )

        end = str(cfg.get("end", "")).strip()
        if not end:
            return CustomRecognition.AnalyzeResult(
                box=(0, 0, 0, 0), detail="活动未配置结束时间，按进行中处理"
            )

        try:
            end_dt = dt.datetime.fromisoformat(end)
        except ValueError:
            return CustomRecognition.AnalyzeResult(
                box=(0, 0, 0, 0), detail=f"结束时间格式错误：{end}，按进行中处理"
            )

        now = dt.datetime.now(end_dt.tzinfo) if end_dt.tzinfo else dt.datetime.now()
        if now <= end_dt:
            return CustomRecognition.AnalyzeResult(
                box=(0, 0, 0, 0), detail=f"活动进行中，截止 {end}"
            )

        print(f"[activity] 活动已结束（{end}），跳过活动任务")
        return CustomRecognition.AnalyzeResult(box=None, detail=f"活动已结束：{end}")


# 单次任务内「这一段已经走过」的标记（内存里，不落盘；任务结束时由 daily_reset 清空）
_daily_done: set[str] = set()

_SEGMENT_NAMES = {
    "sign": "签到段",
    "friends": "好友点赞段",
    "email": "邮箱段",
    "shop": "商城段",
    "store": "演习商店段",
}


def _seg_name(segment: str) -> str:
    return _SEGMENT_NAMES.get(segment, segment)


@AgentServer.custom_recognition("daily_pending")
class DailyPending(CustomRecognition):
    """本任务内这一段还没走过 → 命中；走过 → 失败（跳过）。"""

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult:
        param = _parse_param(argv.custom_recognition_param)
        segment = str(param.get("segment", "default"))
        if segment in _daily_done:
            return CustomRecognition.AnalyzeResult(
                box=None, detail=f"本任务已走过：{segment}"
            )
        print(f"[daily] 进入 {_seg_name(segment)}")
        return CustomRecognition.AnalyzeResult(
            box=(0, 0, 0, 0), detail=f"待执行：{segment}"
        )


@AgentServer.custom_action("daily_done")
class DailyDone(CustomAction):
    """标记这一段已经走过（仅本次任务）。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        param = _parse_param(argv.custom_action_param)
        segment = str(param.get("segment", "default"))
        _daily_done.add(segment)
        print(f"[daily] {_seg_name(segment)} 已完成")
        return True


@AgentServer.custom_action("daily_reset")
class DailyReset(CustomAction):
    """清空段标记（任务结束时调用，下次任务重新开始）。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        _daily_done.clear()
        print("[daily] 已重置段标记")
        return True


# ── 每周/每月商店跑没跑过（持久化到 data/monthly_shop.json）──
_shop_state_file = ROOT / "data" / "monthly_shop.json"


def _current_period(period: str) -> str:
    now = dt.datetime.now()
    if period == "weekly":
        return week_key(now)
    return now.strftime("%Y-%m")


def _load_shop_state() -> dict:
    try:
        data = json.loads(_shop_state_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


@AgentServer.custom_recognition("shop_pending")
class ShopPending(CustomRecognition):
    """本周期（周/月）还没跑过 → 命中；跑过 → 失败跳过。"""

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult:
        param = _parse_param(argv.custom_recognition_param)
        key = str(param.get("key", "default"))
        period = str(param.get("period", "weekly"))
        done = _load_shop_state().get(key)
        current = _current_period(period)
        if done == current:
            period_text = "本周" if period == "weekly" else "本月"
            print(f"[shop] {key} 已{period_text}兑换过，无需重复，跳过")
            return CustomRecognition.AnalyzeResult(
                box=None, detail=f"{key} 本周期已跑：{done}"
            )
        return CustomRecognition.AnalyzeResult(
            box=(0, 0, 0, 0), detail=f"{key} 待跑：{current}"
        )


@AgentServer.custom_action("shop_done")
class ShopDone(CustomAction):
    """记录本周/本月已跑。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        param = _parse_param(argv.custom_action_param)
        key = str(param.get("key", "default"))
        period = str(param.get("period", "weekly"))
        state = _load_shop_state()
        state[key] = _current_period(period)
        _shop_state_file.parent.mkdir(parents=True, exist_ok=True)
        _shop_state_file.write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        period_text = "本周" if period == "weekly" else "本月"
        print(f"[shop] {key} {period_text}已兑换")
        return True


@AgentServer.custom_recognition("maintenance_time")
class MaintenanceTime(CustomRecognition):
    """非维护时段命中（正常继续）；维护时段失败（跳过）。

    维护窗口：每日 2:00-6:00；每周日 23:00 之后到周一 10:00（次日十点之后恢复）。
    """

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult:
        param = _parse_param(argv.custom_recognition_param)
        start = int(param.get("start_hour", 2))
        end = int(param.get("end_hour", 6))
        week_end = int(param.get("week_end_hour", 10))
        now = dt.datetime.now()

        in_maintenance = False
        if start <= now.hour < end:
            in_maintenance = True
        if now.weekday() == 6 and now.hour >= 23:
            in_maintenance = True
        if now.weekday() == 0 and now.hour < week_end:
            in_maintenance = True

        if in_maintenance:
            print(f"[time] 北京时间 {now:%H:%M} 在维护时段，跳过（失败）")
            return CustomRecognition.AnalyzeResult(box=None, detail="维护时段")

        print(f"[time] 北京时间 {now:%H:%M} 非维护时段，继续")
        return CustomRecognition.AnalyzeResult(box=(0, 0, 0, 0), detail="非维护时段")


@AgentServer.custom_recognition("read_energy")
class ReadEnergy(CustomRecognition):
    """读取体力并打到日志（关闭游戏前调用），总是返回命中以免中断流程。"""

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult:
        param = _parse_param(argv.custom_recognition_param)
        roi = param.get("roi") or [640, 50, 120, 40]
        try:
            result = context.run_recognition(
                "体力读数",
                argv.image,
                {
                    "体力读数": {
                        "recognition": {
                            "type": "OCR",
                            "param": {"roi": roi, "expected": ["\\d+/\\d+"]},
                        }
                    }
                },
            )
            if result and result.hit and result.best_result:
                print(f"[energy] 当前体力：{result.best_result.text}")
            else:
                print("[energy] 当前体力：未识别到")
        except Exception as e:  # noqa: BLE001
            print(f"[energy] 读取体力失败：{e}")
        return CustomRecognition.AnalyzeResult(box=(0, 0, 0, 0), detail="read energy")


# 体力日志去重：相同 (体力, 阈值) 在窗口期内只打印一次，避免 20 秒空转刷屏
_energy_ok_log: tuple[tuple[int, int], float] | None = None
_ENERGY_LOG_WINDOW = 10.0

@AgentServer.custom_recognition("energy_below")
class EnergyBelow(CustomRecognition):
    """体力低于阈值时命中（用于跳过活动扫荡）。"""

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult:
        param = _parse_param(argv.custom_recognition_param)
        roi = param.get("roi") or [640, 50, 110, 30]
        limit = int(param.get("limit", 42))
        current: int | None = None
        try:
            result = context.run_recognition(
                "体力读数",
                argv.image,
                {
                    "体力读数": {
                        "recognition": {
                            "type": "OCR",
                            "param": {"roi": roi, "expected": ["\\d+/\\d+"]},
                        }
                    }
                },
            )
            if result and result.hit and result.best_result:
                current = int(str(result.best_result.text).split("/")[0].strip())
        except Exception as e:  # noqa: BLE001
            print(f"[energy] 读取体力失败：{e}")
        if current is not None and current < limit:
            print(f"[energy] 当前体力 {current} < {limit}，跳过活动扫荡")
            return CustomRecognition.AnalyzeResult(
                box=(0, 0, 0, 0), detail=f"体力 {current} < {limit}"
            )
        if current is None:
            print("[energy] 体力识别失败，按体力不足处理，跳过活动扫荡")
            return CustomRecognition.AnalyzeResult(
                box=(0, 0, 0, 0), detail="体力识别失败，按不足处理"
            )
        global _energy_ok_log
        key = (current, limit)
        now = time.monotonic()
        if (
            _energy_ok_log is None
            or _energy_ok_log[0] != key
            or now - _energy_ok_log[1] > _ENERGY_LOG_WINDOW
        ):
            print(f"[energy] 当前体力 {current}，可以扫荡")
            _energy_ok_log = (key, now)
        return CustomRecognition.AnalyzeResult(box=None, detail=f"体力 {current}")
