"""内存数据仓库：给每个业务模块准备一份可筛选、可流转的示例数据。

真实项目里这里会换成数据库访问层；当前实现只依赖标准库，保证克隆下来就能起。
"""
from __future__ import annotations

from typing import Any

from app.seed import SEED_ROWS

# 缺证补勘单是为勘察报告校核服务的辅助业务对象，有独立的办理入口，
# 但不并入原有 18 个通用业务模块的总数与跨模块统计。
AUXILIARY_MODULES = ("supplement_order", "supplement_arrival")


class Store:
    def __init__(self) -> None:
        self._tables: dict[str, list[dict[str, Any]]] = {
            name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()
        }
        for name in AUXILIARY_MODULES:
            self._tables[name] = []
        self.counters: dict[str, int] = {}

    def next_seq(self, name: str) -> int:
        """单调递增的业务流水号，重试时也不会回退。"""
        self.counters[name] = self.counters.get(name, 0) + 1
        return self.counters[name]

    def module_names(self) -> list[str]:
        return sorted(name for name in self._tables if name not in AUXILIARY_MODULES)

    def auxiliary_module_names(self) -> list[str]:
        return [name for name in AUXILIARY_MODULES if name in self._tables]

    def rows(self, module: str) -> list[dict[str, Any]]:
        return self._tables.setdefault(module, [])

    def find(self, module: str, entry_id: int) -> dict[str, Any] | None:
        for row in self.rows(module):
            if int(row.get("id", 0)) == entry_id:
                return row
        return None

    def overview(self) -> dict[str, object]:
        modules: list[dict[str, object]] = []
        for name in self.module_names():
            rows = self.rows(name)
            modules.append({
                "name": name,
                "created": len(rows),
                "pending": sum(1 for row in rows if row.get("pending")),
                "abnormal": sum(1 for row in rows if row.get("abnormal")),
            })
        cards = [
            {"label": "业务模块", "value": len(modules)},
            {"label": "今日新增", "value": sum(int(item["created"]) for item in modules)},
            {"label": "待处理", "value": sum(int(item["pending"]) for item in modules)},
            {"label": "异常量", "value": sum(int(item["abnormal"]) for item in modules)},
        ]
        return {"cards": cards, "modules": modules}


store = Store()
