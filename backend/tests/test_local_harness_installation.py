"""Program detection uses only synthetic filesystem and registry entries."""
import os
import tempfile
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from unittest.mock import patch

from app.services import local_harness_installation as install


class Registry:
    HKEY_CURRENT_USER = 'user'
    HKEY_LOCAL_MACHINE = 'machine'

    def __init__(self): self.entries = {}

    def add(self, path, values, hive='user'): self.entries[(hive, path)] = values

    def OpenKey(self, hive, path):
        key = (hive, path)
        if key not in self.entries and not self.children(key): raise FileNotFoundError()
        return nullcontext(key)

    def children(self, key):
        hive, path = key
        return sorted({target[len(path) + 1:].split('\\')[0] for owner, target in self.entries if owner == hive and target.startswith(path + '\\')})

    def QueryInfoKey(self, key): return (len(self.children(key)), 0, 0)
    def EnumKey(self, key, index): return self.children(key)[index]

    def QueryValueEx(self, key, name):
        try: return self.entries[key][name], 1
        except KeyError: raise FileNotFoundError() from None


class InstallationTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.object(Path, 'home', return_value=self.root))
        self.stack.enter_context(patch.dict(os.environ, {'LOCALAPPDATA': str(self.root / 'local')}))
        self.which = self.stack.enter_context(patch.object(install.shutil, 'which', return_value=None))
        self.registry = Registry()
        self.stack.enter_context(patch.object(install, 'winreg', self.registry))

    def binary(self, path):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b'synthetic-not-executable')
        return target

    def test_fresh_computer_and_leftover_data_are_not_installed(self):
        self.binary('.codex/sqlite/codex.db')
        self.binary('.dsh/storages/schedule.json')
        self.binary('local/com.qodercn.app.stable/main.sqlite')
        self.assertEqual(set(install.snapshot().values()), {'not_installed'})

    def test_path_cli_and_default_qoder_launcher_are_detected(self):
        codex = self.binary('bin/codex.exe')
        self.which.side_effect = lambda command: str(codex) if command == 'codex' else None
        self.binary('local/Qoder CN/Qoder CN Launcher/Qoder CN Launcher.exe')
        result = install.snapshot()
        self.assertEqual(result['codex'], 'installed')
        self.assertEqual(result['qoder-cn'], 'installed')
        self.assertEqual(result['deepseek-harness'], 'not_installed')

    def test_custom_deepseek_install_and_msix_codex_are_detected(self):
        binary = self.binary('custom/DeepSeek Harness.exe')
        self.registry.add(r'Software\Microsoft\Windows\CurrentVersion\Uninstall\deepseek', {'DisplayName': 'DeepSeek Harness', 'InstallLocation': str(binary.parent), 'DisplayIcon': str(binary) + ',0'}, 'machine')
        codex = self.binary('package/app/Codex.exe')
        self.registry.add(r'Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages\OpenAI.Codex_test', {'PackageRootFolder': str(codex.parent.parent)})
        result = install.snapshot()
        self.assertEqual(result['codex'], 'installed')
        self.assertEqual(result['deepseek-harness'], 'installed')

    def test_protocol_paths_with_spaces_are_read_but_never_executed(self):
        binary = self.binary('custom Qoder/Qoder CN Launcher.exe')
        self.registry.add(r'Software\Classes\qoder-cn\shell\open\command', {'': f'"{binary}" "%1"'})
        self.assertEqual(install.snapshot()['qoder-cn'], 'installed')
        binary.unlink()
        self.assertEqual(install.snapshot()['qoder-cn'], 'not_installed')

    def test_international_qoder_and_runtime_only_codex_do_not_match(self):
        binary = self.binary('global/Qoder.exe')
        self.registry.add(r'Software\Microsoft\Windows\CurrentVersion\Uninstall\qoder', {'DisplayName': 'Qoder', 'DisplayIcon': str(binary)})
        codex = self.binary('runtime/app/Codex.exe')
        self.registry.add(r'Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages\OpenAI.CodexPrimaryRuntime_test', {'PackageRootFolder': str(codex.parent.parent)})
        self.assertEqual(set(install.snapshot().values()), {'not_installed'})

    def test_registry_access_failure_is_unknown_not_not_installed(self):
        with patch.object(install, '_registry_candidates', side_effect=PermissionError()):
            self.assertEqual(set(install.snapshot().values()), {'unknown'})
            binary = self.binary('bin/codex.exe')
            self.which.side_effect = lambda command: str(binary) if command == 'codex' else None
            self.assertEqual(install.snapshot()['codex'], 'installed')
