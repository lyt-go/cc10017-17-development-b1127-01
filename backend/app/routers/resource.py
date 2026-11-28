"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import ActionPayload, ActionResult, EntryPayload, PageResult
from app.services import service_for
from app.store import store

router = APIRouter(prefix="/api", tags=["业务资源"])


def public_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    """对外响应去掉下划线开头的内部状态键。"""
    if row is None:
        return None
    return {key: value for key, value in row.items() if not str(key).startswith("_")}


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size)
    return PageResult(items=[public_row(item) for item in items], total=total, page=page, size=size)


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, _ = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [item.get("id"), *(item.get(field, "") for field in service.LIST_FIELDS),
                  item.get("status", "")]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{module}.csv"'},
    )


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int) -> dict[str, Any]:
    service = require_service(module)
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return public_row(entry) or {}


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, missing = service.create_entry(payload.values)
    if missing:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    return ActionResult(ok=True, message=f"{service.ENTITY}已登记", entry=public_row(entry))


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    service = require_service(module)
    values = {**payload.values, **({"remark": payload.remark} if payload.remark else {})}
    entry, message = service.run_action(entry_id, payload.action.strip(), values)
    return ActionResult(ok=entry is not None, message=message, entry=public_row(entry))


@router.post("/survey_report/{entry_id}/check", response_model=dict)
def submit_report_check(entry_id: int, payload: EntryPayload) -> dict[str, Any]:
    """报告校核的独立办理入口：返回签收区段、欠缺钻深和补勘单。"""
    service = require_service("survey_report")
    entry, message = service.run_action(entry_id, "提交校核", payload.values)
    if entry is None:
        raise HTTPException(status_code=400, detail=message)
    receipt = service.receipt(entry_id)
    return {
        "ok": True,
        "message": message,
        "entry": public_row(entry),
        "receipt": receipt,
        "segments": service.segments(str(entry.get("报告编号", ""))),
    }


@router.post("/supplement_order/{entry_id}/arrivals", response_model=dict)
def submit_supplement_arrival(entry_id: int, payload: EntryPayload) -> dict[str, Any]:
    """补勘到件的独立办理入口：按实际覆盖区间计入，重复提交幂等。"""
    from app.services.supplement_order import get_order, order_receipt

    service = require_service("supplement_order")
    entry, message = service.run_action(entry_id, "提交到件", payload.values)
    if entry is None:
        raise HTTPException(status_code=400, detail=message)
    order = get_order(entry_id)
    return {
        "ok": True,
        "message": message,
        "entry": public_row(entry),
        "receipt": order_receipt(order or entry),
    }


@router.get("/survey_report/{entry_id}/receipt", response_model=dict)
def get_report_receipt(entry_id: int) -> dict[str, Any]:
    """校核回执：本轮签收区段与实际欠缺钻深。"""
    service = require_service("survey_report")
    receipt = service.receipt(entry_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"报告 {entry_id} 尚无校核回执")
    return receipt


@router.get("/survey_report/{entry_id}/segments", response_model=list[dict])
def get_report_segments(entry_id: int) -> list[dict[str, Any]]:
    """同一报告编号下各分段的签收情况。"""
    service = require_service("survey_report")
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"报告 {entry_id} 不存在或已归档")
    return service.segments(str(entry.get("报告编号", "")))


@router.get("/supplement_order/{entry_id}/receipt", response_model=dict)
def get_supplement_receipt(entry_id: int) -> dict[str, Any]:
    """补勘单回执：已签收、已补覆盖和仍需补的钻孔深度。"""
    from app.services.supplement_order import get_order, order_receipt

    order = get_order(entry_id)
    if order is None:
        raise HTTPException(status_code=404, detail=f"缺证补勘单 {entry_id} 不存在或已归档")
    return order_receipt(order)


@router.get("/supplement_order/{entry_id}/arrivals", response_model=list[dict])
def get_supplement_arrivals(entry_id: int) -> list[dict[str, Any]]:
    """补勘单到件流水：同一笔到件只出现一次。"""
    from app.services.supplement_order import get_order

    if get_order(entry_id) is None:
        raise HTTPException(status_code=404, detail=f"缺证补勘单 {entry_id} 不存在或已归档")
    return [
        public_row(row) or {}
        for row in store.rows("supplement_arrival")
        if int(row.get("_order_id") or 0) == entry_id
    ]
