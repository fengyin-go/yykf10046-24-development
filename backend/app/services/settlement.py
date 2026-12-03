"""指标结算单领域服务。

业务背景
--------
性能指标需要把“纠错改判”重新计入模型误分数字。一笔物流改判（如 C16）可能同时被
东站、西站两个异地工作台办理，两张票指向同一个误分类案例；东站票还可能被独立结算
工作台领取后断线、重复送达、异地先行办理后再回交实收材料。

本模块用一个事务性引擎保证：

1. 每份对照报告发布即冻结格子快照，旧报告永远能还原当时列出的案例和误分格数字；
2. 每张纠错票有稳定票号，同票多次送达只产生送达记录，只建一份报告引用；
3. 送达键与“案例已结算”键落在 SQLite 幂等表上，同票并发提交只影响一次；
4. 同一案例被两张票指向时，只有第一张真正接纳的票扣减一次误分数，另一张转「待核」；
5. 异地工作台回交时，分支上已办的错例与引用同步回写主结算台账；
6. 结算单按“实际接纳的改判”复算模型误分数字（基线格子数字 - 去重后接纳案例数）。

通用资源路由仍把 ``settlement`` 当作普通模块（列表/登记/动作），复杂流程由
``app.routers.settlement`` 的专用接口分派到 ``settlement_engine``。
"""
from __future__ import annotations

from datetime import datetime
import hashlib
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 票据办理结果（清楚的采纳 / 待核状态机）
RESULT_WAIT_CLAIM = "待领取"
RESULT_CLAIMED = "已领取"
RESULT_DISCONNECTED = "断线待回交"
RESULT_RETURNED = "已回交"
RESULT_ADOPTED = "已采纳"
RESULT_PENDING_REVIEW = "待核"

# 连接状态
LINK_ONLINE = "在线"
LINK_OFFLINE = "断线"

REPORT_KIND_INITIAL = "初版报告"
REPORT_KIND_UPDATE = "更新对照"


class SettlementError(Exception):
    """业务校验失败：路由层转换为 ``{ok: False, message}``，事务回滚。"""


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _compact_today() -> str:
    return datetime.now().strftime("%Y%m%d")


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0) or 0) for row in rows), default=0) + 1


def _to_int(value: Any, default: int = 0) -> int:
    try:
        if value in (None, ""):
            return default
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def _canonical_hash(payload: dict[str, Any]) -> str:
    material = "|".join(
        str(payload.get(key, ""))
        for key in ("票号", "站点", "案例编号", "送达编号", "送达来源", "错误说明", "正确类别")
    )
    return hashlib.sha1(material.encode("utf-8")).hexdigest()[:12]


