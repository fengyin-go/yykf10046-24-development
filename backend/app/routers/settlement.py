"""指标结算单专用接口。

通用资源路由（``/api/{module}``）负责结算单记录的列表/登记/动作；本路由提供
验收场景需要的流程接口：冻结格子报告、改判票送达与生命周期、异地回交同步、
采纳/待核、按实际接纳改判复算、结算单看板与旧报告还原。

所有写操作都在 ``store.edit("settlement")`` 单个 SQLite 写事务内完成，引擎会
同步回写 feedback / grid_report / settlement_ref / metric / comparison / audit。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body

from app.services.settlement import SettlementError, settlement_engine
from app.store import store

router = APIRouter(prefix="/api/settlement", tags=["指标结算单"])


def _run_write(handler):
    """在结算写事务中执行引擎操作；业务校验错误转成 ok=False 响应（事务回滚）。"""
    try:
        with store.edit("settlement"):
            return handler()
    except SettlementError as exc:
        return {"ok": False, "message": str(exc)}


# ---------------------------------------------------------------- 结算单看板
@router.get("/board")
def board() -> dict[str, Any]:
    """指标结算单总览：复算指标、本次取用改判、西站待核原件、旧报告与台账计数。"""
    return settlement_engine.board()


@router.get("/recompute")
def recompute_preview() -> dict[str, Any]:
    """只按台账复算，不写指标模块。"""
    return {"ok": True, "metric": settlement_engine.compute_recompute()}


@router.post("/recompute")
def recompute_apply(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """按实际接纳的改判复算，并把新的模型误分数字同步回写性能指标模块。"""

    def do() -> dict[str, Any]:
        sheet = settlement_engine.ensure_sheet()
        if payload.get("基线误分数") not in (None, ""):
            sheet["基线误分数"] = int(float(payload["基线误分数"]))
        rec = settlement_engine.persist_recompute(sheet)
        return {"ok": True, "metric": rec, "sheet": sheet,
                "message": f"已按实际接纳改判复算：{rec['公式']}"}

    return _run_write(do)


@router.post("/reconcile")
def reconcile() -> dict[str, Any]:
    """结算核对：把同案例冲突且未结论的票落为「待核」。"""
    return _run_write(settlement_engine.reconcile)


# ---------------------------------------------------------------- 结算单记录
@router.get("/sheets")
def list_sheets() -> dict[str, Any]:
    return {"ok": True, "items": settlement_engine.sheets(), "total": len(settlement_engine.sheets())}


@router.post("/sheets")
def create_sheet(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return _run_write(lambda: settlement_engine.create_sheet(payload))


@router.get("/sheets/{sheet_key}")
def get_sheet(sheet_key: str) -> dict[str, Any]:
    sheets = settlement_engine.sheets()
    sheet = next(
        (
            s
            for s in sheets
            if s.get("结算单号") == sheet_key
            or (sheet_key.isdigit() and int(s.get("id", 0)) == int(sheet_key))
        ),
        None,
    )
    if sheet is None:
        return {"ok": False, "message": f"结算单 {sheet_key} 不存在"}
    return {"ok": True, "sheet": sheet}


# ---------------------------------------------------------------- 格子对照报告
@router.get("/reports")
def list_reports() -> dict[str, Any]:
    reports = settlement_engine.reports()
    return {"ok": True, "items": reports, "total": len(reports)}


@router.post("/reports")
def create_report(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """建报告：放入错例与格子数字，报告快照随即冻结。"""
    return _run_write(lambda: settlement_engine.create_report(payload))


@router.get("/reports/{report_key}")
def get_report(report_key: str) -> dict[str, Any]:
    """还原旧报告：返回发布时的原格数字、案例名册与相关格子变化。"""
    try:
        return settlement_engine.report_detail(report_key)
    except SettlementError as exc:
        return {"ok": False, "message": str(exc)}


@router.post("/reports/{report_key}/restore")
def restore_report(report_key: str) -> dict[str, Any]:
    """显式还原接口：等价于 GET 详情，供验收脚本/前端按钮调用。"""
    try:
        return settlement_engine.report_detail(report_key)
    except SettlementError as exc:
        return {"ok": False, "message": str(exc)}


# ---------------------------------------------------------------- 改判票（纠错票）
@router.get("/tickets")
def list_tickets() -> dict[str, Any]:
    tickets = settlement_engine.tickets()
    return {"ok": True, "items": tickets, "total": len(tickets)}


@router.post("/tickets/deliver")
def deliver_ticket(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """送达一张异地改判票；同送达键/同票重复送达幂等，只产生送达记录。"""
    return _run_write(lambda: settlement_engine.deliver_ticket(payload))


# 兼容别名：纠错改判送达 / 反馈票送达
@router.post("/corrections/deliver")
def deliver_correction(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return _run_write(lambda: settlement_engine.deliver_ticket(payload))


@router.get("/tickets/{ticket_key}")
def get_ticket(ticket_key: str) -> dict[str, Any]:
    ticket = settlement_engine.find_ticket(ticket_key)
    if ticket is None:
        return {"ok": False, "message": f"纠错票 {ticket_key} 不存在"}
    return {"ok": True, "ticket": ticket}


@router.post("/tickets/{ticket_key}/claim")
def claim_ticket(ticket_key: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """独立结算工作台领取东站票。"""
    return _run_write(lambda: settlement_engine.claim_ticket(ticket_key, payload))


@router.post("/tickets/{ticket_key}/disconnect")
def disconnect_ticket(ticket_key: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """领取后切断与主报告的连接（断线演练）。"""
    return _run_write(lambda: settlement_engine.disconnect_ticket(ticket_key, payload))


@router.post("/tickets/{ticket_key}/reconnect")
def reconnect_ticket(ticket_key: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return _run_write(lambda: settlement_engine.reconnect_ticket(ticket_key, payload))


@router.post("/tickets/{ticket_key}/remote-process")
def remote_process(ticket_key: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """异地工作台在断线期间先行办理（仅分支可见，等待回交回写）。"""
    return _run_write(lambda: settlement_engine.remote_process_ticket(ticket_key, payload))


@router.post("/tickets/{ticket_key}/return-materials")
def return_materials(ticket_key: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """东站恢复：以实收材料交回结算，并同步回写错例与已入账引用。"""
    return _run_write(lambda: settlement_engine.return_materials(ticket_key, payload))


@router.post("/tickets/{ticket_key}/adopt")
def adopt_ticket(ticket_key: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """质检班长核对后采纳改判：入结算单、移动格子、复算误分数（幂等/去重）。"""

    def do() -> dict[str, Any]:
        ticket = settlement_engine.require_ticket(ticket_key)
        return settlement_engine.accept_ticket(
            ticket, operator=str(payload.get("操作员") or "质检班长")
        )

    return _run_write(do)


@router.post("/tickets/{ticket_key}/settle")
def settle_ticket(ticket_key: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """adopt 的语义别名。"""
    return adopt_ticket(ticket_key, payload)


@router.post("/tickets/{ticket_key}/review")
def review_ticket(ticket_key: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """核对结论：采纳 或 待核。"""
    return _run_write(lambda: settlement_engine.review_ticket(ticket_key, payload))
