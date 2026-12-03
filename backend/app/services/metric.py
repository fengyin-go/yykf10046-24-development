"""性能指标领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

除通用状态动作外，支持「复算误分数字」动作：从指标结算单台账按实际接纳的改判
重新计算模型误分数字，并把结果回写本模块的「模型误分数字」记录。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class MetricService(BaseModuleService):
    MODULE = "metric"
    ENTITY = "性能指标"
    OPERATION_TERM = "确认指标"
    LIST_FIELDS = ["指标名称", "当前值", "基线值", "记录日期", "登记编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["指标名称", "当前值", "基线值"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "确认指标": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "复算误分数字": "__recompute__",
        "重新复算误分": "__recompute__",
        "复算误分": "__recompute__",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if self.ACTION_RULES.get(action) == "__recompute__":
            # 延迟导入避免服务注册表初始化顺序问题；当前 metric 写事务会把
            # 结算引擎触碰的 settlement/grid_report 等模块一并持久化。
            from app.services.settlement import settlement_engine

            rec = settlement_engine.persist_recompute()
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            return entry, f"模型误分数字已按指标结算单实际接纳改判复算：{rec['公式']}（当前 {rec['复算误分数']}）"
        return super()._run_action(entry_id, action)
