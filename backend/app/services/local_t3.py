"""主控桌面 T3 CLI。日志仅通过标准输入传递。"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from fastapi import HTTPException


def find_cli() -> str | None:
    for candidate in (os.getenv("T3CODE_CLI_PATH"), Path.home() / ".t3/bin/t3.cmd", shutil.which("t3")):
        if candidate and Path(candidate).is_absolute() and Path(candidate).is_file():
            return str(candidate)
    return None


def resolve_workspace_root(project_path: Path) -> Path:
    for parent in project_path.parents:
        if parent.name.casefold() == "workspace":
            parts = project_path.relative_to(parent).parts
            if len(parts) >= 2 and not parts[0].casefold().startswith("project_"):
                return parent / parts[0]
            break
    return project_path


# Windows may invoke cmd.exe for .cmd even with shell=False.
_UNSAFE = re.compile(r'[\x00-\x1f\x7f"&|<>^%!()]')


def project_directory(raw: str) -> Path:
    if not re.match(r"^[a-zA-Z]:[\\/]", raw) or _UNSAFE.search(raw) or re.search(r'[:*?]', raw[2:]):
        raise HTTPException(400, "请填写安全的 Windows 本机项目绝对路径")
    path = Path(raw)
    if not path.is_absolute() or not path.name or any(p.endswith((" ", ".")) for p in path.parts[1:]):
        raise HTTPException(400, "项目路径不能包含上级目录或无效目录名")
    if not path.is_dir():
        raise HTTPException(400, "主控电脑上找不到该项目目录，请检查路径")
    return path


def _run(cli: str, *args: str, prompt: str | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    for key in ("SSH_CLIENT", "SSH_CONNECTION", "SSH_TTY"):
        env.pop(key, None)
    try:
        return subprocess.run(
            [cli, *args], input=prompt, encoding="utf-8", errors="replace", capture_output=True,
            env=env, shell=False, timeout=30 if prompt is not None else 15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "T3 响应超时，请先查看工作台，避免重复发起对话") from None
    except OSError:
        raise HTTPException(502, "无法启动 T3，请检查桌面端安装与运行权限") from None


def _open(cli: str, root: Path):
    if _run(cli, "app", str(root)).returncode:
        raise HTTPException(502, "T3 无法打开工作台，请检查桌面端和目录权限")


def _thread_id(output: str) -> str:
    try:
        data = json.loads(output)
        value = data.get("threadId") if isinstance(data, dict) else data
    except ValueError:
        first = output.strip().partition("\n")[0].strip()
        value = re.sub(r"^thread(?:[ _-]?id)?[:=\s]+", "", first, flags=re.I)
    if not isinstance(value, str) or not re.fullmatch(r"[\w.-]{1,160}", value):
        raise HTTPException(502, "T3 已响应但未返回有效对话编号，请先查看工作台")
    return value


def launch(project_path: str, *, task_name: str | None = None, context_text: str = "", title: str | None = None):
    project = project_directory(project_path)
    root = resolve_workspace_root(project)
    cli = find_cli()
    if not cli:
        raise HTTPException(502, "未找到 T3 命令行工具，请先打开 T3 桌面端")
    result = {"ok": True, "workspace_name": root.name, "project_name": project.name}
    if task_name is None:
        _open(cli, root)
        return result

    title = _UNSAFE.sub(" ", (title or "").strip() or f"排错：{task_name}")[:80].strip() or "排错"
    prompt = (
        f"项目目录：{project}\n"
        "请先阅读上述项目目录下的 `AGENTS.md`，结合以下 SpiderFly 运行异常与日志定位原因并给出修复方案"
        f"（未经我确认前不要擅自发版或重跑任务）：\n\n{context_text}"
    )
    args = ("thread", "start", "--json", "--title", title, str(root), "-")
    proc = _run(cli, *args, prompt=prompt)
    if proc.returncode:
        error = f"{proc.stderr}\n{proc.stdout}".lower()
        if re.search(r"workspace|project|工作台|项目", error) and re.search(
            r"not.?found|not (?:yet )?registered|unknown|no (?:matching |registered )?(?:workspace|project)|"
            r"does not exist|could not find|unregistered|未注册|找不到|不存在", error
        ):
            _open(cli, root)
            proc = _run(cli, *args, prompt=prompt)
    if proc.returncode:
        raise HTTPException(502, "T3 创建排错对话失败，请检查工作台是否已注册及登录状态")
    try:
        _open(cli, root)
    except HTTPException as error:
        raise HTTPException(error.status_code, "对话已创建，窗口未能拉起，请直接查看 T3 工作台") from None
    return {**result, "thread_id": _thread_id(proc.stdout), "title": title}