class SettlementService(BaseModuleService):
    """指标结算单模块：通用资源路由下的结算单记录骨架。"""

    MODULE = "settlement"
    ENTITY = "指标结算单"
    OPERATION_TERM = "确认结算"
    LIST_FIELDS = [
        "结算单号",
        "结算名称",
        "结算日期",
        "负责人",
        "指标名称",
        "基线误分数",
        "复算误分数",
        "接纳改判数",
        "清单状态",
        "登记编号",
        "附注",
    ]
    REQUIRED_FIELDS = ["结算单号", "结算名称"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认结算": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]


class SettlementEngine:
    """结算流程引擎：所有方法都假设调用方已开启 ``store.edit(...)`` 写事务。"""

    # ------------------------------------------------------------------ 基础读取
    def sheets(self) -> list[dict[str, Any]]:
        return store.rows("settlement")

    def reports(self) -> list[dict[str, Any]]:
        return store.rows("grid_report")

    def references(self) -> list[dict[str, Any]]:
        return store.rows("settlement_ref")

    def tickets(self) -> list[dict[str, Any]]:
        return [row for row in store.rows("feedback") if row.get("票号")]

    def find_ticket(self, key: str) -> dict[str, Any] | None:
        feedback = store.rows("feedback")
        if str(key).isdigit():
            row = next((r for r in feedback if int(r.get("id", 0)) == int(key)), None)
            if row is not None:
                return row
        return next(
            (
                r
                for r in feedback
                if r.get("票号") == key
                or r.get("登记编号") == key
                or (r.get("站点") and f"{r.get('站点')}-{r.get('案例编号')}" == key)
            ),
            None,
        )

    def require_ticket(self, key: str) -> dict[str, Any]:
        ticket = self.find_ticket(key)
        if ticket is None:
            raise SettlementError(f"纠错票 {key} 不存在，请先送达改判票")
        return ticket

    def find_report(self, key: str) -> dict[str, Any] | None:
        reports = self.reports()
        if str(key).isdigit():
            row = next((r for r in reports if int(r.get("id", 0)) == int(key)), None)
            if row is not None:
                return row
        return next(
            (r for r in reports if r.get("报告编号") == key or r.get("报告名称") == key),
            None,
        )

    def require_report(self, key: str) -> dict[str, Any]:
        report = self.find_report(key)
        if report is None:
            raise SettlementError(f"对照报告 {key} 不存在")
        return report

    def anchor_report(self) -> dict[str, Any] | None:
        """官方基线对照：最早发布的初版报告（C16/C17 所在的主对照）。"""
        reports = sorted(self.reports(), key=lambda r: int(r.get("id", 0)))
        initial = [r for r in reports if str(r.get("报告类型", "")).find(REPORT_KIND_INITIAL) >= 0]
        return (initial or reports or [None])[0]

    def baseline_from_reports(self) -> int:
        report = self.anchor_report()
        if report is None:
            return 0
        return sum(_to_int(cell.get("数字")) for cell in report.get("cells", []))

    # ------------------------------------------------------------------ 审计/标注
    def audit(self, action: str, operator: str, scope: str, detail: str) -> dict[str, Any]:
        rows = store.rows("audit")
        row = {
            "id": _next_id(rows),
            "status": "已确认",
            "pending": False,
            "abnormal": False,
            "操作时间": _now(),
            "操作类型": action,
            "操作人员": operator or "质检班长",
            "影响范围": scope,
            "登记编号": f"AUDI-SETTLE-{_next_id(rows)}",
            "负责人": operator or "质检班长",
            "附注": detail,
        }
        rows.append(row)
        return row

    def create_annotation(self, ticket: dict[str, Any]) -> dict[str, Any]:
        """纠错确认后自动创建标注样本（与纠错反馈模块既有约定一致）。"""
        rows = store.rows("annotation")
        row = {
            "id": _next_id(rows),
            "案例编号": str(ticket.get("案例编号") or ticket.get("预测编号", "")),
            "标注类别": ticket.get("正确类别", ""),
            "标注人员": "结算纠错自动标注",
            "标注日期": _today(),
            "status": "已确认",
            "pending": False,
            "abnormal": False,
            "登记编号": f"ANNO-SETTLE-{_next_id(rows)}",
            "负责人": ticket.get("负责人", "质检班长"),
            "附注": f"由结算票 {ticket.get('票号')} 采纳自动生成",
        }
        rows.append(row)
        return row

    @staticmethod
    def log_event(ticket: dict[str, Any], event: str, detail: str = "") -> None:
        ticket.setdefault("事件日志", []).append(
            {"时间": _now(), "事件": event, "详情": detail}
        )

    # ------------------------------------------------------------------ 报告快照
    def create_report(self, payload: dict[str, Any]) -> dict[str, Any]:
        reports = self.reports()
        report_no = str(payload.get("报告编号") or "").strip()
        if report_no:
            existing = next((r for r in reports if r.get("报告编号") == report_no), None)
            if existing is not None:
                return {"ok": True, "created": False, "report": existing,
                        "message": f"报告 {report_no} 已存在，快照保持不变"}

        raw_cells = payload.get("cells") or payload.get("格子") or []
        if not isinstance(raw_cells, list):
            raise SettlementError("报告的 cells/格子 必须是数组")

        cells: list[dict[str, Any]] = []
        roster: list[dict[str, Any]] = []
        seen_cases: set[str] = set()

        def add_case(raw: dict[str, Any], cell_id: str, cell_name: str) -> None:
            case_id = str(raw.get("案例编号") or raw.get("case_id") or raw.get("id") or "").strip()
            if not case_id:
                raise SettlementError("报告中存在缺少案例编号的错例")
            if case_id in seen_cases:
                return
            seen_cases.add(case_id)
            roster.append(
                {
                    "案例编号": case_id,
                    "案例类别": str(raw.get("案例类别") or raw.get("category") or ""),
                    "描述": str(raw.get("描述") or raw.get("说明") or ""),
                    "格子编号": cell_id or str(raw.get("格子编号") or raw.get("cell_id") or ""),
                    "格子名称": cell_name or str(raw.get("格子名称") or ""),
                }
            )

        for index, raw_cell in enumerate(raw_cells, start=1):
            if not isinstance(raw_cell, dict):
                raise SettlementError(f"第 {index} 个格子格式不正确")
            cell_id = str(
                raw_cell.get("格子编号") or raw_cell.get("cell_id") or f"CELL-{index}"
            ).strip()
            cell_name = str(
                raw_cell.get("格子名称") or raw_cell.get("cell_name") or cell_id
            )
            cell = {
                "cell_id": cell_id,
                "格子编号": cell_id,
                "cell_name": cell_name,
                "格子名称": cell_name,
                "预测类别": str(raw_cell.get("预测类别") or raw_cell.get("predicted") or ""),
                "真实类别": str(raw_cell.get("真实类别") or raw_cell.get("actual") or ""),
                "数字": _to_int(raw_cell.get("数字", raw_cell.get("count", 0))),
                "cases": [],
            }
            cells.append(cell)
            for raw_case in raw_cell.get("cases") or raw_cell.get("案例") or []:
                if isinstance(raw_case, dict):
                    add_case(raw_case, cell_id, cell_name)
                    case_id = str(raw_case.get("案例编号") or raw_case.get("case_id") or "")
                    cell["cases"].append({"案例编号": case_id})

        for raw_case in payload.get("cases") or payload.get("案例") or []:
            if isinstance(raw_case, dict):
                add_case(
                    raw_case,
                    str(raw_case.get("格子编号") or raw_case.get("cell_id") or ""),
                    str(raw_case.get("格子名称") or ""),
                )

        if not cells:
            raise SettlementError("建报告至少需要一个误分格（cells）")

        report_id = _next_id(reports)
        report_no = report_no or f"RPT-{report_id:03d}"
        version_label = str(
            payload.get("对照版本") or payload.get("版本") or payload.get("version_label") or "V1-主对照"
        )
        report = {
            "id": report_id,
            "status": "已发布",
            "pending": False,
            "abnormal": False,
            "报告编号": report_no,
            "报告名称": str(payload.get("报告名称") or payload.get("name") or f"{report_no} 对照报告"),
            "报告类型": str(payload.get("报告类型") or payload.get("kind") or REPORT_KIND_INITIAL),
            "对照版本": version_label,
            "版本号": str(payload.get("版本号") or version_label),
            "版本A": str(payload.get("版本A") or payload.get("version_a") or "主模型对照"),
            "版本B": str(payload.get("版本B") or version_label),
            "基于报告": str(payload.get("基于报告") or payload.get("based_on") or ""),
            "负责人": str(payload.get("负责人") or payload.get("operator") or "质检班长"),
            "发布时间": _now(),
            "记录日期": _today(),
            "cells": cells,
            "cases": roster,
            "案例总数": len(roster),
            "格子数字": {cell["cell_id"]: cell["数字"] for cell in cells},
            "改判记录": list(payload.get("改判记录") or payload.get("branch_moves") or []),
            "快照说明": "报告发布即冻结；后续改判只形成移动/结算记录，不回写本快照",
            "登记编号": report_no,
            "附注": str(payload.get("附注") or ""),
        }
        reports.append(report)

        # 同步在“对比视图”模块留一份版本对照记录，保证旧模块也能看到发布的新版本。
        comparison_kind = report["报告类型"]
        comparisons = store.rows("comparison")
        total_count = sum(cell["数字"] for cell in cells)
        comparisons.append(
            {
                "id": _next_id(comparisons),
                "status": "已确认",
                "pending": False,
                "abnormal": False,
                "对比名称": f"{report['报告名称']}·{version_label}",
                "版本A": report["版本A"],
                "版本B": version_label,
                "指标差异": f"误分格 {len(cells)} 个；登记案例 {len(roster)} 笔；格子数字合计 {total_count}",
                "登记编号": f"COMP-{report_no}",
                "负责人": report["负责人"],
                "附注": f"由指标结算单报告 {report_no} 发布（{comparison_kind}）",
                "关联报告编号": report_no,
            }
        )
        self.audit(
            "发布对照报告",
            report["负责人"],
            report_no,
            f"{report['报告类型']} {version_label}：格子 {len(cells)} 个、案例 {len(roster)} 笔、格子数字 {report['格子数字']}",
        )
        return {"ok": True, "created": True, "report": report,
                "message": f"报告 {report_no} 已发布并冻结 {len(cells)} 个格子、{len(roster)} 笔案例"}

    def report_detail(self, key: str) -> dict[str, Any]:
        report = self.require_report(key)
        lines = [
            line
            for sheet in self.sheets()
            for line in sheet.get("lines", [])
            if line.get("从报告编号") == report.get("报告编号")
        ]
        refs = [r for r in self.references() if r.get("报告编号") == report.get("报告编号")]
        changes = [
            {
                "类型": "结算移走",
                "案例编号": line.get("案例编号"),
                "票号": line.get("票号"),
                "站点": line.get("站点"),
                "格子编号": line.get("从格子编号"),
                "格子名称": line.get("从格子名称"),
                "结算单号": line.get("结算单号"),
                "时间": line.get("采纳时间"),
                "结论": "已采纳",
            }
            for line in lines
        ]
        for move in report.get("改判记录", []):
            changes.append(
                {
                    "类型": "报告发布改判",
                    "案例编号": move.get("案例编号") or move.get("case_id"),
                    "票号": move.get("票号", ""),
                    "站点": move.get("站点", ""),
                    "格子编号": move.get("到格子编号") or move.get("cell_id", ""),
                    "格子名称": move.get("到格子名称") or move.get("cell_name", ""),
                    "结算单号": "",
                    "时间": report.get("发布时间"),
                    "结论": move.get("结论", "分支发布·待结算核对"),
                }
            )
        return {
            "ok": True,
            "report": report,
            "restored_cells": [dict(cell) for cell in report.get("cells", [])],
            "restored_cases": list(report.get("cases", [])),
            "cell_changes": changes,
            "references": refs,
            "message": f"报告 {report.get('报告编号')} 的发布快照可按原格还原 {report.get('案例总数')} 笔案例",
        }

    # ------------------------------------------------------------------ 结算单
    def create_sheet(self, payload: dict[str, Any]) -> dict[str, Any]:
        sheets = self.sheets()
        sheet_no = str(payload.get("结算单号") or "").strip() or (
            f"JS-{_compact_today()}-{len(sheets) + 1:03d}"
        )
        existing = next((s for s in sheets if s.get("结算单号") == sheet_no), None)
        if existing is not None:
            return {"ok": True, "created": False, "sheet": existing,
                    "message": f"结算单 {sheet_no} 已存在"}
        baseline = payload.get("基线误分数")
        baseline_value = _to_int(baseline, self.baseline_from_reports()) if baseline not in (None, "") else self.baseline_from_reports()
        sheet = {
            "id": _next_id(sheets),
            "status": str(payload.get("status") or "草稿"),
            "pending": True,
            "abnormal": False,
            "结算单号": sheet_no,
            "结算名称": str(payload.get("结算名称") or f"{_today()} 模型误分指标结算单"),
            "结算日期": str(payload.get("结算日期") or _today()),
            "负责人": str(payload.get("负责人") or "质检班长"),
            "指标名称": "模型误分数字",
            "基线误分数": baseline_value,
            "复算误分数": baseline_value,
            "接纳改判数": 0,
            "清单状态": str(payload.get("清单状态") or "待结算"),
            "登记编号": sheet_no,
            "附注": str(payload.get("附注") or ""),
            "lines": [],
            "拦截记录": [],
            "recompute": {},
        }
        sheets.append(sheet)
        self.audit("新建结算单", sheet["负责人"], sheet_no, f"基线模型误分数字 {baseline_value}")
        return {"ok": True, "created": True, "sheet": sheet,
                "message": f"结算单 {sheet_no} 已建立，基线误分数字 {baseline_value}"}

    def ensure_sheet(self, operator: str = "质检班长") -> dict[str, Any]:
        sheets = self.sheets()
        if sheets:
            return sheets[-1]
        result = self.create_sheet({"负责人": operator})
        return result["sheet"]

    def compute_recompute(self) -> dict[str, Any]:
        """按台账中实际接纳的改判复算模型误分数字（纯计算，不写库）。"""
        lines = [line for sheet in self.sheets() for line in sheet.get("lines", [])]
        accepted_cases: list[str] = []
        for line in sorted(lines, key=lambda l: str(l.get("采纳时间", ""))):
            case_id = str(line.get("案例编号", ""))
            if case_id and case_id not in accepted_cases:
                accepted_cases.append(case_id)
        baseline = self.baseline_from_reports()
        deductions = len(accepted_cases)
        value = baseline - deductions
        anchor = self.anchor_report()
        cell_breakdown = []
        if anchor is not None:
            for cell in anchor.get("cells", []):
                removed = sum(
                    1
                    for line in lines
                    if str(line.get("案例编号")) in accepted_cases
                    and line.get("从格子编号") == cell.get("cell_id")
                )
                cell_breakdown.append(
                    {
                        "格子编号": cell.get("cell_id"),
                        "格子名称": cell.get("格子名称"),
                        "原数字": cell.get("数字"),
                        "已接纳移走": removed,
                        "复算数字": _to_int(cell.get("数字")) - removed,
                    }
                )
        return {
            "指标名称": "模型误分数字",
            "基线报告编号": anchor.get("报告编号") if anchor else "",
            "基线误分数": baseline,
            "实际接纳案例": accepted_cases,
            "接纳改判数": deductions,
            "扣减合计": deductions,
            "复算误分数": value,
            "分格复算": cell_breakdown,
            "公式": f"基线误分数 {baseline} - 去重后实际接纳改判 {deductions} = {value}",
        }

    def persist_recompute(self, sheet: dict[str, Any] | None = None) -> dict[str, Any]:
        rec = self.compute_recompute()
        metrics = store.rows("metric")
        metric = next((r for r in metrics if r.get("指标名称") == "模型误分数字"), None)
        if metric is None:
            metric = {
                "id": _next_id(metrics),
                "status": "已确认",
                "pending": False,
                "abnormal": False,
                "指标名称": "模型误分数字",
                "基线值": str(rec["基线误分数"]),
                "当前值": str(rec["复算误分数"]),
                "记录日期": _today(),
                "登记编号": "METR-MISCOUNT-SETTLE",
                "负责人": "质检班长",
                "附注": "",
            }
            metrics.append(metric)
        metric["基线值"] = str(rec["基线误分数"])
        metric["当前值"] = str(rec["复算误分数"])
        metric["记录日期"] = _today()
        metric["status"] = "已确认"
        metric["pending"] = False
        metric["复算明细"] = rec
        metric["附注"] = f"指标结算单按实际接纳改判复算：{rec['公式']}"
        if sheet is not None:
            sheet["基线误分数"] = rec["基线误分数"]
            sheet["复算误分数"] = rec["复算误分数"]
            sheet["接纳改判数"] = rec["接纳改判数"]
            sheet["recompute"] = rec
        return rec

    # ------------------------------------------------------------------ 纠错票送达
    def deliver_ticket(self, payload: dict[str, Any]) -> dict[str, Any]:
        station = str(payload.get("站点") or "").strip()
        case_id = str(payload.get("案例编号") or payload.get("case_id") or "").strip()
        if not station:
            raise SettlementError("送达改判票缺少站点（东站/西站）")
        if not case_id:
            raise SettlementError(f"{station}改判票缺少案例编号（如 C16）")
        ticket_no = str(payload.get("票号") or f"T-{station}-{case_id}").strip()
        delivery_id = str(
            payload.get("送达编号") or payload.get("delivery_id") or f"DEL-{_compact_today()}-{_canonical_hash(payload)}"
        ).strip()
        idem_key = f"{ticket_no}:{delivery_id}"

        ticket = self.find_ticket(ticket_no)
        created = ticket is None
        if ticket is None:
            feedback = store.rows("feedback")
            source_report = self.find_report(str(payload.get("来源报告编号", ""))) if payload.get("来源报告编号") else None
            source_cell = None
            if source_report is not None and payload.get("来源格子编号"):
                source_cell = next(
                    (c for c in source_report.get("cells", []) if c.get("cell_id") == str(payload.get("来源格子编号"))),
                    None,
                )
            ticket = {
                "id": _next_id(feedback),
                "status": "待确认",
                "pending": True,
                "abnormal": False,
                "预测编号": str(payload.get("预测编号") or f"PRED-{case_id}"),
                "错误说明": str(payload.get("错误说明") or f"{station}对案例 {case_id} 的物流/售后改判"),
                "正确类别": str(payload.get("正确类别") or payload.get("改判目标类别") or ""),
                "纠正日期": str(payload.get("纠正日期") or _today()),
                "登记编号": ticket_no,
                "负责人": str(payload.get("负责人") or payload.get("质检员") or "质检员"),
                "附注": str(payload.get("附注") or ""),
                # —— 指标结算场景字段 ——
                "票号": ticket_no,
                "站点": station,
                "案例编号": case_id,
                "案例类别": str(payload.get("案例类别") or ""),
                "来源报告编号": str(payload.get("来源报告编号") or ""),
                "来源版本": str(payload.get("来源版本") or (source_report or {}).get("对照版本", "")),
                "来源格子编号": str(payload.get("来源格子编号") or ""),
                "来源格子名称": str(
                    payload.get("来源格子名称") or (source_cell or {}).get("格子名称", "")
                ),
                "领取工作台": str(payload.get("领取工作台") or ""),
                "连接状态": LINK_ONLINE,
                "办理结果": RESULT_WAIT_CLAIM,
                "送达记录": [],
                "送达次数": 0,
                "回交状态": "未回交",
                "回交材料": [],
                "异地办理": False,
                "异地办理状态": "未办理",
                "结算单号": "",
                "引用编号": "",
                "冲突票号": "",
                "事件日志": [],
            }
            feedback.append(ticket)

        claimed = store.claim_idempotent(
            "ticket-delivery", idem_key,
            {"票号": ticket_no, "送达编号": delivery_id, "站点": station, "案例编号": case_id},
        )
        duplicate = not claimed
        if claimed:
            event = {
                "送达编号": delivery_id,
                "送达时间": _now(),
                "来源": str(payload.get("送达来源") or f"{station}纠错台"),
                "幂等键": idem_key,
                "说明": str(payload.get("送达说明") or "改判票送达"),
            }
            ticket.setdefault("送达记录", []).append(event)
            ticket["送达次数"] = len(ticket["送达记录"])
            ticket["最近送达时间"] = event["送达时间"]
            for field in ("错误说明", "正确类别", "案例类别", "来源报告编号", "来源版本",
                          "来源格子编号", "来源格子名称", "领取工作台", "负责人", "附注"):
                value = payload.get(field)
                if value not in (None, "") and not ticket.get(field):
                    ticket[field] = value
            self.log_event(ticket, "改判票送达", f"送达编号 {delivery_id}（第 {ticket['送达次数']} 次送达）")
            self.audit("纠错票送达", ticket.get("负责人", "质检员"), ticket_no,
                       f"{station}票 {ticket_no} 指向案例 {case_id}，送达键 {idem_key}")
            message = f"{station}改判票 {ticket_no} 已送达（案例 {case_id}），第 {ticket['送达次数']} 次送达记录"
        else:
            self.log_event(ticket, "重复送达幂等忽略", f"送达键 {idem_key} 已处理，不新增引用、不重复计数")
            self.audit("重复送达拦截", ticket.get("负责人", "质检员"), ticket_no,
                       f"送达键 {idem_key} 重复，幂等忽略")
            message = f"送达 {delivery_id} 与已有送达为同一次提交，已幂等忽略；票 {ticket_no} 仍只有一份引用"
        return {
            "ok": True,
            "created": created,
            "duplicate": duplicate,
            "delivery_id": delivery_id,
            "ticket": ticket,
            "message": message,
        }

    # ------------------------------------------------------------------ 领取/断线/异地
    def claim_ticket(self, key: str, payload: dict[str, Any]) -> dict[str, Any]:
        ticket = self.require_ticket(key)
        if ticket.get("办理结果") == RESULT_ADOPTED:
            return {"ok": True, "ticket": ticket, "already": True,
                    "message": f"票 {key} 已采纳，无需重复领取"}
        workbench = str(payload.get("工作台") or payload.get("workbench") or ticket.get("领取工作台") or "独立结算工作台")
        operator = str(payload.get("操作员") or payload.get("operator") or "结算工作台员")
        ticket["领取工作台"] = workbench
        ticket["领取人"] = operator
        ticket["领取时间"] = _now()
        ticket["连接状态"] = LINK_ONLINE
        if ticket.get("办理结果") in (RESULT_WAIT_CLAIM,):
            ticket["办理结果"] = RESULT_CLAIMED
        self.log_event(ticket, "工作台领取", f"{workbench}（{operator}）领取该票")
        self.audit("领取纠错票", operator, ticket["票号"], f"{workbench} 领取 {ticket['票号']}，案例 {ticket.get('案例编号')}")
        return {"ok": True, "ticket": ticket,
                "message": f"{workbench} 已领取 {ticket['票号']}（案例 {ticket.get('案例编号')}）"}

    def disconnect_ticket(self, key: str, payload: dict[str, Any]) -> dict[str, Any]:
        ticket = self.require_ticket(key)
        ticket["连接状态"] = LINK_OFFLINE
        ticket["断线时间"] = _now()
        ticket["断线原因"] = str(payload.get("原因") or payload.get("reason") or "与主报告连接中断")
        if ticket.get("办理结果") not in (RESULT_ADOPTED, RESULT_PENDING_REVIEW):
            ticket["办理结果"] = RESULT_DISCONNECTED
        self.log_event(ticket, "连接切断", ticket["断线原因"])
        self.audit("工作台断线", ticket.get("领取人", "结算工作台员"), ticket["票号"],
                   f"{ticket.get('领取工作台','独立结算工作台')} 与主报告断开：{ticket['断线原因']}")
        return {"ok": True, "ticket": ticket,
                "message": f"票 {ticket['票号']} 已标记断线：{ticket['断线原因']}；主结算台账保持最后一致状态"}

    def reconnect_ticket(self, key: str, payload: dict[str, Any]) -> dict[str, Any]:
        ticket = self.require_ticket(key)
        ticket["连接状态"] = LINK_ONLINE
        ticket["恢复时间"] = _now()
        self.log_event(ticket, "连接恢复", str(payload.get("原因") or "网络恢复"))
        return {"ok": True, "ticket": ticket, "message": f"票 {key} 的工作台连接已恢复"}

    def ensure_reference(self, ticket: dict[str, Any]) -> dict[str, Any]:
        ref_no = f"REF-{ticket['票号']}"
        refs = self.references()
        ref = next((r for r in refs if r.get("引用编号") == ref_no or r.get("票号") == ticket["票号"]), None)
        if ref is None:
            ref = {
                "id": _next_id(refs),
                "status": "待办结",
                "pending": True,
                "abnormal": False,
                "引用编号": ref_no,
                "票号": ticket["票号"],
                "站点": ticket.get("站点", ""),
                "案例编号": ticket.get("案例编号", ""),
                "案例类别": ticket.get("案例类别", ""),
                "报告编号": ticket.get("来源报告编号", ""),
                "对照版本": ticket.get("来源版本", ""),
                "格子编号": ticket.get("来源格子编号", ""),
                "格子名称": ticket.get("来源格子名称", ""),
                "来源工作台": ticket.get("领取工作台", ""),
                "回写状态": "已回写",
                "分支已办": bool(ticket.get("异地办理")),
                "实际参与错例": [ticket.get("案例编号")] if ticket.get("案例编号") else [],
                "已入账引用": ref_no,
                "结算单号": ticket.get("结算单号", ""),
                "创建时间": _now(),
                "回写时间": "",
                "办结时间": "",
                "登记编号": ref_no,
                "负责人": ticket.get("负责人", "质检班长"),
                "附注": "每张纠错票对应唯一一份报告引用，重复送达不新建引用",
            }
            refs.append(ref)
        return ref

    def remote_process_ticket(self, key: str, payload: dict[str, Any]) -> dict[str, Any]:
        """异地独立工作台在断线期间先行办理（只落在对比/分支侧）。"""
        ticket = self.require_ticket(key)
        if ticket.get("办理结果") == RESULT_ADOPTED:
            return {"ok": True, "ticket": ticket, "already": True,
                    "message": f"票 {key} 已在主结算入账，异地办理记录保持一致"}
        ticket["异地办理"] = True
        ticket["异地办理状态"] = "已办理"
        ticket["异地办理时间"] = _now()
        ticket["异地办理说明"] = str(payload.get("说明") or payload.get("材料") or "异地工作台断线期间完成核对办理")
        ref = self.ensure_reference(ticket)
        ref["分支已办"] = True
        ref["回写状态"] = "仅分支"
        ref["状态"] = "分支已办"
        ref["来源工作台"] = ticket.get("领取工作台") or ref.get("来源工作台", "东站独立结算工作台")
        ref["实际参与错例"] = [ticket.get("案例编号")] if ticket.get("案例编号") else []
        self.log_event(ticket, "异地工作台办理", f"分支侧已办理，引用 {ref['引用编号']} 暂未回写主结算")
        self.audit("异地分支办理", ticket.get("领取人", "异地工作台员"), ticket["票号"],
                   f"{ref['引用编号']} 在 {ref['来源工作台']} 分支办结，等待回交回写")
        return {"ok": True, "ticket": ticket, "reference": ref,
                "message": f"异地工作台已办理票 {ticket['票号']}，但目前只在对比分支上可见；回交实收材料时将同步回写主结算"}

    def return_materials(self, key: str, payload: dict[str, Any]) -> dict[str, Any]:
        """东站恢复后以实收材料交回结算，并把分支引用/错例同步回写主台账。"""
        ticket = self.require_ticket(key)
        materials = payload.get("材料清单") or payload.get("materials") or payload.get("材料") or []
        if isinstance(materials, str):
            materials = [line.strip() for line in materials.splitlines() if line.strip()]
        materials = [str(m) for m in materials if str(m).strip()]
        if not materials:
            raise SettlementError(f"票 {key} 回交缺少实收材料清单，不能交回结算")
        operator = str(payload.get("回交人") or payload.get("操作员") or ticket.get("领取人") or "东站联络员")
        ticket["回交状态"] = "已回交"
        ticket["回交材料"] = materials
        ticket["回交时间"] = _now()
        ticket["回交人"] = operator
        ticket["连接状态"] = LINK_ONLINE
        if ticket.get("办理结果") in (RESULT_WAIT_CLAIM, RESULT_CLAIMED, RESULT_DISCONNECTED):
            ticket["办理结果"] = RESULT_RETURNED
        ticket.setdefault("事件日志", []).append(
            {"时间": _now(), "事件": "实收材料回交", "详情": "；".join(materials)}
        )

        # 同步回写：该票名下的引用（含异地分支已办引用）统一进入主结算台账。
        written_back: list[dict[str, Any]] = []
        for ref in self.references():
            if ref.get("票号") != ticket["票号"]:
                continue
            ref["回写状态"] = "已回写"
            ref["回写时间"] = _now()
            ref["实际参与错例"] = sorted(set([*ref.get("实际参与错例", []), ticket.get("案例编号")]))
            ref["已入账引用"] = ref.get("引用编号")
            if ref.get("状态") in ("分支已办", "待办结", ""):
                ref["状态"] = "待办结"
            written_back.append(ref)
        if not written_back:
            ref = self.ensure_reference(ticket)
            ref["回写状态"] = "已回写"
            ref["回写时间"] = _now()
            ref["状态"] = "待办结"
            written_back.append(ref)

        self.audit("实收材料回交", operator, ticket["票号"],
                   f"回交材料 {len(materials)} 项；同步回写引用 {[r['引用编号'] for r in written_back]}；参与错例 {ticket.get('案例编号')}")
        return {
            "ok": True,
            "ticket": ticket,
            "references": written_back,
            "writeback_count": len(written_back),
            "message": f"东站票 {ticket['票号']} 的 {len(materials)} 项实收材料已交回；"
                       f"实际参与错例 {ticket.get('案例编号')} 与 {len(written_back)} 份已入账引用已同步回写主结算",
        }

    # ------------------------------------------------------------------ 采纳/冲突
    def _line_for_ticket(self, ticket_no: str) -> dict[str, Any] | None:
        for sheet in self.sheets():
            for line in sheet.get("lines", []):
                if line.get("票号") == ticket_no:
                    return line
        return None

    def _winning_ticket_for_case(self, case_id: str) -> dict[str, Any] | None:
        for ticket in self.tickets():
            if str(ticket.get("案例编号")) == str(case_id) and ticket.get("办理结果") == RESULT_ADOPTED:
                return ticket
        return None

    def _mark_conflict(self, ticket: dict[str, Any], winner_no: str, reason: str) -> dict[str, Any]:
        ticket["办理结果"] = RESULT_PENDING_REVIEW
        ticket["冲突票号"] = winner_no
        ticket["status"] = "待确认"
        ticket["pending"] = True
        ticket["abnormal"] = True
        self.log_event(ticket, "冲突转待核", reason)
        ref = self.ensure_reference(ticket)
        ref["状态"] = "冲突待核"
        ref["pending"] = True
        ref["abnormal"] = True
        sheet = self.ensure_sheet()
        sheet.setdefault("拦截记录", []).append(
            {
                "时间": _now(),
                "票号": ticket.get("票号"),
                "站点": ticket.get("站点"),
                "案例编号": ticket.get("案例编号"),
                "冲突对象": winner_no,
                "原因": reason,
                "结果": RESULT_PENDING_REVIEW,
            }
        )
        self.audit("冲突拦截待核", ticket.get("负责人", "质检班长"), ticket.get("票号", ""), reason)
        return sheet

    def accept_ticket(
        self,
        ticket: dict[str, Any],
        *,
        operator: str = "质检班长",
        from_feedback: bool = False,
    ) -> dict[str, Any]:
        """接纳一张票并完成结算入账；幂等、案例级去重。"""
        ticket_no = ticket.get("票号")
        case_id = str(ticket.get("案例编号") or "")
        if not ticket_no:
            raise SettlementError("该纠错记录缺少票号，不能按结算票办理")
        if not case_id:
            raise SettlementError(f"票 {ticket_no} 缺少案例编号，无法结算")

        # 幂等：同票重复办理（重复点击/并发确认/反馈刷新后再次办理）只影响一次。
        if ticket.get("办理结果") == RESULT_ADOPTED:
            line = self._line_for_ticket(ticket_no)
            sheet = next((s for s in self.sheets() if s.get("结算单号") == ticket.get("结算单号")), None)
            rec = self.compute_recompute()
            return {
                "ok": True,
                "accepted": True,
                "already": True,
                "result": RESULT_ADOPTED,
                "ticket": ticket,
                "line": line,
                "sheet": sheet,
                "metric": rec,
                "message": f"票 {ticket_no} 已归结算单 {ticket.get('结算单号')} 采纳过，本次重复办理不再扣减",
            }

        # 东站恢复必须以实收材料交回结算；从纠错反馈办理“已交回原件”时，反馈原件即材料。
        if ticket.get("回交状态") != "已回交" or not ticket.get("回交材料"):
            if from_feedback:
                ticket["回交状态"] = "已回交"
                ticket["回交材料"] = [f"纠错反馈原件 {ticket_no}（反馈记录 #{ticket.get('id')}）"]
                ticket["回交时间"] = _now()
                self.log_event(ticket, "反馈原件作为实收材料交回", "经纠错反馈确认办理")
            else:
                raise SettlementError(f"票 {ticket_no} 尚未交回实收材料，不能接入指标结算")

        # 案例级唯一扣减：同一误分类案例在所有冲突票中最多扣一次。
        first = store.claim_idempotent(
            "settled-case",
            case_id,
            {"票号": ticket_no, "站点": ticket.get("站点"), "时间": _now()},
        )
        if not first:
            winner = self._winning_ticket_for_case(case_id)
            winner_no = winner.get("票号") if winner else ticket.get("冲突票号", "")
            reason = f"同一误分类案例 {case_id} 已由票 {winner_no} 接纳并扣减，冲突票不能重复扣账"
            sheet = self._mark_conflict(ticket, winner_no, reason)
            return {
                "ok": True,
                "accepted": False,
                "conflict": True,
                "result": RESULT_PENDING_REVIEW,
                "ticket": ticket,
                "sheet": sheet,
                "winner_ticket": winner_no,
                "message": f"{ticket.get('站点')}票 {ticket_no} 指向的案例 {case_id} 已由 {winner_no} 采纳；"
                           f"本票不重复扣减，已标记「待核」，请质检班长核对原件",
            }

        sheet = self.ensure_sheet(operator=operator)
        ref = self.ensure_reference(ticket)
        report = self.find_report(str(ticket.get("来源报告编号", ""))) if ticket.get("来源报告编号") else self.anchor_report()
        cell = None
        if report is not None and ticket.get("来源格子编号"):
            cell = next((c for c in report.get("cells", []) if c.get("cell_id") == ticket.get("来源格子编号")), None)
        case_category = ticket.get("案例类别") or ""
        if not case_category and report is not None:
            case_row = next((c for c in report.get("cases", []) if c.get("案例编号") == case_id), None)
            case_category = (case_row or {}).get("案例类别", "")

        line = {
            "引用编号": ref["引用编号"],
            "结算单号": sheet["结算单号"],
            "票号": ticket_no,
            "站点": ticket.get("站点", ""),
            "案例编号": case_id,
            "案例类别": case_category,
            "预测编号": ticket.get("预测编号", ""),
            "从报告编号": report.get("报告编号", "") if report else ticket.get("来源报告编号", ""),
            "从版本": (report.get("对照版本", "") if report else ticket.get("来源版本", "")),
            "从格子编号": (cell or {}).get("cell_id") or ticket.get("来源格子编号", ""),
            "从格子名称": (cell or {}).get("格子名称") or ticket.get("来源格子名称", ""),
            "原格子数字": _to_int((cell or {}).get("数字"), 0),
            "扣减": 1,
            "到格子": f"已纠正·{ticket.get('正确类别') or ticket.get('改判目标类别') or '正确类别'}",
            "采纳时间": _now(),
            "送达编号": [event.get("送达编号") for event in ticket.get("送达记录", [])],
            "送达次数": int(ticket.get("送达次数", len(ticket.get("送达记录", [])))),
        }
        sheet.setdefault("lines", []).append(line)
        sheet["清单状态"] = "已办结"
        sheet["status"] = "已确认"
        sheet["pending"] = False
        sheet["abnormal"] = False

        ticket["办理结果"] = RESULT_ADOPTED
        ticket["status"] = "已确认"
        ticket["pending"] = False
        ticket["abnormal"] = False
        ticket["结算单号"] = sheet["结算单号"]
        ticket["引用编号"] = ref["引用编号"]
        ticket["采纳时间"] = line["采纳时间"]
        ticket["冲突票号"] = ""

        ref["状态"] = "已办结"
        ref["pending"] = False
        ref["abnormal"] = False
        ref["回写状态"] = "已回写"
        ref["结算单号"] = sheet["结算单号"]
        ref["办结时间"] = line["采纳时间"]
        ref["回写时间"] = ref.get("回写时间") or line["采纳时间"]
        ref["实际参与错例"] = [case_id]
        ref["已入账引用"] = ref["引用编号"]

        self.log_event(ticket, "采纳入账",
                       f"从 {line['从版本']} / {line['从格子名称']} 移走，归 {sheet['结算单号']}，引用 {ref['引用编号']}")
        self.create_annotation(ticket)
        rec = self.persist_recompute(sheet)
        self.audit(
            "采纳改判入账",
            operator,
            sheet["结算单号"],
            f"{ticket.get('站点')}票 {ticket_no}：案例 {case_id} 从「{line['从版本']}·{line['从格子名称']}」移走；"
            f"模型误分数字 {rec['基线误分数']}→{rec['复算误分数']}",
        )
        return {
            "ok": True,
            "accepted": True,
            "already": False,
            "result": RESULT_ADOPTED,
            "ticket": ticket,
            "line": line,
            "reference": ref,
            "sheet": sheet,
            "metric": rec,
            "message": f"已采纳{ticket.get('站点')}改判 {ticket_no}：预测错例 {case_id} 从「{line['从版本']}·{line['从格子名称']}」"
                       f"移走，本次变化归入结算单 {sheet['结算单号']}；模型误分数字复算为 {rec['复算误分数']}",
        }

    def accept_from_feedback(self, entry: dict[str, Any]) -> dict[str, Any]:
        """纠错反馈「确认纠错」动作的结算入口。"""
        ticket = self.find_ticket(str(entry.get("id"))) or entry
        return self.accept_ticket(ticket, operator=str(entry.get("负责人") or "质检班长"), from_feedback=True)

    def review_ticket(self, key: str, payload: dict[str, Any]) -> dict[str, Any]:
        ticket = self.require_ticket(key)
        decision = str(payload.get("结果") or payload.get("decision") or "").strip()
        note = str(payload.get("说明") or payload.get("note") or "")
        if decision in ("采纳", "已采纳", RESULT_ADOPTED):
            return self.accept_ticket(ticket, operator=str(payload.get("操作员") or "质检班长"))
        if decision in ("待核", RESULT_PENDING_REVIEW):
            if ticket.get("办理结果") == RESULT_ADOPTED:
                return {"ok": True, "ticket": ticket,
                        "message": f"票 {key} 已采纳，不能改判待核；重复结算不会二次扣减"}
            winner = self._winning_ticket_for_case(str(ticket.get("案例编号")))
            winner_no = winner.get("票号") if winner else str(ticket.get("冲突票号") or "")
            reason = note or f"质检班长核对：与案例 {ticket.get('案例编号')} 的其它改判存在冲突，暂待核"
            sheet = self._mark_conflict(ticket, winner_no, reason)
            return {"ok": True, "result": RESULT_PENDING_REVIEW, "ticket": ticket, "sheet": sheet,
                    "message": f"票 {key} 已标记「待核」：{reason}"}
        raise SettlementError("核对结果只支持「采纳」或「待核」")

    def reconcile(self) -> dict[str, Any]:
        """结算核对：把案例已被其它票采纳、但本票仍未结论的票据落为「待核」。"""
        marked: list[dict[str, Any]] = []
        for ticket in self.tickets():
            if ticket.get("办理结果") == RESULT_ADOPTED or ticket.get("办理结果") == RESULT_PENDING_REVIEW:
                continue
            case_id = str(ticket.get("案例编号") or "")
            winner = self._winning_ticket_for_case(case_id) if case_id else None
            if winner is not None:
                self._mark_conflict(
                    ticket,
                    winner.get("票号", ""),
                    f"结算核对发现同一案例 {case_id} 已由 {winner.get('票号')} 采纳，本票转待核",
                )
                marked.append(ticket)
        return {"ok": True, "marked": [t.get("票号") for t in marked],
                "message": f"结算核对完成，{len(marked)} 张冲突票转待核"}

    # ------------------------------------------------------------------ 结算单视图
    def board(self) -> dict[str, Any]:
        rec = self.compute_recompute()
        tickets = self.tickets()
        reports = self.reports()
        refs = self.references()
        sheets = self.sheets()
        lines = [line for sheet in sheets for line in sheet.get("lines", [])]

        adopted = [t for t in tickets if t.get("办理结果") == RESULT_ADOPTED]
        pending_review = [t for t in tickets if t.get("办理结果") == RESULT_PENDING_REVIEW]
        west_pending = []
        for ticket in tickets:
            if ticket.get("站点") != "西站" or ticket.get("办理结果") == RESULT_ADOPTED:
                continue
            winner = self._winning_ticket_for_case(str(ticket.get("案例编号") or ""))
            if winner is not None:
                conclusion = f"待核：同一案例 {ticket.get('案例编号')} 已由东站票 {winner.get('票号')} 采纳"
            else:
                conclusion = "待确认：西站原件仍在纠错反馈中待办理"
            west_pending.append({"ticket": ticket, "核对结论": conclusion})

        duplicate_ignored = sum(
            1
            for ticket in tickets
            for event in ticket.get("事件日志", [])
            if "重复送达" in str(event.get("事件", ""))
        )
        return {
            "ok": True,
            "metric": rec,
            "current_sheet": sheets[-1] if sheets else None,
            "sheets": sheets,
            "tickets": tickets,
            "reports": reports,
            "references": refs,
            "movements": [
                {
                    **line,
                    "移动描述": f"案例 {line.get('案例编号')} 从 {line.get('从版本')} · {line.get('从格子名称')}（数字 {line.get('原格子数字')}）"
                               f"移至 {line.get('到格子')}，归属结算单 {line.get('结算单号')}",
                }
                for line in lines
            ],
            "check": {
                "本次取用的改判": lines,
                "仍待确认的西站原件": west_pending,
                "旧报告": [
                    {
                        "报告编号": r.get("报告编号"),
                        "报告名称": r.get("报告名称"),
                        "报告类型": r.get("报告类型"),
                        "对照版本": r.get("对照版本"),
                        "发布时间": r.get("发布时间"),
                        "案例总数": r.get("案例总数"),
                        "格子数字": r.get("格子数字"),
                        "detail_path": f"/api/settlement/reports/{r.get('报告编号')}",
                    }
                    for r in reports
                ],
            },
            "summary": {
                "结算单数": len(sheets),
                "报告数": len(reports),
                "票据数": len(tickets),
                "已采纳票": len(adopted),
                "待核票": len(pending_review),
                "已办结引用": sum(1 for r in refs if r.get("状态") == "已办结"),
                "引用总数": len(refs),
                "送达事件总数": sum(int(t.get("送达次数", 0)) for t in tickets),
                "重复送达拦截": duplicate_ignored,
                "报告案例总数_各份": {r.get("报告编号"): r.get("案例总数") for r in reports},
            },
        }


settlement_service = SettlementService()
settlement_engine = SettlementEngine()
