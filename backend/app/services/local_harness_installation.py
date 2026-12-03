"""Read-only Windows program discovery, independent of saved task data."""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

try:
    import winreg
except ImportError:
    winreg = None

PROGRAMS = {
    'codex': {'name': r'(?:OpenAI\s+)?Codex(?:\s+\d.*)?', 'exe': 'Codex.exe', 'folder': 'Codex', 'commands': ('codex',), 'scheme': 'codex'},
    'deepseek-harness': {'name': r'DeepSeek Harness(?:\s+\d.*)?', 'exe': 'DeepSeek Harness.exe', 'folder': 'DeepSeek Harness', 'commands': ('dsh', 'deepseek-harness'), 'scheme': 'dsh'},
    'qoder-cn': {'name': r'Qoder CN(?:\s+\d.*)?', 'exe': 'Qoder CN.exe', 'folder': 'Qoder CN', 'commands': ('qoder-cn',), 'scheme': 'qoder-cn'},
}


def _executable(command):
    if not isinstance(command, str):
        return None
    match = re.match(r'^\s*(?:"([^"\r\n]+\.exe)"|([^"\r\n]+?\.exe))(?=$|[\s,])', os.path.expandvars(command), re.I)
    return Path(match.group(1) or match.group(2)) if match else None


def _value(key, name):
    try:
        value, _ = winreg.QueryValueEx(key, name)
        return value if isinstance(value, str) else ''
    except FileNotFoundError:
        return ''


def _subkeys(hive, path):
    try:
        with winreg.OpenKey(hive, path) as key:
            return [winreg.EnumKey(key, index) for index in range(winreg.QueryInfoKey(key)[0])]
    except FileNotFoundError:
        return []


def _registry_candidates(candidates):
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for identity, program in PROGRAMS.items():
            try:
                with winreg.OpenKey(hive, rf'Software\Classes\{program["scheme"]}\shell\open\command') as key:
                    executable = _executable(_value(key, ''))
                    if executable:
                        candidates[identity].append(executable)
            except FileNotFoundError:
                pass
        for root in (r'Software\Microsoft\Windows\CurrentVersion\Uninstall', r'Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'):
            for child in _subkeys(hive, root):
                try:
                    with winreg.OpenKey(hive, root + '\\' + child) as key:
                        name = _value(key, 'DisplayName')
                        for identity, program in PROGRAMS.items():
                            if not re.fullmatch(program['name'], name, re.I):
                                continue
                            location, icon = _value(key, 'InstallLocation'), _value(key, 'DisplayIcon')
                            if location:
                                candidates[identity].append(Path(os.path.expandvars(location.strip('"'))) / program['exe'])
                            executable = _executable(icon)
                            if executable:
                                candidates[identity].append(executable)
                            elif icon:
                                # Some installers keep an .ico next to the application.
                                candidates[identity].append(Path(os.path.expandvars(icon.strip('"'))).parent / program['exe'])
                except FileNotFoundError:
                    continue
    root = r'Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages'
    for child in _subkeys(winreg.HKEY_CURRENT_USER, root):
        if not child.lower().startswith('openai.codex_'):
            continue
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, root + '\\' + child) as key:
                location = _value(key, 'PackageRootFolder')
                if location:
                    candidates['codex'].extend(Path(location) / suffix for suffix in ('app/Codex.exe', 'app/resources/codex.exe'))
        except FileNotFoundError:
            continue


def snapshot():
    """No process launches, source databases, credentials, network or disk writes."""
    home = Path.home()
    local = Path(os.environ.get('LOCALAPPDATA') or home / 'AppData/Local')
    candidates = {identity: [] for identity in PROGRAMS}
    unknown = set()
    for identity, program in PROGRAMS.items():
        try:
            for command in program['commands']:
                executable = shutil.which(command)
                if executable:
                    candidates[identity].append(Path(executable))
            for base in (local, local / 'Programs'):
                candidates[identity].append(base / program['folder'] / program['exe'])
            if identity == 'qoder-cn':
                candidates[identity].append(local / 'Qoder CN/Qoder CN Launcher/Qoder CN Launcher.exe')
        except OSError:
            unknown.add(identity)
    if winreg is not None:
        try:
            _registry_candidates(candidates)
        except OSError:
            unknown.update(PROGRAMS)
    else:
        unknown.update(PROGRAMS)
    result = {}
    for identity, paths in candidates.items():
        installed = False
        for path in paths:
            if not path.is_absolute() or str(path).startswith('\\\\'):
                unknown.add(identity)
                continue
            try:
                if path.is_file():
                    installed = True
                    break
            except OSError:
                unknown.add(identity)
        result[identity] = 'installed' if installed else 'unknown' if identity in unknown else 'not_installed'
    return result
