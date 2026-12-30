"""Run the T3 desktop CLI in the configured task workspace."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess


def worker_transport(executable: Path, isolated_root: Path):
    """For an isolated worker only. Never resolve t3 from the controller account's PATH."""
    if not (executable.is_absolute() and executable.is_file() and
            isolated_root.is_absolute() and (isolated_root / 'AGENTS.md').is_file()):
        raise ValueError('需要隔离工作区、项目约束和独立的 T3 可执行文件')
    launch = [str(executable)]
    extra = {}
    if executable.suffix.lower() in ('.cmd', '.bat'):
        from ..services.local_t3 import _desktop_command
        launch = _desktop_command(executable)
        if not launch or Path(launch[0]).suffix.lower() != '.exe':
            raise ValueError('无法确认隔离环境的 T3 桌面启动器')
        extra = dict(ELECTRON_RUN_AS_NODE='1', T3CODE_DESKTOP_CLI_LAUNCHER='1', T3CODE_CLI_PATH=str(executable))

    def invoke(args, prompt):
        env = {k: v for k, v in os.environ.items()
               if k.upper() in {'SYSTEMROOT', 'TEMP', 'TMP', 'PATH', 'HOME', 'USERPROFILE',
                                'APPDATA', 'LOCALAPPDATA', 'T3CODE_HOME'}}
        env.update(extra)
        return subprocess.run([*launch, *args], cwd=isolated_root, shell=False, input=prompt,
                              text=True, encoding='utf-8', env=env, capture_output=True, timeout=30,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return invoke
