"""钻深区间运算：缺证补勘只按真实覆盖的钻深计算，不把未覆盖段并入整段。

区间统一使用 ``(起深, 止深)`` 的浮点二元组，单位米。所有对外展示的
区间都保留一位小数，例如 ``20.0-20.5``。合并、求差和求交都先做排序
与去重，因此同一笔到件重复提交也不会把覆盖量累计两次。
"""
from __future__ import annotations

import re
from typing import Iterable

Interval = tuple[float, float]

_EPS = 1e-9
# 钻深不会为负数，因此不把区间分隔符“-”读成负号：19.0-22.0 是两个数。
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")


def parse_number(value: object) -> float | None:
    """从“20”“20.0m”“20 米”等文本里取出第一个数值。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = _NUMBER_RE.search(str(value))
    return float(match.group()) if match else None


def parse_interval(value: object) -> Interval | None:
    """解析“20.0-20.5”“20 至 21”“20.0～20.5m”等区间文本。"""
    if value is None:
        return None
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        start = parse_number(value[0])
        end = parse_number(value[1])
        return _checked(start, end)
    numbers = [float(item) for item in _NUMBER_RE.findall(str(value))]
    if len(numbers) < 2:
        return None
    return _checked(numbers[0], numbers[1])


def parse_intervals(value: object) -> list[Interval]:
    """解析可能由顿号、分号、“及/和”或换行分隔的多段区间。"""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        # 纯数字的二元组视为一个区间；其余逐项解析，避免把
        # ["19.0-20.0", "21.0-22.0"] 误读成 19 到 21。
        if len(value) == 2 and all(
            isinstance(item, (int, float)) and not isinstance(item, bool)
            for item in value
        ):
            interval = parse_interval(value)
            return [interval] if interval else []
        result: list[Interval] = []
        for item in value:
            result.extend(parse_intervals(item))
        return merge_intervals(result)
    text = str(value)
    parts = [part for part in re.split(r"[;；、\n及和，,]+", text) if part.strip()]
    result = []
    for part in parts:
        interval = parse_interval(part)
        if interval:
            result.append(interval)
    return merge_intervals(result)


def parse_range_fields(
    start_value: object,
    end_value: object,
    *,
    interval_value: object = None,
) -> list[Interval]:
    """优先读取起深/止深两列，缺失时再解析整段区间文本。"""
    start = parse_number(start_value)
    end = parse_number(end_value)
    if start is not None and end is not None and end > start:
        return [(start, end)]
    return parse_intervals(interval_value)


def _checked(start: float | None, end: float | None) -> Interval | None:
    if start is None or end is None:
        return None
    if end - start <= _EPS:
        return None
    return (start, end)


def fmt_number(value: float) -> str:
    """统一展示成一位小数，0.5 米也明确显示为 0.5。"""
    return f"{value:.1f}"


def format_interval(interval: Interval) -> str:
    start, end = interval
    return f"{fmt_number(start)}-{fmt_number(end)}"


def format_intervals(intervals: Iterable[Interval]) -> list[str]:
    return [format_interval(item) for item in merge_intervals(intervals)]


def merge_intervals(intervals: Iterable[Interval]) -> list[Interval]:
    cleaned = sorted(
        (float(start), float(end))
        for start, end in intervals
        if float(end) - float(start) > _EPS
    )
    merged: list[Interval] = []
    for start, end in cleaned:
        if not merged or start > merged[-1][1] + _EPS:
            merged.append((start, end))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
    return merged


def clip_intervals(intervals: Iterable[Interval], bounds: Iterable[Interval]) -> list[Interval]:
    """把区间裁到给定范围之内，范围之外的部分不计入覆盖。"""
    clipped: list[Interval] = []
    bounds_list = merge_intervals(bounds)
    for start, end in merge_intervals(intervals):
        for low, high in bounds_list:
            left = max(start, low)
            right = min(end, high)
            if right - left > _EPS:
                clipped.append((left, right))
    return merge_intervals(clipped)


def subtract_intervals(base: Iterable[Interval], cover: Iterable[Interval]) -> list[Interval]:
    """返回 base 中没有被 cover 覆盖的部分。"""
    remaining = merge_intervals(base)
    for cover_start, cover_end in merge_intervals(cover):
        next_remaining: list[Interval] = []
        for start, end in remaining:
            if cover_end <= start + _EPS or cover_start >= end - _EPS:
                next_remaining.append((start, end))
                continue
            if cover_start > start + _EPS:
                next_remaining.append((start, min(cover_start, end)))
            if cover_end < end - _EPS:
                next_remaining.append((max(cover_end, start), end))
        remaining = next_remaining
    return merge_intervals(remaining)


def intersect_intervals(left: Iterable[Interval], right: Iterable[Interval]) -> list[Interval]:
    right_list = merge_intervals(right)
    result: list[Interval] = []
    for start, end in merge_intervals(left):
        for low, high in right_list:
            low_bound = max(start, low)
            high_bound = min(end, high)
            if high_bound - low_bound > _EPS:
                result.append((low_bound, high_bound))
    return merge_intervals(result)


def total_length(intervals: Iterable[Interval]) -> float:
    return round(sum(end - start for start, end in merge_intervals(intervals)), 6)


def intervals_cover(container: Iterable[Interval], target: Iterable[Interval]) -> bool:
    """判断 container 是否完整覆盖 target；缺 0.5 米也返回 False。"""
    return not subtract_intervals(target, container)
