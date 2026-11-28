"""勘察报告领域服务：提交校核时按真实钻深签收，缺证部分转缺证补勘单。"""
from __future__ import annotations

import re
from typing import Any

from app.services.base import BaseModuleService
from app.services.supplement_order import (
    _CHECK_ACTIONS,
    _text,
    check_report,
    latest_receipt,
)
from app.store import store

# 报告里保留的业务字段：通用列表字段之外，校核需要钻孔和钻深区间。
EXTRA_FIELDS = [
    "钻孔编号", "校核区段(m)", "缺证补勘单号", "校核回执号",
    "已签收区段(m)", "欠缺区段(m)", "办件结果",
]

_HANDOVER_ACTIONS = {"接手校核", "受理校核", "领取校核", "开始校核"}
_REVIEW_ACTIONS = {"审定通过"}
_PUBLISH_ACTIONS = {"批准发布"}


def _infer_borehole(*texts: object) -> str:
    """从备注或章节文字里识别本报告引用的钻孔编号。"""
    known = [_text(row.get("钻孔编号")) for row in store.rows("borehole_record")]
    for text in texts:
        value = _text(text)
        if not value:
            continue
        if value in known:
            return value
        match = re.search(r"[A-Z]{1,4}-?[A-Z]?\d+[A-Za-z0-9-]*", value)
        if match and match.group() in known:
            return match.group()
        for borehole in known:
            if borehole and borehole in value:
                return borehole
    return ""


class SurveyReportService(BaseModuleService):
    MODULE = "survey_report"
    ENTITY = "报告编制"
    LIST_FIELDS = ["报告编号", "所属项目", "报告章节", "编写人", "校核人", "审定人", "报告状态", "备注说明"]
    REQUIRED_FIELDS = ["报告编号", "所属项目", "报告章节"]
    STATUS_ORDER = ["编写中", "待校核", "待补勘", "待审定", "已发布"]
    ACTION_RULES = {"提交校核": "待校核", "审定通过": "待审定", "批准发布": "已发布"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is None:
            return entry, missing
        for field in EXTRA_FIELDS:
            if field in values:
                entry[field] = values.get(field)
        borehole = _text(values.get("钻孔编号") or values.get("取样钻孔"))
        if not borehole:
            borehole = _infer_borehole(
                values.get("备注说明"), values.get("报告章节"), values.get("报告编号"))
        if borehole:
            entry["钻孔编号"] = borehole
        if not _text(entry.get("校核区段(m)")):
            depth = values.get("校核区段(m)") or values.get("鉴定区段(m)") or values.get("报告区段(m)")
            if not depth and values.get("起深(m)") and values.get("止深(m)"):
                depth = f"{values.get('起深(m)')}-{values.get('止深(m)')}"
            if depth:
                entry["校核区段(m)"] = depth
        return entry, missing

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        report = store.find(self.MODULE, entry_id)
        if report is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        values = values or {}

        # 未接手本章的校核员直接提交校核时，按提交人接手并办结一次，
        # 不能只留下“待校核”而没有可看的办件结果。
        if action in _CHECK_ACTIONS and _text(values.get("校核人")):
            report["校核人"] = _text(values.get("校核人"))
            report["_handover"] = True

        # 本章区段缺失时，先尝试从章节标题（如“ZK-A1 19.0-22.0m”）
        # 或备注中识别钻孔和钻深，避免校核只留下无结果的“待校核”。
        if action in _CHECK_ACTIONS and not _text(report.get("钻孔编号")):
            borehole = _infer_borehole(report.get("备注说明"), report.get("报告章节"))
            if borehole:
                report["钻孔编号"] = borehole
        if action in _CHECK_ACTIONS and not _text(report.get("校核区段(m)")):
            from app.services.supplement_order import infer_depth_range
            from app.services.intervals import format_intervals

            inferred = infer_depth_range(report.get("报告章节"), report.get("备注说明"))
            if inferred:
                report["校核区段(m)"] = "、".join(format_intervals(inferred))

        if action in _HANDOVER_ACTIONS:
            checker = _text(values.get("校核人") or values.get("经办人"))
            if checker:
                report["校核人"] = checker
            report["status"] = "待校核"
            report["报告状态"] = "待校核"
            report["pending"] = True
            report["_handover"] = True
            return report, (
                f"校核员{checker or ''}已接手本章，校核区段 "
                f"{_text(report.get('校核区段(m)')) or '待填写'}"
            )

        if action in _CHECK_ACTIONS:
            result, message, _receipt = check_report(report, values)
            if result is None:
                return None, message
            return result, message

        if action in _REVIEW_ACTIONS:
            if not self._checked_complete(report):
                return None, (
                    "本章仍有欠缺钻深 "
                    + (_text(report.get("欠缺区段(m)")) or "未明确")
                    + "，未取得补齐证据不能作为已复核的完整依据"
                )
            report["status"] = "待审定"
            report["报告状态"] = "待审定"
            report["pending"] = True
            report["abnormal"] = False
            report["审定人"] = _text(values.get("审定人")) or _text(report.get("审定人"))
            return report, "本章校核范围已全部签收，进入待审定"

        if action in _PUBLISH_ACTIONS:
            if not self._checked_complete(report):
                return None, "本章尚有欠缺钻深未补齐，不能批准发布"
            report["status"] = "已发布"
            report["报告状态"] = "已发布"
            report["pending"] = False
            report["abnormal"] = False
            report["审定人"] = _text(values.get("审定人")) or _text(report.get("审定人"))
            return report, "报告已批准发布"

        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.ENTITY}可执行范围"
        report["status"] = target
        report["报告状态"] = target
        report["pending"] = target != "已发布"
        return report, f"{self.ENTITY}已{action}"

    def submit_check(
        self,
        report: dict[str, Any],
        values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        result, message, _receipt = check_report(report, values)
        if result is None:
            return None, message
        return result, message

    @staticmethod
    def _checked_complete(report: dict[str, Any]) -> bool:
        if report.get("_supplement_complete"):
            return True
        if report.get("_receipt"):
            return report.get("办件结果") in {"全部签收", "补齐后全部签收"}
        return True

    def receipt(self, entry_id: int) -> dict[str, Any] | None:
        report = store.find(self.MODULE, entry_id)
        return latest_receipt(report) if report else None

    def segments(self, report_number: str) -> list[dict[str, Any]]:
        """同一报告编号下的全部分段，用于核对哪些分段已分别签收。"""
        segments = [
            row for row in store.rows(self.MODULE)
            if _text(row.get("报告编号")) == report_number
        ]
        return [
            {
                "id": row.get("id"),
                "报告章节": row.get("报告章节"),
                "钻孔编号": _text(row.get("钻孔编号")),
                "校核区段(m)": _text(row.get("校核区段(m)")),
                "办件结果": _text(row.get("办件结果")),
                "已签收区段(m)": _text(row.get("已签收区段(m)")),
                "欠缺区段(m)": _text(row.get("欠缺区段(m)")),
                "缺证补勘单号": _text(row.get("缺证补勘单号")),
                "校核回执号": _text(row.get("校核回执号")),
                "status": row.get("status"),
            }
            for row in segments
        ]
