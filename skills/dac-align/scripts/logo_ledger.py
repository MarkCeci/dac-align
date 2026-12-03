#!/usr/bin/env python3
"""Validate an explicit per-logo JSON ledger and render a Chinese Markdown report.

Example input (all relative paths are resolved against the JSON file directory):
{
  "title": "Logo 检查",
  "items": [{
    "id": "slide-1-logo-1", "file": "deck.pptx", "page": 1,
    "location": "背景板", "bbox": [710, 205, 398, 50],
    "logo_master": "approved-master.svg", "scene": "带纹理的平面",
    "status": "passed", "reason": "",
    "evidence": {"before": "before.png", "cleaned": "cleaned.png",
                 "final": "final.png"},
    "checks": {"actual_size": true, "zoom": true, "context": true,
               "master_shape": true, "final_file": true},
    "uses": [{"file": "deck.pptx", "page": 25, "location": "封底",
              "final_view": "page25.png", "checks": {
                 "actual_size": true, "zoom": true, "final_file": true}}]
  }]
}

Allowed statuses: passed (修复并检查), unchanged (检查后无需修复),
needs_fix (待修复), needs_review (待核实), unprocessed (未处理).
Passed and unchanged require explicitly asserted visual checks and existing before/final
evidence; passed additionally requires cleaned evidence or a cleaning_not_needed_reason.
An evidence file's presence and a true flag do not prove that a person or model actually
inspected the result: this tool validates documentation, not appearance or logo identity.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Any


STATUSES = {
    "passed": "已修正并检查",
    "unchanged": "已检查，无需修正",
    "needs_fix": "待修复",
    "needs_review": "待核实",
    "unprocessed": "未处理",
}
CHECKS = ("actual_size", "zoom", "context", "master_shape", "final_file")
USE_CHECKS = ("actual_size", "zoom", "final_file")


class LedgerError(ValueError):
    pass


def nonempty(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LedgerError(f"{label} 必须是非空字符串")
    return value.strip()


def existing_file(value: Any, label: str, root: Path) -> str:
    raw = nonempty(value, label)
    path = Path(raw).expanduser()
    path = path if path.is_absolute() else root / path
    if not path.is_file():
        raise LedgerError(f"{label} 文件不存在或不可读取：{path}")
    return raw


def page_number(value: Any, label: str) -> None:
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 1):
        raise LedgerError(f"{label} 必须为从 1 开始的页码，或省略")


def verify_checks(value: Any, names: tuple[str, ...], label: str) -> None:
    if not isinstance(value, dict):
        raise LedgerError(f"{label} 必须为对象，明确记录视觉检查")
    for name in names:
        if value.get(name) is not True:
            raise LedgerError(f"{label}.{name} 必须明确为 true")


def validate(data: Any, root: Path) -> list[dict[str, Any]]:
    if not isinstance(data, dict) or not isinstance(data.get("items"), list) or not data["items"]:
        raise LedgerError("台账必须包含非空 items 数组")
    seen: set[str] = set()
    for i, item in enumerate(data["items"], 1):
        label = f"items[{i}]"
        if not isinstance(item, dict):
            raise LedgerError(f"{label} 必须是对象")
        ident = nonempty(item.get("id"), f"{label}.id")
        if ident in seen:
            raise LedgerError(f"{label}.id 重复：{ident}")
        seen.add(ident)
        existing_file(item.get("file"), f"{label}.file", root)
        nonempty(item.get("location"), f"{label}.location")
        nonempty(item.get("scene"), f"{label}.scene")
        page_number(item.get("page"), f"{label}.page")
        status = item.get("status")
        if not isinstance(status, str) or status not in STATUSES:
            raise LedgerError(f"{label}.status 无效，允许值：{', '.join(STATUSES)}")
        svg = item.get("logo_master")
        if svg:
            existing_file(svg, f"{label}.logo_master", root)
        if status in {"passed", "unchanged"} and not svg:
            raise LedgerError(f"{label}.logo_master 是通过或无需修正项目的必填项")
        if status in {"needs_fix", "needs_review", "unprocessed"}:
            nonempty(item.get("reason"), f"{label}.reason")
        bbox = item.get("bbox")
        if bbox is not None and (
            not isinstance(bbox, list) or len(bbox) != 4
            or any(isinstance(n, bool) or not isinstance(n, (int, float)) or not math.isfinite(n) for n in bbox)
            or bbox[0] < 0 or bbox[1] < 0 or bbox[2] <= 0 or bbox[3] <= 0
        ):
            raise LedgerError(f"{label}.bbox 应为 [x, y, 宽, 高]，左上坐标非负且宽高大于 0")
        evidence = item.get("evidence", {})
        if not isinstance(evidence, dict):
            raise LedgerError(f"{label}.evidence 必须为对象")
        if item.get("checks") is not None and not isinstance(item["checks"], dict):
            raise LedgerError(f"{label}.checks 必须为对象")
        for key in ("before", "cleaned", "final"):
            if evidence.get(key):
                existing_file(evidence[key], f"{label}.evidence.{key}", root)
        if status in {"passed", "unchanged"}:
            for key in ("before", "final"):
                existing_file(evidence.get(key), f"{label}.evidence.{key}", root)
            verify_checks(item.get("checks"), CHECKS, f"{label}.checks")
        if status == "passed" and not evidence.get("cleaned"):
            nonempty(item.get("cleaning_not_needed_reason"), f"{label}.cleaning_not_needed_reason")
        uses = item.get("uses", [])
        if not isinstance(uses, list):
            raise LedgerError(f"{label}.uses 必须是数组")
        for j, use in enumerate(uses, 1):
            tag = f"{label}.uses[{j}]"
            if not isinstance(use, dict):
                raise LedgerError(f"{tag} 必须是对象")
            existing_file(use.get("file"), f"{tag}.file", root)
            page_number(use.get("page"), f"{tag}.page")
            nonempty(use.get("location"), f"{tag}.location")
            if use.get("checks") is not None and not isinstance(use["checks"], dict):
                raise LedgerError(f"{tag}.checks 必须为对象")
            if use.get("final_view"):
                existing_file(use["final_view"], f"{tag}.final_view", root)
            if status in {"passed", "unchanged"}:
                existing_file(use.get("final_view"), f"{tag}.final_view", root)
                verify_checks(use.get("checks"), USE_CHECKS, f"{tag}.checks")
    return data["items"]


def cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def describe_place(item: dict[str, Any]) -> str:
    page = f"第 {item['page']} 页 / " if item.get("page") else ""
    box = f"；坐标 {item['bbox']}" if item.get("bbox") else ""
    return f"{page}{item['location']}{box}"


def render(data: dict[str, Any], items: list[dict[str, Any]]) -> str:
    title = cell(data.get("title", "Logo 检查台账"))
    counts = Counter(i["status"] for i in items)
    lines = [f"# {title}", "", "本报告按台账中明确填写的信息生成。相对路径以台账 JSON 所在目录为准。证据存在与检查标记不等于自动证明视觉效果或 Logo 身份正确。", ""]
    lines += ["、".join(f"{STATUSES[s]}：{counts[s]}" for s in STATUSES if counts[s]), "", "| 编号 | 文件 | 位置 | 场景 | 用户 Logo 原稿 | 状态 | 原因或说明 |", "|---|---|---|---|---|---|---|"]
    for item in items:
        lines.append("| " + " | ".join(cell(x) for x in (
            item["id"], item["file"], describe_place(item), item["scene"],
            item.get("logo_master", "未确定"), STATUSES[item["status"]], item.get("reason", "—"),
        )) + " |")
    lines.extend(["", "## 证据与共享使用位置", ""])
    for item in items:
        lines.extend([f"### {cell(item['id'])}", ""])
        evidence = item.get("evidence", {})
        for key, name in (("before", "原图"), ("cleaned", "去除旧标后的底图"), ("final", "最终效果")):
            if evidence.get(key):
                lines.append(f"- {name}：`{cell(evidence[key])}`")
        if item.get("cleaning_not_needed_reason"):
            lines.append(f"- 无需去字底图的原因：{cell(item['cleaning_not_needed_reason'])}")
        for use in item.get("uses", []):
            review = "已记录最终视觉检查" if all(use.get("checks", {}).get(k) is True for k in USE_CHECKS) else "未记录完整视觉检查"
            evidence_path = use.get("final_view", "未提供")
            lines.append(f"- 共享使用：{cell(use['file'])} / {cell(describe_place(use))}；{review}；最终页面证据：`{cell(evidence_path)}`")
        if not evidence and not item.get("uses") and not item.get("cleaning_not_needed_reason"):
            lines.append("- 未提供证据。")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="校验逐处 Logo 检查 JSON 台账，并生成中文 Markdown 报告；工具只检查记录与证据路径，不自动判断视觉质量。",
        epilog="状态：passed、unchanged、needs_fix、needs_review、unprocessed。输入字段与 JSON 示例见脚本开头。",
    )
    parser.add_argument("ledger", type=Path, help="逐处台账 JSON 文件，内部相对路径相对于该 JSON 所在目录")
    parser.add_argument("-o", "--output", type=Path, help="新建 Markdown 输出文件（不覆盖已有文件）；不指定则输出到 stdout")
    args = parser.parse_args()
    try:
        data = json.loads(args.ledger.read_text(encoding="utf-8"))
        items = validate(data, args.ledger.resolve().parent)
        result = render(data, items)
        if args.output:
            if args.output.resolve() == args.ledger.resolve():
                raise LedgerError("输出路径不能覆盖输入 JSON 台账")
            with args.output.open("x", encoding="utf-8") as target:
                target.write(result)
        else:
            print(result)
    except (OSError, json.JSONDecodeError, LedgerError) as exc:
        print(f"台账校验失败：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
