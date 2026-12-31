"""Manage the local log and disposable cache for one Xiumi layout run."""

import argparse
from collections import Counter
import json
import re
import shutil
import stat
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


BROWSER_STAGES = {"open", "describe", "inspect", "snapshot", "clone", "apply", "batch", "rollback"}
BROWSER_METRICS = {
    "paperRoots", "editorDesks", "canvasGroups", "modelGroups",
    "sourceIndex", "start", "removeCount", "insertCount", "rangeCount",
}
STATUS = ("start", "ok", "error", "skipped")
CACHE_NAME = "cache"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def append_entries(path, entries):
    if not path.is_file():
        raise ValueError("日志文件不存在，请先运行 start")
    with path.open("a", encoding="utf-8", newline="\n") as output:
        for entry in entries:
            output.write(json.dumps(entry, ensure_ascii=False) + "\n")


def finish_run(log):
    directory = log.parent.resolve(strict=True)
    if (log.name != "run.jsonl" or not directory.name.startswith("xiumi-layout-")
            or log.resolve(strict=True) != directory / log.name):
        raise ValueError("请使用本次 start 返回的日志路径")
    with log.open(encoding="utf-8") as source:
        first_line = source.readline()
    initial = json.loads(first_line) if first_line else {}
    if (not isinstance(initial, dict) or initial.get("source") != "agent"
            or initial.get("stage") != "run" or initial.get("status") != "start"
            or initial.get("cache") != CACHE_NAME):
        raise ValueError("此日志没有由 start 创建的任务缓存")

    cache = directory / CACHE_NAME
    try:
        info = cache.lstat()
    except FileNotFoundError:
        return "skipped", "本次任务缓存已清理"
    is_reparse_point = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    if not stat.S_ISDIR(info.st_mode) or is_reparse_point or cache.resolve(strict=True) != cache:
        raise ValueError("任务缓存路径已变化，请保留现有文件并检查目录")
    if (cache / "mcp-pending.json").exists():
        raise ValueError("MCP_PENDING 槽位提交尚未核实，请保留本次缓存并执行 mcp_verify")
    shutil.rmtree(cache)
    return "ok", "已清理本次任务缓存"


