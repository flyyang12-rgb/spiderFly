"""SpiderFly 纯 Python + Ego Lite 通用分身模板（仅使用 Python 标准库）。

适用场景：需要持久登录态、多店铺账号隔离或人工处理验证码的网页自动化任务。
纯接口任务请直接用 requests / 标准库；无需登录态的公开页面请优先用 Scrapling 或
examples/drissionpage_managed_template.py。

核心规则：
1. 必须显式指定分身显示名（推荐格式：英文平台前缀_店铺简称，如 JD_示例店、PDD_示例店；
   拿不准简称时可直接锁定 英文平台前缀_完整店名）。不提供“默认分身”回退，防止串号。
2. 运行时按显示名匹配本机 Ego 分身，不写死 Profile 2 这类底层编号；若命中重名立即报错。
3. 本机缺少同名分身时，加本机文件锁静默创建（确定性防撞哈希目录 + 原子写 Preferences +
   按平台大类配统一内置头像 + --no-startup-window 登记并等待 Local State 落盘）。
4. 使用 with 上下文管理生命周期：正常完成或普通报错自动 finish({keep: []}) 关窗释放内存；
   仅抛出 ManualVerificationRequired 时 handOff() 留窗等待人工验证。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

if os.name == "nt":
    import msvcrt
else:
    import fcntl


PLATFORM_AVATARS = {
    "JD": 28,   # 折纸柯基狗
    "PDD": 30,  # 折纸大象
    "TM": 27,   # 折纸猫
    "TB": 27,   # 折纸猫
    "DY": 31,   # 折纸狐狸
    "JST": 34,  # 折纸企鹅
    "WPH": 36,  # 折纸兔子
}
DEFAULT_AVATAR_INDEX = 33  # 折纸熊猫
PUBLIC_PROFILE_NAME = "PUBLIC_通用"
FORBIDDEN_PROFILE_NAMES = frozenset({"default", "your ego", "ego auth"})


class EgoError(RuntimeError):
    """Ego 调用或分身准备失败。"""


class ManualVerificationRequired(EgoError):
    """需要人工在保留的 Ego 窗口中完成验证码、滑块或扫码。"""

    def __init__(self, message: str = "需要人工验证", *, profile_name: str = "", space_id: int | None = None,
                 space_name: str = ""):
        self.profile_name = profile_name
        self.space_id = space_id
        self.space_name = space_name
        parts = []
        if profile_name:
            parts.append(f"Ego 分身「{profile_name}」")
        if isinstance(space_id, int) and space_id > 0:
            parts.append(f"空间 {space_id}")
        if space_name:
            parts.append(f"「{space_name}」")
        self.space_label = " ".join(parts)
        super().__init__(f"{self.space_label} {message}".strip())


def validate_profile_name(profile_name: str) -> str:
    if not isinstance(profile_name, str) or not profile_name.strip():
        raise ValueError("必须显式指定非空的 Ego 分身名称（例如 JD_示例店），禁止使用漂移的默认分身。")
    clean = profile_name.strip()
    if clean.casefold() in FORBIDDEN_PROFILE_NAMES:
        raise ValueError(f"分身名称「{clean}」为保留名称，请使用业务专用分身名。")
    if len(clean) > 64 or any(ch in clean for ch in "\r\n\t/\\"):
        raise ValueError("分身名称过长或包含非法字符。")
    return clean


def profile_dir_for(profile_name: str) -> str:
    """生成全 ASCII、定长、确定性防撞的底层目录名，避免中文店名剥离后碰撞。"""
    clean = validate_profile_name(profile_name)
    ascii_part = re.sub(r"[^A-Za-z0-9]+", "_", clean).strip("_")[:16]
    digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:8]
    return f"SF_{ascii_part}_{digest}" if ascii_part else f"SF_{digest}"


def avatar_index_for(profile_name: str) -> int:
    clean = validate_profile_name(profile_name)
    prefix = re.split(r"[\s_\-]+", clean, maxsplit=1)[0].upper()
    return PLATFORM_AVATARS.get(prefix, DEFAULT_AVATAR_INDEX)


def find_ego_cli() -> str:
    override = os.environ.get("EGO_BROWSER_EXE", "").strip()
    if override and Path(override).is_file():
        return override
    found = shutil.which("ego-browser")
    if found:
        return found
    installed = Path.home() / ".local" / "share" / "ego" / "active_version_dir" / "ego-browser.exe"
    if installed.is_file():
        return str(installed)
    raise EgoError("未找到 ego-browser，请先安装并打开 Ego Lite。")


def ego_user_data_dir() -> Path:
    override = os.environ.get("EGO_USER_DATA_DIR", "").strip()
    if override:
        return Path(override)
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return base / "Citro Labs" / "ego lite" / "User Data"


def find_ego_exe() -> str | None:
    override = os.environ.get("EGO_EXE", "").strip()
    if override and Path(override).is_file():
        return override
    local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Citro Labs" / "ego lite" / "Application" / "ego.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Citro Labs" / "ego lite" / "Application" / "ego.exe",
        local_app / "Citro Labs" / "ego lite" / "Application" / "ego.exe",
        local_app / "Programs" / "ego lite" / "ego.exe",
    ]
    for path in candidates:
        if path.is_file():
            return str(path)
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-Process -Name ego -ErrorAction SilentlyContinue | Select-Object -First 1).Path"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
            )
            discovered = (proc.stdout or "").strip()
            if discovered and Path(discovered).is_file():
                return discovered
        except Exception:
            pass
    return None


@contextmanager
def _file_lock(lock_path: Path, timeout: float = 30.0):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+b")
    deadline = time.monotonic() + timeout
    locked = False
    try:
        while True:
            try:
                if os.name == "nt":
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise EgoError(f"等待 Ego 分身创建锁超时（{lock_path.name}）。")
                time.sleep(0.2)
        yield
    finally:
        if locked:
            try:
                if os.name == "nt":
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        handle.close()


def _atomic_write_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def _local_state_has_profile(user_data: Path, profile_id: str) -> bool:
    ls_path = user_data / "Local State"
    if not ls_path.is_file():
        return False
    try:
        data = json.loads(ls_path.read_text(encoding="utf-8"))
        return profile_id in (data.get("profile", {}).get("info_cache") or {})
    except Exception:
        return False


def _match_profile(items: list[dict], profile_name: str, preferred_dir: str | None = None) -> str | None:
    matches = [p for p in items if isinstance(p, dict) and p.get("name") == profile_name and p.get("id")]
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]["id"]
    if preferred_dir:
        preferred = [p for p in matches if p.get("id") == preferred_dir]
        if len(preferred) == 1:
            return preferred[0]["id"]
    ids = ", ".join(str(p.get("id")) for p in matches)
    raise EgoError(f"Ego 中存在多个名为「{profile_name}」的冲突分身（{ids}），请清理重名分身后重试。")


class EgoSession:
    """按显示名绑定 Ego 分身的上下文会话。

    请通过 EgoSession.with_profile(...) 或 EgoSession.ephemeral(...) 创建，
    不要直接绕过分身名校验。
    """

    def __init__(
        self,
        *,
        profile_name: str,
        task_prefix: str,
        auto_create: bool = True,
        identity_check: Callable[["EgoSession"], None] | None = None,
        wait_local_state: bool = True,
        _from_factory: bool = False,
    ):
        if not _from_factory:
            raise TypeError("请通过 EgoSession.with_profile(...) 或 EgoSession.ephemeral(...) 创建会话。")
        self.profile_name = validate_profile_name(profile_name)
        self.profile_dir = profile_dir_for(self.profile_name)
        clean_prefix = re.sub(r"[^\w\-\u4e00-\u9fff]+", "-", (task_prefix or "").strip()).strip("-")
        if not clean_prefix:
            raise ValueError("task_prefix 不能为空。")
        self.task_prefix = clean_prefix
        self.auto_create = auto_create
        self.identity_check = identity_check
        self.wait_local_state = wait_local_state
        self.executable = find_ego_cli()
        self.profile_id: str | None = None
        self.space_id: int | None = None
        self.space_name: str = f"{self.task_prefix}-{uuid.uuid4().hex[:8]}"
        self.handed_off = False

    @classmethod
    def with_profile(
        cls,
        profile_name: str,
        *,
        task_prefix: str,
        auto_create: bool = True,
        identity_check: Callable[["EgoSession"], None] | None = None,
        env_override: str = "SPIDERFLY_EGO_PROFILE",
        wait_local_state: bool = True,
    ) -> "EgoSession":
        override = os.environ.get(env_override, "").strip() if env_override else ""
        chosen = override or profile_name
        return cls(
            profile_name=chosen,
            task_prefix=task_prefix,
            auto_create=auto_create,
            identity_check=identity_check,
            wait_local_state=wait_local_state,
            _from_factory=True,
        )

    @classmethod
    def ephemeral(
        cls,
        *,
        task_prefix: str,
        public_profile_name: str = PUBLIC_PROFILE_NAME,
        auto_create: bool = True,
    ) -> "EgoSession":
        """用于无需登录态的公开页面；显式隔离到专用公共分身，绝不蹭个人或默认分身。"""
        return cls(
            profile_name=public_profile_name,
            task_prefix=task_prefix,
            auto_create=auto_create,
            _from_factory=True,
        )

    def _run_node(self, script: str, *, payload: dict | None = None, marker: str = "__SF_EGO__",
                  timeout: int = 60) -> dict:
        env = os.environ.copy()
        if payload is not None:
            env["SPIDERFLY_EGO_PAYLOAD"] = json.dumps(payload, ensure_ascii=True)
        try:
            proc = subprocess.run(
                [self.executable, "nodejs"],
                input=script,
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                timeout=timeout,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise EgoError("Ego 调用超时，请检查 Ego Lite 状态。") from exc
        # Windows 下 Ego Lite 可能将 console.log 输出到 stderr，合并读取最稳妥。
        lines = (proc.stdout + "\n" + proc.stderr).splitlines()
        messages = [line[len(marker):] for line in lines if line.startswith(marker)]
        if not messages:
            raise EgoError("Ego 未返回可解析结果，请确认 Ego Lite 已启动并处于桌面会话中。")
        return json.loads(messages[-1])

    def list_profiles(self, timeout: int = 20) -> list[dict]:
        script = """
