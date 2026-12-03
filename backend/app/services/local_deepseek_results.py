"""Read Harness v4 session logs by receipt identity; never activate or rewrite a session."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

import zstandard

LIMIT = 32 * 1024 * 1024


class ResultUnavailable(ValueError):
    pass


def _segment(value):
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ResultUnavailable("本次记录缺少有效的会话编号")
    units = value.encode("utf-16-le", errors="surrogatepass")
    result = "".join(chr(n) if re.fullmatch(r"[A-Za-z0-9._-]", chr(n)) else f"~{n:04X}"
                     for n in (int.from_bytes(units[i:i + 2], "little") for i in range(0, len(units), 2)))
    return result.replace(".", "~002E") if result in (".", "..") else result


def _log(root, session_id):
    directory = (root / "sessions").resolve()
    if not directory.is_dir():
        raise ResultUnavailable("尚未读到本次会话的执行日志")
    name = _segment(session_id)
    matches = []
    for index, project in enumerate(directory.iterdir()):
        if index >= 5000:
            raise ResultUnavailable("会话目录过多，暂不能完整定位结果")
        target = project / name
        if not project.is_dir() or not target.is_dir():
            continue
        if not target.resolve().is_relative_to(directory):
            raise ResultUnavailable("会话日志位置不在本机来源目录内")
        generations = []
        for path in target.iterdir():
            match = re.fullmatch(r"session(?:\.v([1-9][0-9]*))?\.jsonl(\.zstd)?", path.name)
            if match and path.is_file():
                if not path.resolve().is_relative_to(directory):
                    raise ResultUnavailable("会话日志位置不在本机来源目录内")
                generations.append((int(match[1] or 0), path))
        if generations:
            version = max(v for v, _ in generations)
            chosen = [p for v, p in generations if v == version]
            if len(chosen) != 1 or version != 4:
                raise ResultUnavailable("本次会话日志格式暂不支持，请在原软件核对")
            matches.extend(chosen)
    if len(matches) != 1:
        raise ResultUnavailable("尚未定位到唯一的本次会话日志")
    return matches[0]


def _read(path):
    before = path.stat()
    if before.st_size > LIMIT:
        raise ResultUnavailable("本次会话日志过大，请在原软件核对")
    raw = path.read_bytes()
    if path.suffix == ".zstd":
        # Each committed append is a complete frame. Do not silently accept a
        # truncated trailing frame, even if it contains a parseable final line.
        chunks, size = [], 0
        while raw:
            decoder = zstandard.ZstdDecompressor().decompressobj()
            position = 0
            while position < len(raw) and not decoder.eof:
                part = raw[position:position + 4096]
                position += len(part)
                value = decoder.decompress(part)
                size += len(value)
                if size > LIMIT:
                    raise ResultUnavailable("本次会话日志过大，请在原软件核对")
                chunks.append(value)
            if not decoder.eof:
                raise ResultUnavailable("本次日志尚未写入完整，请稍后刷新")
            raw = decoder.unused_data + raw[position:]
        raw = b"".join(chunks)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or not raw.endswith(b"\n"):
        raise ResultUnavailable("本次日志仍在写入，请稍后刷新")
    rows = [json.loads(line) for line in raw.splitlines()]
    if not rows or not isinstance(rows[0], dict):
        raise ResultUnavailable("本次会话日志格式无法确认")
    for seq, event in enumerate(rows[1:]):
        if (not isinstance(event, dict) or type(event.get("seq")) is not int or event["seq"] != seq
                or not isinstance(event.get("type"), str) or not isinstance(event.get("data"), dict)):
            raise ResultUnavailable("本次会话日志不完整，请在原软件核对")
    return rows[0], rows[1:]


def _time(value):
    if type(value) not in (int, float) or value <= 0:
        return None
    return datetime.fromtimestamp(value / 1000, timezone.utc).isoformat()


def _text(message, *, assistant=False):
    content = message.get("content")
    if not isinstance(content, list):
        raise ResultUnavailable("本次回复内容格式无法确认")
    parts = []
    for block in content:
        if not isinstance(block, dict):
            raise ResultUnavailable("本次回复内容格式无法确认")
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
        elif assistant and block.get("type") == "reasoning":
            continue
        else:
            raise ResultUnavailable("本次结果含尚未读取的附件或未完成的工具调用")
    return "\n".join(parts)


def _result(root, run):
    header, events = _read(_log(root, run["session_id"]))
    if header.get("type") != "session" or header.get("version") != 4 or header.get("id") != run["session_id"]:
        raise ResultUnavailable("会话身份与本次任务不一致")
    matches = [i for i, event in enumerate(events)
               if event["type"] == "user/message" and event["data"].get("id") == run["id"]]
    if not matches:
        raise ResultUnavailable("任务已投递，尚未读到对应的执行结果")
    if len(matches) != 1:
        raise ResultUnavailable("本次消息归属不唯一，暂不能判断结果")
    index = matches[0]
    if any(e["type"] == "session/end-seed" for e in events[index + 1:]):
        raise ResultUnavailable("本次消息属于继承的历史，不能作为新运行结果")
    message = events[index]["data"]
    if message.get("source", {}).get("kind") != "schedule":
        raise ResultUnavailable("本次消息不是原计划投递的指令")
    start = next((i for i in range(index - 1, -1, -1) if events[i]["type"] in ("turn/start", "turn/end")), None)
    if start is None or events[start]["type"] != "turn/start":
        raise ResultUnavailable("尚未找到本次消息对应的执行轮次")
    turn = events[start]["data"].get("turn")
    end = next((i for i in range(index + 1, len(events)) if events[i]["type"] in ("turn/start", "turn/end")), None)
    if end is None:
        return {**run, "record_kind": "execution", "started_at": _time(events[start].get("time")),
                "evidence_hint": "本次执行已开始，尚无结束记录"}
    if events[end]["type"] != "turn/end" or events[end]["data"].get("turn") != turn:
        raise ResultUnavailable("本次执行的结束记录不完整")
    window = events[start:end + 1]
    if sum(e["type"] == "user/message" for e in window) != 1:
        raise ResultUnavailable("本次执行混有其他请求，暂不能独立判断")
    if any(isinstance(e.get("surfaceOp"), dict) for e in window):
        raise ResultUnavailable("本次执行包含内容替换，需在原对话核对")
    reason = events[end]["data"].get("reason") or {}
    kind = reason.get("kind")
    states = {"completed": ("finished", "已结束"), "error": ("failed", "失败"),
              "max-tokens": ("failed", "输出达到上限"), "blocked": ("review", "等待原软件处理"),
              "aborted": ("stopped", "已停止"), "interrupted": ("failed", "运行中断")}
    if kind not in states:
        raise ResultUnavailable("原软件尚未提供可识别的结束状态")
    state, label = states[kind]
    assistants = [e for e in window if e["type"] == "assistant/message" and e["data"].get("turn") == turn]
    output = _text(assistants[-1]["data"].get("message", {}), assistant=True) if assistants and kind == "completed" else ""
    error = reason.get("error", {})
    error = error.get("message", "") if isinstance(error, dict) else ""
    return {**run, "record_kind": "execution", "state": {"kind": state, "label": label, "raw": kind},
            **({"evidence_hint": "原软件暂停了本次执行，尚无完整结果"} if kind == 'blocked' else {}),
            "instruction": run.get("instruction") or _text(message), "summary": output,
            "error": error if isinstance(error, str) else "", "_project_path": header.get("cwd"),
            "started_at": _time(events[start].get("time")), "finished_at": _time(events[end].get("time")),
            "updated_at": _time(events[end].get("time"))}


def read_run(root, run):
    try:
        return _result(root, run)
    except ResultUnavailable as exc:
        return {**run, "evidence_hint": str(exc)}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError, zstandard.ZstdError):
        return {**run, "evidence_hint": "本次会话日志暂时无法读取，请稍后刷新"}
