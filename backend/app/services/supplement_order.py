"""缺证补勘单：承接勘察报告校核回执，按真实钻深区间补入岩样。

业务要点：

* 报告校核只签收已有证据真实覆盖的区段，未覆盖部分一律回到补勘单；
  缺 0.5 米也属于未覆盖，不能并入已鉴定的整段。
* 补勘到件必须与补勘单属于同一项目、同一钻孔；其他孔的连续采样
  不能用来填本孔缺口。
* 到件按“到件编号/样品编号”去重，覆盖量用区间并集重新计算，
  提交中断后重试不会把同一笔 0.5 米加两次。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.intervals import (
    Interval,
    format_intervals,
    intersect_intervals,
    merge_intervals,
    parse_intervals,
    parse_range_fields,
    subtract_intervals,
    total_length,
)
from app.store import store

# 岩样作为报告校核证据的基本要求：有钻孔、有钻深、有岩石名称，
# 且未被标记为需要补充。已鉴定/已复核的岩样优先，未明确鉴定但
# 已记录岩性的样品仍按其真实覆盖范围参与核对，覆盖不到的钻深
# 一律留在欠缺区段。
EVIDENCE_STATUSES = {"已鉴定", "已复核", "鉴定完成"}
INELIGIBLE_STATUSES = {"需补充", "作废", "已作废", "无效"}

ORDER_STATUSES = ["待补勘", "补勘中", "部分补齐", "已补齐", "已关闭"]
ORDER_ACTIONS = ["受理补勘", "提交到件", "确认补齐", "关闭补勘"]
ORDER_ACTION_TARGETS = {
    "受理补勘": "补勘中",
    "提交到件": "部分补齐",
    "确认补齐": "已补齐",
    "关闭补勘": "已关闭",
}

ORDER_FIELDS = [
    "补勘单号", "所属项目", "钻孔编号", "报告编号", "报告章节",
    "校核区段(m)", "已签收区段(m)", "缺失区段(m)", "欠缺区段(m)",
    "已补覆盖(m)", "到件次数", "校核回执号", "经办人", "备注说明",
]

REPORT_SEGMENT_FIELDS = [
    "报告编号", "所属项目", "报告章节", "钻孔编号", "校核区段(m)",
    "编写人", "校核人", "审定人", "报告状态", "缺证补勘单号",
    "校核回执号", "已签收区段(m)", "欠缺区段(m)", "办件结果", "备注说明",
]

_ACCEPT_ALL_ALIASES = {
    "全部签收", "已签收", "全部已签收", "校核通过",
}
_ACCEPT_PARTIAL_ALIASES = {
    "部分签收", "部分已签收", "部分留待补齐",
}
_ACCEPT_NONE_ALIASES = {
    "全部留待补齐", "留待补齐", "未签收", "全部待补",
}

_CHECK_ACTIONS = {"提交校核", "办理校核", "校核提交", "提交校核结果", "校核办结"}
_ARRIVAL_ACTIONS = {"提交到件", "登记到件", "补入岩样", "补勘到件", "提交补勘", "办理补勘"}
_ACCEPT_ORDER_ACTIONS = {"受理补勘", "开始补勘", "领取补勘"}
_CLOSE_ORDER_ACTIONS = {"关闭补勘", "结束补勘"}


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _pick(values: dict[str, Any], *names: str) -> str:
    for name in names:
        value = values.get(name)
        if value is not None and _text(value):
            return _text(value)
    return ""


def project_of_borehole(borehole: str) -> str:
    for row in store.rows("borehole_record"):
        if _text(row.get("钻孔编号")) == borehole:
            return _text(row.get("所属项目"))
    return ""


def borehole_of_project(project: str, borehole: str) -> bool:
    return any(
        _text(row.get("钻孔编号")) == borehole and _text(row.get("所属项目")) == project
        for row in store.rows("borehole_record")
    )


def _row_project(row: dict[str, Any]) -> str:
    explicit = _text(row.get("所属项目"))
    if explicit:
        return explicit
    return project_of_borehole(_text(row.get("取样钻孔") or row.get("钻孔编号")))


def sample_interval(row: dict[str, Any]) -> list[Interval]:
    """岩样自身的取样区间，兼容顶/底深、整段文本和起止别名。"""
    return parse_range_fields(
        row.get("取样顶深(m)") or row.get("起始深度(m)") or row.get("起深(m)"),
        row.get("取样底深(m)") or row.get("终止深度(m)") or row.get("止深(m)"),
        interval_value=(
            row.get("取样深度(m)")
            or row.get("取样深度区间(m)")
            or row.get("覆盖区段(m)")
            or row.get("补入区段(m)")
            or row.get("钻深区间(m)")
            or row.get("取样区间(m)")
        ),
    )


def _find_sample(*numbers: str) -> dict[str, Any] | None:
    wanted = {number for number in numbers if number}
    if not wanted:
        return None
    for row in store.rows("rock_sample"):
        if _text(row.get("岩样编号")) in wanted or _text(row.get("样品编号")) in wanted:
            return row
    for row in store.rows("soil_sample"):
        if _text(row.get("样品编号")) in wanted:
            return row
    return None


_DEPTH_RANGE_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:m|米)?\s*(?:-|~|～|—|至)\s*(\d+(?:\.\d+)?)\s*(?:m|米)?"
)


def infer_depth_range(*texts: object) -> list[Interval]:
    """从章节标题或备注里的“19.0-22.0m”推断校核区间。"""
    for text in texts:
        match = _DEPTH_RANGE_RE.search(_text(text))
        if match:
            start, end = float(match.group(1)), float(match.group(2))
            if end > start:
                return [(start, end)]
    return []


def _report_interval(report: dict[str, Any], values: dict[str, Any]) -> list[Interval]:
    merged = dict(report)
    merged.update({key: value for key, value in values.items() if _text(value)})
    explicit = parse_range_fields(
        merged.get("起深(m)") or merged.get("起始深度(m)") or merged.get("校核起深(m)"),
        merged.get("止深(m)") or merged.get("终止深度(m)") or merged.get("校核止深(m)"),
        interval_value=(
            merged.get("校核区段(m)")
            or merged.get("报告区段(m)")
            or merged.get("分段区段(m)")
            or merged.get("鉴定区段(m)")
        ),
    )
    if explicit:
        return explicit
    return infer_depth_range(
        merged.get("报告章节"), merged.get("备注说明"), merged.get("校核范围"))


def _evidence_from_samples(
    project: str,
    borehole: str,
    bounds: list[Interval],
) -> tuple[list[Interval], list[dict[str, Any]], list[dict[str, Any]]]:
    coverage: list[Interval] = []
    used: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for row in store.rows("rock_sample"):
        row_borehole = _text(row.get("取样钻孔") or row.get("钻孔编号"))
        row_intervals = intersect_intervals(sample_interval(row), bounds)
        if not row_intervals:
            continue
        if row_borehole != borehole or _row_project(row) != project:
            excluded.append({
                "岩样编号": _text(row.get("岩样编号") or row.get("样品编号")),
                "取样钻孔": row_borehole,
                "所属项目": _row_project(row),
                "取样深度(m)": format_intervals(row_intervals),
                "原因": "非本报告钻孔/项目，未计入",
            })
            continue
        status = _text(row.get("status") or row.get("状态"))
        if status in INELIGIBLE_STATUSES or not _text(row.get("岩石名称")):
            excluded.append({
                "岩样编号": _text(row.get("岩样编号") or row.get("样品编号")),
                "取样钻孔": row_borehole,
                "所属项目": _row_project(row),
                "取样深度(m)": format_intervals(row_intervals),
                "原因": f"状态为{status or '未鉴定'}或岩性未记录，不能作为校核证据",
            })
            continue
        coverage.extend(row_intervals)
        used.append({
            "岩样编号": _text(row.get("岩样编号") or row.get("样品编号")),
            "取样钻孔": row_borehole,
            "取样深度(m)": format_intervals(row_intervals),
            "状态": status,
        })
    return merge_intervals(coverage), used, excluded


def _orders_for_report(report_id: int) -> list[dict[str, Any]]:
    return [
        row for row in store.rows("supplement_order")
        if int(row.get("_report_id") or 0) == int(report_id)
    ]


def _active_order_for_report(report_id: int, borehole: str) -> dict[str, Any] | None:
    for row in reversed(_orders_for_report(report_id)):
        if _text(row.get("钻孔编号")) == borehole and _text(row.get("status")) != "已关闭":
            return row
    return None


def _arrivals_for_order(order_id: int) -> list[dict[str, Any]]:
    return [
        row for row in store.rows("supplement_arrival")
        if int(row.get("_order_id") or 0) == int(order_id)
    ]


def _arrival_coverage(order_id: int) -> list[Interval]:
    intervals: list[Interval] = []
    for row in _arrivals_for_order(order_id):
        intervals.extend(parse_intervals(row.get("计入区段(m)")))
    return merge_intervals(intervals)


def _order_outstanding(order: dict[str, Any]) -> list[Interval]:
    base = parse_intervals(order.get("缺失区段(m)"))
    if not base:
        base = parse_intervals(order.get("欠缺区段(m)"))
    missing = subtract_intervals(base, _arrival_coverage(int(order.get("id") or 0)))
    return missing


def _next_order_no() -> str:
    return f"BK-{store.next_seq('supplement_order'):04d}"


def _next_receipt_no() -> str:
    return f"XH-{datetime.now():%Y%m}-{store.next_seq('receipt'):04d}"


def _receipt_for_report(report: dict[str, Any]) -> dict[str, Any] | None:
    receipt = report.get("_receipt")
    return dict(receipt) if isinstance(receipt, dict) else None


def _outcome(signed: list[Interval], missing: list[Interval]) -> str:
    if not missing:
        return "全部签收"
    if not signed:
        return "全部留待补齐"
    return "部分签收"


def _linked_arrival_evidence(
    report: dict[str, Any],
    project: str,
    borehole: str,
    bounds: list[Interval],
) -> tuple[list[Interval], list[Interval]]:
    """已关联补勘单中、同一项目同一钻孔的到件，可作为本轮补齐证据。"""
    evidence: list[Interval] = []
    for order in _orders_for_report(int(report.get("id") or 0)):
        if _text(order.get("钻孔编号")) != borehole:
            continue
        if (_text(order.get("所属项目")) or project_of_borehole(borehole)) != project:
            continue
        for arrival in _arrivals_for_order(int(order.get("id") or 0)):
            if _text(arrival.get("取样钻孔")) != borehole:
                continue
            if (_text(arrival.get("所属项目")) or project_of_borehole(borehole)) != project:
                continue
            evidence.extend(intersect_intervals(parse_intervals(arrival.get("计入区段(m)")), bounds))
    return merge_intervals(evidence), merge_intervals(evidence)


def check_report(
    report: dict[str, Any],
    values: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
    """执行报告校核：返回真实签收区段、欠缺钻深和关联补勘单。"""
    values = values or {}
    report_id = int(report.get("id") or 0)
    project = _text(values.get("所属项目")) or _text(report.get("所属项目"))
    borehole = (
        _text(values.get("钻孔编号"))
        or _text(values.get("取样钻孔"))
        or _text(report.get("钻孔编号"))
        or _text(report.get("取样钻孔"))
    )
    bounds = _report_interval(report, values)

    if not borehole:
        return None, "提交校核前需要明确本章对应的钻孔编号", None
    if not project:
        project = project_of_borehole(borehole)
    if not project:
        return None, f"无法确定钻孔 {borehole} 所属项目", None
    if not borehole_of_project(project, borehole):
        return None, f"钻孔 {borehole} 不属于项目 {project}，不能作为本章校核依据", None
    if not bounds:
        return None, "提交校核前需要填写校核区段(m)，例如 19.0-22.0", None

    coverage, used_samples, excluded = _evidence_from_samples(project, borehole, bounds)

    # 已关联补勘单的到件同样是补齐证据；只有确凿到件才进入签收区段。
    linked_order = _active_order_for_report(report_id, borehole)
    arrival_evidence, _ = _linked_arrival_evidence(report, project, borehole, bounds)
    if arrival_evidence:
        coverage = merge_intervals([*coverage, *arrival_evidence])

    signed = intersect_intervals(coverage, bounds)
    missing = subtract_intervals(bounds, signed)
    outcome = _outcome(signed, missing)
    receipt_no = _next_receipt_no()

    order: dict[str, Any] | None = None
    if missing:
        order = linked_order
        if order is None:
            order = {
                "id": max(
                    (int(row.get("id") or 0) for row in store.rows("supplement_order")),
                    default=0,
                ) + 1,
                "status": "待补勘",
                "pending": True,
                "abnormal": True,
                "补勘单号": _next_order_no(),
                "所属项目": project,
                "钻孔编号": borehole,
                "报告编号": _text(report.get("报告编号")),
                "报告章节": _text(report.get("报告章节")),
                "校核区段(m)": format_intervals(bounds)[0]
                if len(bounds) == 1 else "、".join(format_intervals(bounds)),
                "校核回执号": receipt_no,
                "经办人": _text(values.get("经办人")),
                "备注说明": "校核发现岩芯记录不连续，按实际欠缺钻深送回补勘",
                "_report_id": report_id,
                "_created_at": _now(),
            }
            store.rows("supplement_order").append(order)
        order["校核回执号"] = receipt_no
        order["已签收区段(m)"] = "、".join(format_intervals(signed)) or "无"
        order["缺失区段(m)"] = "、".join(format_intervals(missing))
        order["欠缺区段(m)"] = "、".join(format_intervals(missing))
        order["已补覆盖(m)"] = format_number(total_length(_arrival_coverage(int(order["id"]))))
        order["到件次数"] = len(_arrivals_for_order(int(order["id"])))
        if outcome == "部分签收":
            order["status"] = "部分补齐" if _arrival_coverage(int(order["id"])) else "待补勘"
        else:
            order["status"] = "待补勘"
        order["pending"] = True
    if not missing:
        order = linked_order
        if order is not None:
            order["已签收区段(m)"] = "、".join(format_intervals(signed)) or "无"
            order["缺失区段(m)"] = "无"
            order["欠缺区段(m)"] = "无"
            order["status"] = "已补齐"
            order["pending"] = False
            order["abnormal"] = False
            order["校核回执号"] = receipt_no
            order["已补覆盖(m)"] = format_number(total_length(_arrival_coverage(int(order["id"]))))

    signed_text = "、".join(format_intervals(signed)) if signed else "无"
    missing_text = "、".join(format_intervals(missing)) if missing else "无"
    order_no = _text(order.get("补勘单号")) if order else ""
    receipt = {
        "回执号": receipt_no,
        "报告编号": _text(report.get("报告编号")),
        "报告章节": _text(report.get("报告章节")),
        "所属项目": project,
        "钻孔编号": borehole,
        "校核区段(m)": "、".join(format_intervals(bounds)),
        "已签收区段(m)": signed_text,
        "欠缺区段(m)": missing_text,
        "办件结果": outcome,
        "缺证补勘单号": order_no,
        "已签收岩样": used_samples,
        "未计入岩样": excluded,
        "本轮到件证据(m)": "、".join(format_intervals(arrival_evidence)) or "无",
        "说明": (
            "本轮已签收区段已覆盖全部校核范围"
            if outcome == "全部签收"
            else f"已签收 {signed_text}，欠缺 {missing_text}，经办人可持本回执办理补勘"
        ),
        "校核时间": _now(),
    }

    report["钻孔编号"] = borehole
    report["校核区段(m)"] = receipt["校核区段(m)"]
    report["已签收区段(m)"] = signed_text
    report["欠缺区段(m)"] = missing_text
    report["办件结果"] = outcome
    report["校核回执号"] = receipt_no
    report["缺证补勘单号"] = order_no
    report["报告状态"] = "待审定" if not missing else "待补勘"
    report["status"] = "待审定" if not missing else "待补勘"
    report["pending"] = bool(missing)
    report["abnormal"] = bool(missing)
    report["_receipt"] = receipt
    if _text(values.get("校核人")):
        report["校核人"] = _text(values.get("校核人"))

    message = (
        f"校核完成：{outcome}；已签收区段 {signed_text}；欠缺钻深 {missing_text}"
        + (f"；已关联缺证补勘单 {order_no}" if order_no else "")
    )
    return report, message, receipt


def format_number(value: float) -> str:
    return f"{value:.1f}"


def latest_receipt(report: dict[str, Any]) -> dict[str, Any] | None:
    return _receipt_for_report(report)


def _sync_report_with_order(order: dict[str, Any]) -> None:
    """补齐后回写报告：签收范围以补齐证据为准，未补齐的仍留在欠缺里。"""
    report_id = int(order.get("_report_id") or 0)
    report = store.find("survey_report", report_id)
    if report is None:
        return
    order_id = int(order.get("id") or 0)
    base_missing = parse_intervals(order.get("缺失区段(m)"))
    if not base_missing:
        base_missing = parse_intervals(order.get("_missing_base") or "")
    arrivals = _arrival_coverage(order_id)
    remaining = subtract_intervals(base_missing, arrivals)
    bounds = parse_intervals(order.get("校核区段(m)"))
    signed = subtract_intervals(bounds, remaining) if bounds else []

    report["已补签收区段(m)"] = "、".join(format_intervals(intersect_intervals(arrivals, bounds)))
    report["欠缺区段(m)"] = "、".join(format_intervals(remaining)) or "无"
    report["缺证补勘单号"] = _text(order.get("补勘单号"))
    if not remaining:
        report["已签收区段(m)"] = "、".join(format_intervals(signed)) or _text(report.get("已签收区段(m)"))
        report["办件结果"] = "补齐后全部签收"
        report["status"] = "待审定"
        report["报告状态"] = "待审定"
        report["pending"] = False
        report["abnormal"] = False
        report["_supplement_complete"] = True
        receipt = report.get("_receipt")
        if isinstance(receipt, dict):
            receipt["后续补齐区段(m)"] = report["已补签收区段(m)"] or "无"
            receipt["最终签收区段(m)"] = report["已签收区段(m)"]
            receipt["最终欠缺区段(m)"] = "无"
            receipt["补齐后办件结果"] = "补齐后全部签收"
    else:
        report["办件结果"] = "部分签收" if signed else _text(report.get("办件结果"))
        report["status"] = "待补勘"
        report["报告状态"] = "待补勘"
        report["pending"] = True
        report["abnormal"] = True


def order_outstanding(order: dict[str, Any]) -> list[Interval]:
    return _order_outstanding(order)


def order_arrivals(order: dict[str, Any]) -> list[dict[str, Any]]:
    return _arrivals_for_order(int(order.get("id") or 0))


class SupplementOrderService(BaseModuleService):
    MODULE = "supplement_order"
    ENTITY = "缺证补勘单"
    LIST_FIELDS = ORDER_FIELDS
    REQUIRED_FIELDS = ["补勘单号", "所属项目", "钻孔编号", "欠缺区段(m)"]
    STATUS_ORDER = ORDER_STATUSES
    ACTION_RULES = ORDER_ACTION_TARGETS
    NEGATIVE_ACTIONS = []

    # ---- 创建：兼容报告回执自动关联与手工登记 ----
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        normalized = dict(values)
        if not _text(normalized.get("补勘单号")):
            normalized["补勘单号"] = _next_order_no()
        if not _text(normalized.get("所属项目")):
            normalized["所属项目"] = project_of_borehole(_text(normalized.get("钻孔编号")))
        if not _text(normalized.get("欠缺区段(m)")):
            normalized["欠缺区段(m)"] = _text(normalized.get("缺失区段(m)"))
        if not _text(normalized.get("缺失区段(m)")):
            normalized["缺失区段(m)"] = _text(normalized.get("欠缺区段(m)"))
        if not _text(normalized.get("已签收区段(m)")):
            normalized["已签收区段(m)"] = "无"
        if not _text(normalized.get("已补覆盖(m)")):
            normalized["已补覆盖(m)"] = "0.0"
        if not _text(normalized.get("到件次数")):
            normalized["到件次数"] = "0"
        entry, missing = super().create_entry(normalized)
        if entry is not None:
            entry["_missing_base"] = normalized["欠缺区段(m)"]
            entry["_created_at"] = _now()
        return entry, missing

    # ---- 动作：受理、到件、确认补齐 ----
    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        order = store.find(self.MODULE, entry_id)
        if order is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action in _ARRIVAL_ACTIONS:
            return self.submit_arrival(order, values or {})
        if action in _ACCEPT_ORDER_ACTIONS:
            if _text(order.get("status")) == "已补齐":
                return order, "补勘单已补齐，无需重新受理"
            order["status"] = "补勘中"
            order["pending"] = True
            return order, "补勘单已受理，等待补勘到件"
        if action in _CLOSE_ORDER_ACTIONS:
            if _order_outstanding(order):
                order["status"] = "已关闭"
                order["pending"] = False
            else:
                order["status"] = "已补齐"
                order["pending"] = False
            return order, "补勘单已关闭"
        if action == "确认补齐":
            missing = _order_outstanding(order)
            if missing:
                return None, (
                    "仍有欠缺钻深 "
                    + "、".join(format_intervals(missing))
                    + "，未取得补齐证据不能确认补齐"
                )
            order["欠缺区段(m)"] = "无"
            order["status"] = "已补齐"
            order["pending"] = False
            order["abnormal"] = False
            return order, "欠缺区段已全部补齐"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.ENTITY}可执行范围"
        order["status"] = target
        order["pending"] = target != "已关闭"
        return order, f"{self.ENTITY}已{action}"

    def submit_arrival(
        self,
        order: dict[str, Any],
        values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        if _text(order.get("status")) == "已关闭":
            return None, "补勘单已关闭，不能再登记到件"

        arrival_no = _pick(values, "到件编号", "到件单号", "补勘到件号", "到件流水号")
        sample_no = _pick(values, "岩样编号", "样品编号", "补勘样品编号")

        # 幂等：先按到件编号/样品编号查重，重试即使只带了编号，
        # 也直接返回原结果，不会重复累加覆盖量。
        if arrival_no or sample_no:
            for row in _arrivals_for_order(int(order.get("id") or 0)):
                same_arrival = arrival_no and _text(row.get("到件编号")) == arrival_no
                same_sample = sample_no and _text(row.get("样品编号")) == sample_no
                if same_arrival or same_sample:
                    return order, (
                        f"到件 {_text(row.get('到件编号'))} 已登记，重复提交不重复计入覆盖；"
                        f"当前欠缺 {_text(order.get('欠缺区段(m)')) or '无'}"
                    )

        sample = _find_sample(sample_no)
        order_borehole = _text(order.get("钻孔编号"))
        order_project = _text(order.get("所属项目")) or project_of_borehole(order_borehole)

        supplied_borehole = _pick(values, "取样钻孔", "钻孔编号")
        sample_borehole = _text(sample.get("取样钻孔") or sample.get("钻孔编号")) if sample else ""
        borehole = sample_borehole or supplied_borehole
        if sample and supplied_borehole and sample_borehole and supplied_borehole != sample_borehole:
            return None, (
                f"样品 {sample_no} 记录在钻孔 {sample_borehole}，与提交的钻孔 "
                f"{supplied_borehole} 不一致，不能计入本单"
            )
        if not borehole:
            return None, "登记到件需要明确取样钻孔"
        if borehole != order_borehole:
            return None, (
                f"到件钻孔 {borehole} 与本补勘单钻孔 {order_borehole} 不一致；"
                "不能用其他孔的连续采样填补本孔缺口"
            )

        sample_project = _text(sample.get("所属项目")) if sample else ""
        if not sample_project:
            sample_project = project_of_borehole(borehole)
        supplied_project = _pick(values, "所属项目", "项目编号")
        if supplied_project and supplied_project != order_project:
            return None, f"到件所属项目 {supplied_project} 与补勘单项目 {order_project} 不一致"
        if sample_project and sample_project != order_project:
            return None, (
                f"样品 {sample_no or ''} 属于项目 {sample_project}，"
                f"与补勘单项目 {order_project} 不一致"
            )

        intervals = sample_interval(sample) if sample else []
        if not intervals:
            intervals = parse_range_fields(
                values.get("起始深度(m)") or values.get("起深(m)") or values.get("取样顶深(m)"),
                values.get("终止深度(m)") or values.get("止深(m)") or values.get("取样底深(m)"),
                interval_value=(
                    values.get("取样深度(m)")
                    or values.get("覆盖区段(m)")
                    or values.get("补入区段(m)")
                    or values.get("到件区段(m)")
                    or values.get("补勘区段(m)")
                ),
            )
        if not intervals:
            return None, "登记到件需要填写本次覆盖的钻深区间，例如 20.0-20.5"

        arrival_no = arrival_no or f"{order.get('补勘单号')}-{sample_no or 'DJ'}"

        outstanding = _order_outstanding(order)
        contribution = intersect_intervals(intervals, outstanding)
        if not contribution:
            return None, (
                "到件区段 " + "、".join(format_intervals(intervals))
                + " 未覆盖本单任何欠缺钻深；当前欠缺 "
                + ("、".join(format_intervals(outstanding)) or "无")
            )

        arrival = {
            "id": max(
                (int(row.get("id") or 0) for row in store.rows("supplement_arrival")),
                default=0,
            ) + 1,
            "status": "已登记",
            "pending": False,
            "abnormal": False,
            "到件编号": arrival_no,
            "补勘单号": _text(order.get("补勘单号")),
            "样品编号": sample_no,
            "所属项目": order_project,
            "取样钻孔": borehole,
            "原始区段(m)": "、".join(format_intervals(intervals)),
            "计入区段(m)": "、".join(format_intervals(contribution)),
            "计入覆盖(m)": format_number(total_length(contribution)),
            "登记时间": _now(),
            "_order_id": int(order.get("id") or 0),
        }
        store.rows("supplement_arrival").append(arrival)

        missing = _order_outstanding(order)
        covered = _arrival_coverage(int(order.get("id") or 0))
        order["已补覆盖(m)"] = format_number(total_length(covered))
        order["到件次数"] = len(_arrivals_for_order(int(order.get("id") or 0)))
        order["欠缺区段(m)"] = "、".join(format_intervals(missing)) or "无"
        order["已覆盖区段(m)"] = "、".join(format_intervals(covered))
        order["最近到件编号"] = arrival_no
        order["最近到件覆盖(m)"] = arrival["计入覆盖(m)"]
        order["pending"] = bool(missing)
        order["abnormal"] = bool(missing)
        order["status"] = "已补齐" if not missing else "部分补齐"
        _sync_report_with_order(order)
        return order, (
            f"到件 {arrival_no} 已登记：本次实际覆盖 "
            f"{arrival['计入区段(m)']}（{arrival['计入覆盖(m)']} 米）；"
            f"欠缺钻深 {'、'.join(format_intervals(missing)) or '无'}"
        )

    def arrivals(self, entry_id: int) -> list[dict[str, Any]]:
        return _arrivals_for_order(entry_id)


# 兼容多个入口命名，便于从报告侧或补勘侧引用同一套业务逻辑。
SUPPLEMENT_ALIASES = (
    "supplement_order",
    "supplement_order_form",
    "deficiency_supplement",
    "core_supplement",
)


def get_order(entry_id: int) -> dict[str, Any] | None:
    return store.find("supplement_order", entry_id)


def order_receipt(order: dict[str, Any]) -> dict[str, Any]:
    """把补勘单整理成可给经办人复核的回执视图。"""
    missing = _order_outstanding(order)
    arrivals = _arrivals_for_order(int(order.get("id") or 0))
    return {
        "补勘单号": _text(order.get("补勘单号")),
        "校核回执号": _text(order.get("校核回执号")),
        "所属项目": _text(order.get("所属项目")),
        "钻孔编号": _text(order.get("钻孔编号")),
        "报告编号": _text(order.get("报告编号")),
        "报告章节": _text(order.get("报告章节")),
        "校核区段(m)": _text(order.get("校核区段(m)")),
        "已签收区段(m)": _text(order.get("已签收区段(m)")),
        "欠缺区段(m)": "、".join(format_intervals(missing)) or "无",
        "已补覆盖(m)": _text(order.get("已补覆盖(m)")),
        "到件次数": len(arrivals),
        "办件结果": _text(order.get("status")),
        "到件": arrivals,
    }


__all__ = [
    "EVIDENCE_STATUSES", "ORDER_STATUSES", "ORDER_ACTIONS", "ORDER_FIELDS",
    "REPORT_SEGMENT_FIELDS", "SupplementOrderService", "check_report",
    "latest_receipt", "project_of_borehole", "borehole_of_project",
    "get_order", "order_receipt", "sample_interval", "format_number",
    "SUPPLEMENT_ALIASES",
]