try {
  const res = typeof profiles === 'function' ? await profiles() : await listProfiles();
  const list = Array.isArray(res) ? res : (Array.isArray(res?.profiles) ? res.profiles : []);
  console.log('__SF_PROFILES__' + JSON.stringify({ok: true, profiles: list}));
} catch (error) {
  console.log('__SF_PROFILES__' + JSON.stringify({ok: false, error: error.message}));
  process.exitCode = 1;
}
"""
        data = self._run_node(script, marker="__SF_PROFILES__", timeout=timeout)
        if not data.get("ok"):
            raise EgoError(f"读取 Ego 分身列表失败：{data.get('error', '未知错误')}")
        return data.get("profiles") or []

    def ensure_profile(self) -> str:
        if self.profile_id:
            return self.profile_id
        # 先确认运行中的 Ego 可连接（若用户主动关闭了 Ego，fail-fast 报错，不悄悄唤醒）。
        found = _match_profile(self.list_profiles(), self.profile_name, self.profile_dir)
        if found:
            self.profile_id = found
            return found
        if not self.auto_create:
            raise EgoError(f"当前电脑未找到名为「{self.profile_name}」的 Ego 分身（auto_create=False）。")

        user_data = ego_user_data_dir()
        ego_exe = find_ego_exe()
        if not user_data.is_dir() or not ego_exe:
            raise EgoError(f"当前电脑未找到名为「{self.profile_name}」的 Ego 分身，且无法定位 Ego 目录/程序自动创建。")

        with _file_lock(user_data / ".spiderfly_ego_profile.lock"):
            found = _match_profile(self.list_profiles(), self.profile_name, self.profile_dir)
            if found:
                self.profile_id = found
                return found
            dir_name = self.profile_dir
            target_dir = user_data / dir_name
            created_now = False
            if target_dir.exists():
                pref_path = target_dir / "Preferences"
                if not pref_path.is_file():
                    raise EgoError(f"目录 {dir_name} 已存在但缺少 Preferences，拒绝覆盖以防数据损坏。")
                try:
                    existing = json.loads(pref_path.read_text(encoding="utf-8"))
                except Exception as exc:
                    raise EgoError(f"目录 {dir_name} 的 Preferences 无法解析，拒绝静默新建重复分身。") from exc
                existing_name = existing.get("profile", {}).get("name")
                if existing_name != self.profile_name:
                    raise EgoError(f"目录 {dir_name} 已被分身「{existing_name}」占用，与目标「{self.profile_name}」冲突。")
            else:
                target_dir.mkdir(parents=True, exist_ok=False)
                created_now = True
                _atomic_write_json(target_dir / "Preferences", {
                    "profile": {
                        "name": self.profile_name,
                        "using_default_name": False,
                        "avatar_index": avatar_index_for(self.profile_name),
                        "using_default_avatar": False,
                    }
                })

            proc = subprocess.Popen(
                [ego_exe, f"--profile-directory={dir_name}", "--no-startup-window", "--no-first-run"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            registered_id = None
            for _ in range(15):
                time.sleep(0.8)
                if proc.poll() not in (None, 0):
                    err_text = (proc.stderr.read() if proc.stderr else "").strip()[:200]
                    raise EgoError(f"自动登记 Ego 分身「{self.profile_name}」失败（退出码 {proc.returncode}）{': ' + err_text if err_text else ''}")
                registered_id = _match_profile(self.list_profiles(), self.profile_name, dir_name)
                if registered_id:
                    break
            if not registered_id:
                if created_now and target_dir.is_dir():
                    shutil.rmtree(target_dir, ignore_errors=True)
                raise EgoError(f"未能自动在 Ego 中登记分身「{self.profile_name}」，请确认 Ego Lite 正常运行。")

            if self.wait_local_state:
                for _ in range(15):
                    if _local_state_has_profile(user_data, registered_id):
                        break
                    time.sleep(0.8)
            self.profile_id = registered_id
            return registered_id

    def execute(self, body: str, args=None, *, timeout: int = 65):
        if self.handed_off:
            raise ManualVerificationRequired("空间已交由人工验证，停止自动操作。",
                                             profile_name=self.profile_name,
                                             space_id=self.space_id, space_name=self.space_name)
        if self.space_id is None:
            self.ensure_profile()
        payload = {
            "spaceId": self.space_id,
            "spaceName": self.space_name,
            "profileId": self.profile_id,
            "args": args,
        }
        # 通过环境变量传入 JSON 参数，绝不用字符串替换拼入 payload，避免与业务代码冲突。
        script = (
            "const command = JSON.parse(process.env.SPIDERFLY_EGO_PAYLOAD || '{}');\n"
            "let task;\n"
            "try {\n"
            "  task = command.spaceId != null\n"
            "    ? await useTaskSpace(command.spaceId)\n"
            "    : await createTaskSpace(command.spaceName, {profileId: command.profileId});\n"
            "  const page = task.page('p1');\n"
            "  const args = command.args;\n"
            "  const result = await (async () => {\n"
            f"{body}\n"
            "  })();\n"
            "  console.log('__SF_EGO__' + JSON.stringify({ok: true, spaceId: task.spaceId, spaceName: task.name, result}));\n"
            "} catch (error) {\n"
            "  console.log('__SF_EGO__' + JSON.stringify({ok: false, spaceId: task?.spaceId, spaceName: task?.name, error: error.message}));\n"
            "  process.exitCode = 1;\n"
            "}\n"
        )
        msg = self._run_node(script, payload=payload, marker="__SF_EGO__", timeout=timeout)
        if msg.get("spaceId") is not None:
            self.space_id = msg["spaceId"]
            self.space_name = msg.get("spaceName") or self.space_name
        if not msg.get("ok"):
            raise EgoError(str(msg.get("error", "未知浏览器错误"))[:400])
        return msg.get("result")

    def goto(self, url: str, *, timeout: int = 45000):
        return self.execute(
            "await page.goto(args.url, {waitUntil: 'domcontentloaded', timeout: args.timeout});"
            "return {url: await page.url(), title: await page.title()};",
            {"url": url, "timeout": timeout},
        )

    def evaluate(self, js_fn: str, arg=None):
        return self.execute(
            "return await page.evaluate('(' + args.fn + ')(' + JSON.stringify(args.arg) + ')');",
            {"fn": js_fn, "arg": arg},
        )

    def hand_off(self):
        if self.space_id is not None and not self.handed_off:
            self.execute("if (task.ownership === 'agent') await task.handOff(); return true;")
            self.handed_off = True

    def finish(self):
        if self.space_id is not None and not self.handed_off:
            self.execute("if (task.ownership === 'agent') await task.finish({keep: []}); return true;")
            self.space_id = None

    def __enter__(self) -> "EgoSession":
        self.ensure_profile()
        self.execute("return {url: await page.url()};")
        if self.identity_check is not None:
            self.identity_check(self)
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc is not None and isinstance(exc, ManualVerificationRequired):
            try:
                self.hand_off()
            except Exception:
                pass
            return False
        if not self.handed_off and self.space_id is not None:
            try:
                self.finish()
            except Exception:
                if exc is None:
                    raise
        return False


def write_spiderfly_result(outcome: str, code: str, message: str, **extra):
    """按 SpiderFly 契约写入结构化结果回执（未设置 SPIDERFLY_RESULT_FILE 时跳过）。"""
    result_file = os.environ.get("SPIDERFLY_RESULT_FILE", "").strip()
    if not result_file:
        return
    _atomic_write_json(Path(result_file), {
        "schema_version": 1,
        "outcome": outcome,
        "code": code,
        "message": message,
        "retryable": False,
        **extra,
    })


def main() -> int:
    # 业务示例：请替换为你的实际平台前缀与店铺名（例如 "JD_示例店"）。
    profile_name = "JD_示例店"
    try:
        with EgoSession.with_profile(profile_name, task_prefix="example-ego") as session:
            info = session.goto("https://example.com")
            print(f"分身「{session.profile_name}」访问完成：{info['title']}")
        write_spiderfly_result("success", "EGO_EXAMPLE_OK", f"分身「{profile_name}」运行完成")
        return 0
    except ManualVerificationRequired as err:
        write_spiderfly_result("manual_required", "EGO_VERIFY_REQUIRED", str(err))
        print(f"待人工处理：{err}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
