"""纠错反馈领域服务：确认纠错后自动创建标注样本并触发重训计数器。

带「票号」的纠错记录是指标结算场景里的异地改判票（东站/西站）。对这类记录执行
「确认纠错」时，交由指标结算引擎完成案例级去重、格子移动、结算单入账与误分数字
复算；普通纠错反馈保留原有“确认即自动建标注样本”的行为。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class FeedbackService(BaseModuleService):
    MODULE = "feedback"
    ENTITY = "纠错反馈"
    OPERATION_TERM = "确认纠错"
    # 前 7 个是原有字段；追加结算场景字段，使通用登记/列表/导出能携带票号与核对结果。
    LIST_FIELDS = [
        "预测编号",
        "错误说明",
        "正确类别",
        "纠正日期",
        "登记编号",
        "负责人",
        "附注",
        "票号",
        "站点",
        "案例编号",
        "来源报告编号",
        "来源格子编号",
        "办理结果",
        "结算单号",
    ]
    REQUIRED_FIELDS = ["预测编号", "错误说明", "正确类别"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认纠错": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        # 结算改判票：确认纠错 = 办理已交回的纠错原件，走结算引擎（幂等 + 案例去重）。
        if action == "确认纠错" and entry.get("票号"):
            # 延迟导入，避免服务注册表初始化阶段的循环导入。
            from app.services.settlement import SettlementError, settlement_engine

            try:
                result = settlement_engine.accept_from_feedback(entry)
            except SettlementError as exc:
                return None, f"结算办理未完成：{exc}"
            return entry, str(result.get("message", "纠错已确认并完成结算"))

        if target == "已确认":
            # 纠错确认→自动创建标注样本（Store 事务会把跨模块追加一并持久化）
            annotation_rows = store.rows("annotation")
            new_id = max((int(r.get("id", 0)) for r in annotation_rows), default=0) + 1
            annotation_rows.append({
                "id": new_id,
                "案例编号": entry.get("预测编号", ""),
                "标注类别": entry.get("正确类别", ""),
                "标注人员": "纠错自动标注",
                "标注日期": entry.get("纠正日期", ""),
                "status": "已确认",
                "pending": False, "abnormal": False,
            })
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"
