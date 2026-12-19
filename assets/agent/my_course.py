import datetime
import json

from maa.agent.agent_server import AgentServer
from maa.custom_recognition import CustomRecognition
from maa.context import Context


# 资源本分类的开放星期（1=周一 ... 7=周日）
# 来源：游戏内分类下方的「周X开放」红字，2026-12-19 由截图核对
COURSE_SCHEDULE = {
    # 核心制造
    "生命核心": {1, 3, 4, 6},
    "攻击核心": {2, 3, 5, 7},
    "装甲核心": {1, 2, 4, 6},
    "暴击核心": {2, 3, 5, 7},
    "爆发核心": {1, 4, 6, 7},
    "机动核心": {1, 4, 6, 7},
    # 队员特训
    "防卫觉醒": {1, 3, 5, 7},
    "攻击觉醒": {2, 4, 6, 7},
    "火力觉醒": {1, 3, 5, 7},
    "支援觉醒": {2, 4, 6, 7},
}

# 分类名 -> pipeline 里真正承载「关卡 next」的节点名
# 机动核心在 pipeline 里拆成了 上(DirectHit) -> 下(OCR)，关卡列表挂在「下」上
LEVEL_TARGET = {
    "生命核心": "生命核心",
    "攻击核心": "攻击核心",
    "装甲核心": "装甲核心",
    "暴击核心": "暴击核心",
    "爆发核心": "爆发核心",
    "机动核心": "机动核心（下）",
    "防卫觉醒": "防卫觉醒",
    "攻击觉醒": "攻击觉醒",
    "火力觉醒": "火力觉醒",
    "支援觉醒": "支援觉醒",
}

# 关卡节点名前缀
LEVEL_PREFIX = {
    "生命核心": "核心-",
    "攻击核心": "核心-",
    "装甲核心": "核心-",
    "暴击核心": "核心-",
    "爆发核心": "核心-",
    "机动核心": "核心-",
    "防卫觉醒": "清剿-",
    "攻击觉醒": "清剿-",
    "火力觉醒": "清剿-",
    "支援觉醒": "清剿-",
}


@AgentServer.custom_recognition("course_open")
class CourseOpenRecognition(CustomRecognition):
    """判断某个资源本分类今天是否开放，并按参数覆写关卡难度。

    命中 = 今天开放；不命中 = 今天不开放（父节点会自动试下一个）。

    参数：
        course: 分类名，必须在 COURSE_SCHEDULE 里
        level:  可选，关卡编号，如 "01" / "05"。给了就把它写进分类节点的 next，
                保证三档可以各用不同难度
        ignore_schedule: 可选，true 时无视星期表一律判为开放
                         （活动期间「全天开放」用，暂由 interface 手动控制）

    TODO(1-5)：接入 Steam 公告后，活动期间自动忽略星期表。
    """

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult:
        param = json.loads(argv.custom_recognition_param or "{}") or {}
        course = str(param.get("course") or "").strip()
        if not course:
            return CustomRecognition.AnalyzeResult(
                box=None,
                detail={"error": "缺少 course 参数"},
            )

        level = str(param.get("level") or "").strip()

        if param.get("ignore_schedule"):
            self._apply_level(context, course, level)
            print(f"[course] {course} 忽略星期表，判为开放（关卡={level or '默认'}）")
            return CustomRecognition.AnalyzeResult(
                box=(0, 0, 0, 0),
                detail={"course": course, "level": level, "reason": "ignore_schedule"},
            )

        days = COURSE_SCHEDULE.get(course)
        if not days:
            # 未知分类（含「不选」传进来的 @@@）一律判不命中，交给下一档
            return CustomRecognition.AnalyzeResult(
                box=None,
                detail={"error": f"未知分类 {course}"},
            )

        today = datetime.date.today().weekday() + 1
        open_days = "、".join(str(d) for d in sorted(days))

        if today in days:
            self._apply_level(context, course, level)
            print(
                f"[course] {course} 今天（周{today}）开放，开放日={open_days}，"
                f"关卡={level or '默认'}"
            )
            return CustomRecognition.AnalyzeResult(
                box=(0, 0, 0, 0),
                detail={"course": course, "today": today,
                        "open_days": open_days, "level": level},
            )

        print(f"[course] {course} 今天（周{today}）不开放，开放日={open_days}")
        return CustomRecognition.AnalyzeResult(
            box=None,
            detail={"course": course, "today": today,
                    "open_days": open_days, "reason": "今天不开放"},
        )

    @staticmethod
    def _apply_level(context: Context, course: str, level: str) -> None:
        """把关卡难度写进分类节点的 next，实现每档独立难度。"""
        if not level:
            return
        target = LEVEL_TARGET.get(course)
        prefix = LEVEL_PREFIX.get(course)
        if not target or not prefix:
            print(f"[course] {course} 没有关卡映射，忽略 level={level}")
            return
        node = f"{prefix}{level}"
        ok = context.override_pipeline({target: {"next": [node]}})
        print(f"[course] 关卡覆写 {target}.next -> [{node}]  {'成功' if ok else '失败'}")