def clean_browser_event(event):
    if not isinstance(event, dict):
        raise ValueError("浏览器日志条目必须为对象")
    event_id = event.get("id", "")
    stage = event.get("stage")
    status = event.get("status")
    stamp = event.get("time", "")
    if (not isinstance(event_id, str) or not re.fullmatch(r"[0-9a-f-]{36}-[1-9][0-9]*", event_id)
            or not isinstance(stage, str) or stage not in BROWSER_STAGES or status not in ("ok", "error")
            or not isinstance(stamp, str)
            or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z", stamp)):
        raise ValueError("浏览器日志条目格式有误，请导出 XiumiBatch.log() 返回的完整数组")
    entry = {"id": event_id, "time": stamp, "source": "browser", "stage": stage, "status": status}
    code = event.get("code")
    if isinstance(code, str) and re.fullmatch(r"[A-Z][A-Z_0-9]{0,63}", code):
        entry["code"] = code
    source_metrics = event.get("metrics")
    if isinstance(source_metrics, dict):
        entry["metrics"] = {key: value for key, value in source_metrics.items()
                            if key in BROWSER_METRICS and (type(value) is int or value is None)}
    return entry


def import_browser(log, incoming):
    """Merge validated batch events, including repeated snapshots of a live tab."""
    if not isinstance(incoming, list):
        raise ValueError("浏览器日志必须是 JSON 数组")
    recorded = {json.loads(line).get("id") for line in log.read_text(encoding="utf-8").splitlines()}
    entries = []
    for item in incoming:
        entry = clean_browser_event(item)
        if entry["id"] not in recorded:
            entries.append(entry)
            recorded.add(entry["id"])
    append_entries(log, entries)
    return len(entries)


def timing_report(log):
    """Summarize one job. Union overlapping method times and keep untimed gaps separate."""
    spans, calls, errors = [], [], Counter()
    stages = {}
    with log.open(encoding="utf-8") as stream:
        for line in stream:
            event = json.loads(line)
            if event.get("source") != "agent":
                continue
            when = datetime.fromisoformat(event["time"].replace("Z", "+00:00"))
            end = round(when.timestamp() * 1000)
            stage, status = event["stage"], event["status"]
            duration = event.get("elapsed_ms")
            if status == "error":
                errors[(stage, event.get("code") or event.get("error") or "unknown")] += 1
            if type(duration) is int and duration >= 0:
                calls.append({"stage":stage, "status":status, "ms":duration})
                stages.setdefault(stage, []).append((end-duration,end))
            else:
                duration = 0
            spans.append((end-duration, end, f"{stage}.{status}"))
    if not spans:
        raise ValueError("没有可统计的排版阶段")
    start = cursor = min(s[0] for s in spans)
    previous, gaps = "run.start", []
    for begin, end, label in sorted(spans):
        if begin > cursor:
            gaps.append({"after":previous, "before":label, "ms":begin-cursor})
        if end >= cursor:
            cursor, previous = end, label
    outside = sum(gap["ms"] for gap in gaps)
    def longest(rows):
        return sorted(rows, key=lambda r: r["ms"], reverse=True)[:5]

    def merged_ms(intervals):
        elapsed, last = 0, start
        for begin, end in sorted(intervals):
            elapsed += max(0,end-max(last,begin))
            last = max(last,end)
        return elapsed

    timed = cursor-start-outside
    phone = merged_ms(stages.get("preview_capture", ()))
    return {"wall_ms":cursor-start, "timed_ms":timed, "untimed_ms":outside,
            "preview_ms":phone, "outside_preview_ms":timed-phone,
            "stage_ms":{stage:merged_ms(intervals) for stage,intervals in stages.items()},
            "longest_calls":longest(calls), "longest_gaps":longest(gaps),
            "errors":[{"stage":s, "code":c, "count":n} for (s,c),n in errors.most_common()]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    start = commands.add_parser("start")
    start.add_argument("--dir", type=Path, help="Writable parent directory for this run")
    note = commands.add_parser("note")
    note.add_argument("log", type=Path)
    note.add_argument("stage")
    note.add_argument("status", choices=STATUS)
    note.add_argument("--code")
    note.add_argument("--detail")
    browser = commands.add_parser("import-browser")
    browser.add_argument("log", type=Path)
    browser.add_argument("events", help="UTF-8 JSON file or - for standard input")
    report = commands.add_parser("report", help="统计单次耗时、未计时间隔和重复错误，无需保留缓存")
    report.add_argument("log", type=Path)
    finish = commands.add_parser("finish", help="Clean the completed run's disposable cache")
    finish.add_argument("log", type=Path)
    args = parser.parse_args()

    try:
        if args.action == "start":
            try:
                if args.dir is None:
                    directory = Path(tempfile.mkdtemp(prefix="xiumi-layout-"))
                else:
                    directory = args.dir.resolve(strict=True) / f"xiumi-layout-{uuid4().hex}"
                    directory.mkdir()
                (directory / CACHE_NAME).mkdir()
                path = directory / "run.jsonl"
                with path.open("x", encoding="utf-8", newline="\n") as output:
                    output.write(json.dumps({
                        "time": now(), "source": "agent", "stage": "run", "status": "start", "cache": CACHE_NAME,
                    }) + "\n")
            except OSError as error:
                raise ValueError(f"{error}\n请用 start --dir <已有可写目录> 指定日志位置。") from error
            print(path)
        elif args.action == "note":
            if not re.fullmatch(r"[a-z][a-z_0-9]{0,63}", args.stage):
                raise ValueError("阶段名使用小写英文、数字和下划线")
            entry = {"time": now(), "source": "agent", "stage": args.stage, "status": args.status}
            if args.code:
                if not re.fullmatch(r"[A-Z][A-Z_0-9]{0,63}", args.code):
                    raise ValueError("错误码使用大写英文、数字和下划线")
                entry["code"] = args.code
            if args.detail:
                entry["detail"] = args.detail
            append_entries(args.log, [entry])
        elif args.action == "report":
            print(json.dumps(timing_report(args.log), ensure_ascii=False, indent=2))
        elif args.action == "finish":
            status, detail = finish_run(args.log)
            append_entries(args.log, [{
                "time": now(), "source": "agent", "stage": "cleanup", "status": status, "detail": detail,
            }])
            print(detail)
        else:
            if args.events == "-":
                incoming = json.load(sys.stdin)
            else:
                incoming = json.loads(Path(args.events).read_text(encoding="utf-8-sig"))
            print(import_browser(args.log, incoming))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
