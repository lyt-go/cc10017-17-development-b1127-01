"""缺证补勘业务测试：报告校核按真实钻深签收，缺芯区间转补勘单。

覆盖场景：
  * 同一报告编号下两个可分别校核的孔段；
  * 19-20 / 21-22 米已有岩样，20-21 米缺芯，替代样只覆盖 20-20.5；
  * 其他孔连续采样不能填本孔缺口；
  * 未覆盖的 0.5 米不计入已鉴定整段；
  * 补勘中断后重试，同一笔到件不重复累加覆盖量。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.intervals import (
    format_intervals,
    merge_intervals,
    parse_intervals,
    subtract_intervals,
    total_length,
)
from app.store import Store, store

client = TestClient(app)

REPORT_SEGMENT = 4  # ZK-A1 19.0-22.0m 分段
REPORT_OTHER_SEGMENT = 5  # ZK-A1 38.0-38.5m 分段


@pytest.fixture(autouse=True)
def clean_runtime_rows():
    """每个用例前后把辅助表和报告/岩样记录恢复到初始状态。"""
    tables = ["supplement_order", "supplement_arrival", "survey_report", "rock_sample"]
    snapshot = {name: [dict(row) for row in store.rows(name)] for name in tables}
    if snapshot["supplement_order"]:
        # 种子数据本身不带补勘单；运行期生成的一律从干净状态开始。
        store.rows("supplement_order").clear()
    yield
    for name in tables:
        rows = store.rows(name)
        rows[:] = [dict(row) for row in snapshot[name]]


def check_report(entry_id: int = REPORT_SEGMENT, **values) -> dict:
    payload = {"校核人": "李校核", **values}
    response = client.post(f"/api/survey_report/{entry_id}/check", json={"values": payload})
    assert response.status_code == 200, response.text
    return response.json()


def add_rock_sample(sample_id: str, borehole: str, depth: str, *, approve: bool = True) -> int:
    response = client.post("/api/rock_sample", json={"values": {
        "岩样编号": sample_id,
        "取样钻孔": borehole,
        "岩石名称": "粉质粘土",
        "取样深度(m)": depth,
        "鉴定人": "张工",
    }})
    assert response.json()["ok"] is True, response.text
    entry_id = response.json()["entry"]["id"]
    if approve:
        act = client.post(f"/api/rock_sample/{entry_id}/actions", json={"action": "确认鉴定"})
        assert act.json()["ok"] is True
    return entry_id


def submit_arrival(order_id: int, **values) -> dict:
    response = client.post(
        f"/api/supplement_order/{order_id}/arrivals", json={"values": values})
    if response.status_code != 200:
        return {"ok": False, "detail": response.json().get("detail", "")}
    return response.json()


class TestIntervalMath:
    def test_half_metre_gap_is_not_covered(self):
        assert subtract_intervals(
            parse_intervals("19.0-22.0"),
            parse_intervals("19.0-20.0、21.0-22.0"),
        ) == [(20.0, 21.0)]

    def test_missing_half_metre_returns_false(self):
        assert format_intervals(subtract_intervals(
            [(20.0, 20.5)], [(20.0, 20.4)])) == ["20.4-20.5"]

    def test_duplicate_arrivals_do_not_double_count(self):
        once = merge_intervals(parse_intervals("20.0-20.5"))
        twice = merge_intervals([*once, *parse_intervals("20.0-20.5")])
        assert total_length(once) == 0.5
        assert total_length(twice) == 0.5


class TestReportCheck:
    def test_check_returns_partial_result_and_gap(self):
        result = check_report()
        assert result["ok"] is True
        receipt = result["receipt"]
        assert receipt["办件结果"] == "部分签收"
        assert receipt["已签收区段(m)"] == "19.0-20.0、21.0-22.0"
        assert receipt["欠缺区段(m)"] == "20.0-21.0"
        assert receipt["缺证补勘单号"]

        entry = result["entry"]
        assert entry["status"] == "待补勘"
        assert entry["欠缺区段(m)"] == "20.0-21.0"
        assert entry["缺证补勘单号"] == receipt["缺证补勘单号"]

    def test_other_borehole_sample_not_counted(self):
        receipt = check_report()["receipt"]
        excluded = {item["岩样编号"]: item for item in receipt["未计入岩样"]}
        assert "YS-A2-20" in excluded
        assert "ZK-A2" == excluded["YS-A2-20"]["取样钻孔"]
        # ZK-A2 的 20.0-21.0 不能补 ZK-A1 的缺口。
        assert receipt["欠缺区段(m)"] == "20.0-21.0"

    def test_gap_not_merged_into_whole_section(self):
        result = check_report()
        assert result["entry"]["已签收区段(m)"] != "19.0-22.0"
        assert "20.0" in result["entry"]["欠缺区段(m)"]

    def test_segments_checked_separately(self):
        report = client.get(f"/api/survey_report/{REPORT_SEGMENT}").json()
        assert report["报告编号"] == "BG-PROJ-0001-3"
        segments = client.get(f"/api/survey_report/{REPORT_OTHER_SEGMENT}/segments").json()
        assert len(segments) == 2

        other = check_report(REPORT_OTHER_SEGMENT)
        assert other["receipt"]["办件结果"] == "全部签收"
        assert other["entry"]["status"] == "待审定"

        # 另一个分段的校核不受影响。
        first = client.get(f"/api/survey_report/{REPORT_SEGMENT}").json()
        assert first["status"] == "编写中"
        segments = client.get(f"/api/survey_report/{REPORT_SEGMENT}/segments").json()
        results = {item["id"]: item["办件结果"] for item in segments}
        assert results[REPORT_SEGMENT] == ""
        assert results[REPORT_OTHER_SEGMENT] == "全部签收"

    def test_check_without_borehole_or_range_has_clear_result(self):
        response = client.post("/api/survey_report/1/check", json={"values": {"校核人": "李校核"}})
        assert response.status_code == 400
        assert "钻孔" in response.json()["detail"] or "区段" in response.json()["detail"]

    def test_review_blocked_until_gap_filled(self):
        check_report()
        response = client.post(
            f"/api/survey_report/{REPORT_SEGMENT}/actions",
            json={"action": "审定通过", "values": {}},
        )
        assert response.json()["ok"] is False
        assert "欠缺" in response.json()["message"]


class TestSupplementOrder:
    def test_order_created_from_receipt(self):
        receipt = check_report()["receipt"]
        order_no = receipt["缺证补勘单号"]
        orders = client.get("/api/supplement_order").json()["items"]
        order = next(item for item in orders if item["补勘单号"] == order_no)
        assert order["钻孔编号"] == "ZK-A1"
        assert order["欠缺区段(m)"] == "20.0-21.0"
        assert order["校核回执号"] == receipt["回执号"]

    def test_other_borehole_arrival_rejected(self):
        order_no = check_report()["receipt"]["缺证补勘单号"]
        order_id = client.get("/api/supplement_order").json()["items"][0]["id"]
        assert order_no
        result = submit_arrival(order_id, 到件编号="DJ-X", 样品编号="YS-A2-20")
        assert result["ok"] is False
        assert "ZK-A1" in result["detail"]
        assert "其他孔" in result["detail"]

    def test_half_metre_arrival_then_retry_is_idempotent(self):
        check_report()
        order_id = client.get("/api/supplement_order").json()["items"][0]["id"]
        add_rock_sample("YS-A1-20B", "ZK-A1", "20.0-20.5", approve=False)

        first = submit_arrival(order_id, 到件编号="DJ-001", 岩样编号="YS-A1-20B")
        assert first["ok"] is True
        assert first["entry"]["欠缺区段(m)"] == "20.5-21.0"
        assert first["entry"]["已补覆盖(m)"] == "0.5"
        assert first["entry"]["到件次数"] == 1

        retry = submit_arrival(order_id, 到件编号="DJ-001", 岩样编号="YS-A1-20B")
        assert retry["ok"] is True
        assert retry["entry"]["已补覆盖(m)"] == "0.5"
        assert retry["entry"]["到件次数"] == 1
        assert retry["entry"]["欠缺区段(m)"] == "20.5-21.0"
        arrivals = client.get(f"/api/supplement_order/{order_id}/arrivals").json()
        assert len(arrivals) == 1

    def test_receipt_lists_signed_and_outstanding_depths(self):
        check_report()
        order_id = client.get("/api/supplement_order").json()["items"][0]["id"]
        add_rock_sample("YS-A1-20B", "ZK-A1", "20.0-20.5")
        submit_arrival(order_id, 到件编号="DJ-001", 岩样编号="YS-A1-20B")

        receipt = client.get(f"/api/supplement_order/{order_id}/receipt").json()
        assert receipt["已签收区段(m)"] == "19.0-20.0、21.0-22.0"
        assert receipt["欠缺区段(m)"] == "20.5-21.0"
        assert receipt["已补覆盖(m)"] == "0.5"
        assert receipt["办件结果"] == "部分补齐"

    def test_fill_gap_then_review(self):
        check_report()
        order_id = client.get("/api/supplement_order").json()["items"][0]["id"]
        add_rock_sample("YS-A1-20B", "ZK-A1", "20.0-20.5")
        add_rock_sample("YS-A1-20C", "ZK-A1", "20.5-21.0")
        submit_arrival(order_id, 到件编号="DJ-001", 岩样编号="YS-A1-20B")
        final = submit_arrival(order_id, 到件编号="DJ-002", 岩样编号="YS-A1-20C")
        assert final["entry"]["欠缺区段(m)"] == "无"
        assert final["entry"]["status"] == "已补齐"

        report = client.get(f"/api/survey_report/{REPORT_SEGMENT}").json()
        assert report["欠缺区段(m)"] == "无"
        assert report["status"] == "待审定"

        review = client.post(
            f"/api/survey_report/{REPORT_SEGMENT}/actions",
            json={"action": "审定通过", "values": {}},
        )
        assert review.json()["ok"] is True

    def test_recheck_uses_existing_arrivals(self):
        check_report()
        order_id = client.get("/api/supplement_order").json()["items"][0]["id"]
        add_rock_sample("YS-A1-20B", "ZK-A1", "20.0-20.5")
        submit_arrival(order_id, 到件编号="DJ-001", 岩样编号="YS-A1-20B")

        result = check_report()
        assert result["receipt"]["已签收区段(m)"] == "19.0-20.5、21.0-22.0"
        assert result["receipt"]["欠缺区段(m)"] == "20.5-21.0"


def test_auxiliary_modules_do_not_change_catalog():
    assert len(store.module_names()) == 18
    assert client.get("/api/health").json()["modules"] == 18
    assert store.auxiliary_module_names() == ["supplement_order", "supplement_arrival"]
