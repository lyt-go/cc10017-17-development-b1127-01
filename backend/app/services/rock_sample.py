"""岩样鉴定领域服务：取样深度参与缺证补勘的覆盖核对。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.intervals import format_intervals, parse_range_fields


class RockSampleService(BaseModuleService):
    MODULE = "rock_sample"
    ENTITY = "岩样档案"
    LIST_FIELDS = ["岩样编号", "取样钻孔", "取样深度(m)", "岩石名称", "风化程度", "RQD指标", "鉴定人", "鉴定日期", "备注说明"]
    REQUIRED_FIELDS = ["岩样编号", "取样钻孔", "岩石名称"]
    STATUS_ORDER = ["待鉴定", "已鉴定", "已复核", "需补充"]
    ACTION_RULES = {"确认鉴定": "已鉴定", "提交复核": "已复核", "补充信息": "需补充"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        normalized = dict(values)
        if not str(normalized.get("取样深度(m)") or "").strip():
            intervals = parse_range_fields(
                normalized.get("取样顶深(m)") or normalized.get("起深(m)"),
                normalized.get("取样底深(m)") or normalized.get("止深(m)"),
                interval_value=(
                    normalized.get("取样深度区间(m)")
                    or normalized.get("覆盖区段(m)")
                    or normalized.get("取样区间(m)")
                ),
            )
            if intervals:
                normalized["取样深度(m)"] = "、".join(format_intervals(intervals))
        entry, missing = super().create_entry(normalized)
        if entry is None:
            return entry, missing
        for field in ("所属项目", "取样顶深(m)", "取样底深(m)", "覆盖区段(m)"):
            if field in normalized:
                entry[field] = normalized.get(field)
        return entry, missing
