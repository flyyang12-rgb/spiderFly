"""Read one run from the current computer without controller configuration."""
from pathlib import Path
from uuid import UUID

from . import local_automation_sources as sources, local_codex_account


def _codex_session(source, session_id):
    try:
        if str(UUID(session_id)) != session_id.lower():
            return None
    except (ValueError, TypeError):
        return None
    # Only a run-linked local session may be resumed; never fall back to session names.
    with sources.readonly(source["root"] / "state_5.sqlite") as conn:
        found = sources.rows(conn, "threads", {"id", "rollout_path"}, "WHERE id=?", (session_id,), 1)
    return found[0] if found else None


def _messages(source, session):
    path = Path(session.get("rollout_path") or "").resolve()
    roots = [(source["root"] / name).resolve() for name in ("sessions", "archived_sessions")]
    if path.suffix != ".jsonl" or not any(path.is_relative_to(root) for root in roots):
        return [], "会话记录不在本机已识别的会话目录，请打开原对话查看"
    messages = []
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        start = max(0, size - 8 * 1024 * 1024)
        stream.seek(start)
        if start:
            stream.readline()
        for line in stream:
            event = sources.parse_json(line.decode("utf-8", errors="replace"), {})
            payload = event.get("payload") if isinstance(event, dict) else None
            if not isinstance(payload, dict) or event.get("type") != "response_item" or payload.get("type") != "message":
                continue
            role = payload.get("role")
            if role not in ("user", "assistant"):
                continue
            content = payload.get("content") or []
            if not isinstance(content, list):
                continue
            text = "\n".join(str(part.get("text", "")) for part in content if isinstance(part, dict) and part.get("type") in ("input_text", "output_text", "text"))
            if text:
                messages.append({"role": role, "text": text})
    more = start > 0 or len(messages) > 20
    return messages[-20:], "仅显示最近的完整消息，较早内容请打开原对话" if more else ""


def read_evidence(task, *, session_reader=_codex_session, message_reader=_messages):
    run = task["latest_run"]
    if run.get("instruction_incomplete"):
        raise sources.SourceError("本次要求包含尚未读取的附件")
    if task.get("origin") == "account":
        return local_codex_account.run_evidence(sources.source_by_id("codex")["root"], task)
    if task["family"] == "codex":
        source = sources.source_by_id(task["source_id"])
        session = session_reader(source, run.get("session_id"))
        if not session:
            raise sources.SourceError("暂未读到本次运行的结果")
        messages, hint = message_reader(source, session)
        if hint:
            raise sources.SourceError("本次记录不完整，请打开原对话核对")
        # A resumed chat can contain later, unrelated work. Never grade that as
        # the automation's result. Only a single user turn is unambiguous here.
        if sum(message["role"] == "user" for message in messages) > 1:
            raise sources.SourceError("会话包含多轮任务，暂不能确定本次结果")
        requirement = next((message["text"] for message in messages if message["role"] == "user"), "")
        output = "\n".join(message["text"] for message in messages if message["role"] == "assistant")
        return requirement, output
    # A later edit must not change the criteria applied to an older Qoder run.
    return run.get("instruction") or "", run.get("summary", "")
