"""Versioned ZIP updates for idle controller tasks. Neither CLI nor web enqueues a run."""
from __future__ import annotations

import argparse
import asyncio
import getpass
import hashlib
import json
from pathlib import Path
import sys
import uuid

from fastapi import HTTPException, Request
from packaging.requirements import Requirement

from . import ai_settings, database, dependency_analysis as deps, environments as env
from . import maintenance, project_packages as packages, security, task_versions
from .project_archive import package_hash
from .services import cron_runs
from .services import task_descriptions as descriptions


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _snapshot(conn, task_id, actor, *, view=False):
    account = conn.execute("SELECT role FROM users WHERE id=? AND active=1 AND deleted_at IS NULL",
                           (actor["id"],)).fetchone()
    _check(account and account["role"] == "super_admin", "需要在用的超级管理员账号")
    task = maintenance.task_record(conn, task_id)
    app_id = task["app_id"]
    project = packages.for_task(conn, task_id)
    _check(project and task["target_host_id"] is None, "仅支持主控本机的项目 ZIP")
    _check(conn.execute("SELECT COUNT(*) FROM tasks WHERE app_id=? AND archived=0",
                        (app_id,)).fetchone()[0] == 1, "要求项目只关联本任务")
    if not view:
        blocked = cron_runs._busy_reason(conn, task_id)
        _check(not blocked, blocked)
    app = dict(conn.execute("SELECT * FROM rpa_apps WHERE id=?", (app_id,)).fetchone())
    _check(not app["archived"] and app["environment_status"] == "ready" and
           task["first_environment_ready"] and env.runtime_ready(app), "原环境未就绪")
    active = conn.execute("""SELECT v.*,p.version AS policy_version FROM maintenance_policies p
        JOIN task_code_versions v ON v.id=p.active_version_id AND v.task_id=p.task_id
        WHERE p.task_id=? AND p.runtime='native' AND p.mode='off' AND v.approved=1""", (task_id,)).fetchone()
    _check(active and active["source"] == maintenance.read_source(task) and
           active["requirements"] == task["requirements_text"], "当前版本、入口或依赖不匹配")
    _check(not conn.execute("""SELECT 1 FROM task_version_updates WHERE task_id=?
        AND status IN ('candidate','pending','testing','repairing','conflict','ready')""",
                            (task_id,)).fetchone(), "有版本变更尚未结束")
    return task, app, project, dict(active)


def _status(snapshot):
    task, app, project, active = snapshot
    return dict(task=task["id"], version=task["version"], entry=project["entry"], digest=project["digest"],
                sequence=active["sequence"], revision=app["revision"], ready=env.runtime_ready(app),
                enabled=bool(task["enabled"]), trigger=task["trigger_type"], plan=json.loads(task["trigger_config"]),
                next_run=task["next_run_at"], last_run=task["last_run_at"])


async def _prepare(folder, requirements):
    """Prepare and inspect a separate venv without putting the uploaded code on sys.path."""
    async def command(phase, timeout, *args):
        rc, output = await env._run_command(*map(str, args), cwd=folder.parent,
                                             phase=phase, timeout_seconds=timeout)
        _check(rc == 0, phase + "失败，未切换版本")
        return output

    await command("创建环境", env.VENV_TIMEOUT_SECONDS, env.BASE_PYTHON, "-I", "-m", "venv", folder)
    python = env._environment_python(folder)
    lines = list(deps.parse_requirements(requirements).values())
    if lines:
        await command("安装依赖", env.PIP_TIMEOUT_SECONDS, python, "-I", "-m", "pip", "install",
                      "--only-binary=:all:", "--disable-pip-version-check", "--no-input", *lines)
    await command("检查依赖", env.ENV_VERIFY_TIMEOUT_SECONDS, python, "-I", "-m", "pip", "check")
    probe = (
        'import sys,struct,json,importlib.metadata as m;'
        'print(json.dumps(dict(python=sys.version.split()[0],bits=struct.calcsize("P")*8,'
        'executable=sys.executable,prefix=sys.prefix,packages=['
        'dict(name=d.metadata["Name"],version=d.version) for d in m.distributions()])))'
    )
    facts = json.loads(await command("核对解释器", env.ENV_VERIFY_TIMEOUT_SECONDS,
                                     python, "-I", "-X", "utf8", "-c", probe))
    _check(facts["python"].startswith("3.12.") and facts["bits"] == 64 and
           Path(facts["prefix"]).resolve() == folder and Path(facts["executable"]).resolve() == python,
           "新环境的解释器或路径不匹配")
    installed = {deps.canonical(d["name"]): d["version"] for d in facts["packages"]}
    for line in lines:
        req = Requirement(line)
        actual = installed.get(deps.canonical(req.name))
        _check(actual and actual in req.specifier, "未核实依赖 " + req.name)
    return facts


def inspect_active(task_id, actor):
    with database.connection() as conn:
        snapshot = _snapshot(conn, task_id, actor)
    packages._verified_content(env.RPA_APPS_DIR, snapshot[2])
    return _status(snapshot)


def _remember(conn, task, item, project, restored_from=None):
    detail = task_versions.ensure_details(conn, task, item, profile="native")
    if not detail["evidence"]:
        data = dict(project_digest=project["digest"], project_entry=project["entry"], restored_from=restored_from)
        conn.execute("UPDATE task_version_details SET evidence=? WHERE version_id=?",
                     (json.dumps(data, ensure_ascii=False), item["id"]))


def _history(conn, snapshot):
    task, app, project, active = snapshot
    # Pre-web versions may only have a frozen execution snapshot. Never guess from a ZIP filename.
    previous = {}
    for path, digest, entry in conn.execute("""SELECT DISTINCT e.script_path_snapshot,p.digest,p.entry
            FROM executions e JOIN project_executions p ON p.execution_id=e.id
            WHERE e.task_id=? AND p.app_id=?""", (task["id"], app["id"])):
        previous.setdefault(path, set()).add((digest, entry))
    rows = conn.execute("""SELECT v.id,v.sequence,v.created_at,v.path,d.evidence
        FROM task_code_versions v LEFT JOIN task_version_details d ON d.version_id=v.id
        WHERE v.task_id=? AND v.approved=1 AND v.kind IN ('original','project_upload')
        ORDER BY v.sequence DESC""", (task["id"],))
    for row in rows:
        current = row["id"] == active["id"]
        try:
            data = json.loads(row["evidence"] or "{}")
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        digest, entry = data.get("project_digest"), data.get("project_entry")
        if current:
            digest, entry = project["digest"], project["entry"]
        elif not digest and len(previous.get(row["path"], ())) == 1:
            digest, entry = next(iter(previous[row["path"]]))
        available = bool(digest and entry and packages.archive_path(
            env.RPA_APPS_DIR / str(app["id"]), digest).is_file())
        yield dict(sequence=row["sequence"], created_at=row["created_at"], current=current,
                   digest=digest, entry=entry, restored_from=data.get("restored_from"),
                   restorable=available and digest != project["digest"], available=available)


def history(task_id, actor):
    with database.connection() as conn:
        snapshot = _snapshot(conn, task_id, actor, view=True)
        return dict(_status(snapshot), versions=list(_history(conn, snapshot)))


def _analyze_upload(content, project, original_analysis):
    target = deps.target_context(None)
    analysis = packages.analyze_dependencies(content, project["entry"], target=target)
    # Reuse an explicit import-to-package mapping only if the new manifest still
    # declares that distribution. Never inherit exclusions or old version pins.
    declared = deps.parse_requirements(project["requirements"])
    pending = {i["id"] for i in analysis["items"] if i["kind"] == "unknown"}
    choices = []
    for item in original_analysis.get("decisions", []):
        if item["id"] in pending and item["action"] == "package":
            name = deps.canonical(Requirement(item["requirement"]).name)
            if name in declared:
                choices.append(dict(id=item["id"], action="package", requirement=declared[name]))
    if choices:
        analysis = packages.analyze_dependencies(content, project["entry"], decisions=choices, target=target)
    return analysis


def web_change(request, actor, task_id, content, *, version, base, entry, restore, confirmation=None):
    security.super_admin_user(actor)
    with database.connection() as conn:
        before = _snapshot(conn, task_id, actor)
        task, app, original, current = before
        _check(version == task["version"] and base == original["digest"], "任务已变化，请重新打开编辑页")
        _check((restore is not None) != (content is not None), "请选择一个新项目包或历史版本")
        if restore is not None:
            old = next((v for v in _history(conn, before) if v["sequence"] == restore), None)
            _check(old and old["restorable"], "该历史版本不可回退")
            entry = old["entry"]
        row = conn.execute("""SELECT v.source,v.requirements,d.analysis FROM task_code_versions v
            LEFT JOIN dependency_analyses d ON d.version_id=v.id WHERE v.task_id=? AND v.sequence=? AND v.approved=1""",
            (task_id, restore if restore is not None else current["sequence"])).fetchone()
        frozen = json.loads(row["analysis"] or "{}")
        sequence = conn.execute("SELECT MAX(sequence)+1 FROM task_code_versions WHERE task_id=?",
                                (task_id,)).fetchone()[0]
    packages._verified_content(env.RPA_APPS_DIR, original)
    if restore is not None:
        content = packages._verified_content(env.RPA_APPS_DIR, dict(app_id=app["id"], digest=old["digest"]))
    _check(0 < len(content) <= packages.MAX_ARCHIVE_BYTES, "项目 ZIP 不能为空且不能超过 50 MB")
    upload_hash = hashlib.sha256(content).hexdigest()
    entries = packages.inspect(content, "")["entries"]
    if restore is None:
        content = packages.normalize(content)
        if not entry:
            if original["entry"] in entries:
                entry = original["entry"]
            elif len(entries) == 1:
                entry = entries[0]
            elif confirmation is None:
                return dict(entries=entries, entry="", sequence=sequence)
    _check(entry in entries, "请选择新包的 Python 入口")
    project = packages.inspect(content, entry)
    _check(project["digest"] != base, "和当前项目包相同，无需更新")
    if restore is not None:
        source = project["source"].decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        _check(source == row["source"], "历史入口与归档不一致")
        analysis = packages.analyze_dependencies(content, entry, requirements=row["requirements"],
            decisions=frozen.get("decisions", []), target=deps.target_context(None))
        _check(deps.parse_requirements(analysis["requirements"]) == deps.parse_requirements(row["requirements"]),
               "历史依赖与归档不一致，无法回退")
    else:
        analysis = _analyze_upload(content, project, frozen)
    deps.require_resolved(analysis)
    requirements = env._safe_requirements(analysis["requirements"])
    token = package_hash(upload_hash, entry, requirements)
    token, summary = descriptions.project_preview(task, actor["id"], content, entry, token, restore, confirmation)
    if confirmation is None:
        return dict(entries=entries if restore is None else [entry], entry=entry, sequence=sequence,
                    description=descriptions.for_task(summary, task), description_notice=summary.get("notice",""),
                    file_count=project["file_count"], python_count=len(entries),
                    requirements=requirements.splitlines(), confirmation=token)
    _check(confirmation == token, "项目包、入口或依赖已变化，请重新预览")
    return _activate(request, actor, before, content, project, analysis, restore, summary)


def release(request, actor, task_id, content, *, base, version, digest, decisions):
    security.super_admin_user(actor)
    with database.connection() as conn:
        before = _snapshot(conn, task_id, actor)
    task, app, original, current = before
    _check(task["version"] == version and original["digest"] == base, "原版本已变化，请重新核对")
    packages._verified_content(env.RPA_APPS_DIR, original)
    _check(len(content) <= packages.MAX_ARCHIVE_BYTES and hashlib.sha256(content).hexdigest() == digest,
           "上传包大小或摘要不匹配")
    content = packages.normalize(content)
    project = packages.inspect(content, original["entry"])
    _check(project["digest"] == digest and digest != base, "请使用不同的标准 UTF-8 项目包")
    analysis = packages.analyze_dependencies(content, project["entry"], decisions=decisions,
                                              target=deps.target_context(None))
    deps.require_resolved(analysis)
    summary = descriptions.analyze(content, project["entry"], True, task["name"])
    result = _activate(request, actor, before, content, project, analysis, summary=summary)
    # The CLI status contract excludes free-form task text.
    return {k:v for k,v in result.items() if k not in ("description", "description_notice")}


def _activate(request, actor, before, content, project, analysis, restore=None, summary=None):
    task, app, original, current = before
    task_id, base, digest = task["id"], original["digest"], project["digest"]
    requirements = env._safe_requirements(analysis["requirements"])
    filename, source = env.validate_python_upload(project["entry"].rsplit("/", 1)[-1], project["source"])
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    app_id, revision = app["id"], app["revision"] + 1
    app_dir = env.RPA_APPS_DIR.resolve() / str(app_id)
    versions = app_dir / "versions"
    _check(versions.resolve() == versions and not env._is_link_or_junction(versions), "版本路径无效")
    archive = packages.archive_path(app_dir, digest)
    path = env.RPA_ENVS_DIR.resolve() / f"app_{app_id}_r{revision}_{uuid.uuid4().hex[:8]}"
    path.mkdir(exist_ok=False)
    try:
        facts = asyncio.run(_prepare(path, requirements))
        with database.transaction() as conn:
            _check(_snapshot(conn, task_id, actor) == before, "准备期间任务已变化")
            _check(env._environment_python(path).is_file(), "新环境不可用")
            packages._verified_content(env.RPA_APPS_DIR, original)
            if archive.exists() or archive.is_symlink():
                _check(archive.resolve() == archive and archive.read_bytes() == content, "同名归档冲突")
            else:
                ai_settings.atomic_write(archive, content)
            packages._verified_content(env.RPA_APPS_DIR, dict(original, digest=digest))
            _remember(conn, task, current, original)
            # A rolled-back attempt can leave an unreferenced immutable entry file.
            # Bind this publication to its fresh environment so a retry never overwrites it.
            seed = dict(task, requirements_text=requirements, _version_spec=json.dumps(
                {"entry": project["entry"], "digest": digest, "environment": path.name}, sort_keys=True))
            new = maintenance.version(conn, seed, source, approved=True, kind="project_upload")
            _check(Path(new["path"]).read_text(encoding="utf-8") == source, "新入口核对失败")
            deps.freeze(conn, new["id"], analysis)
            now = database.utc_now()
            conn.execute("UPDATE project_packages SET digest=?,entry=? WHERE app_id=?", (digest, project["entry"], app_id))
            conn.execute("""UPDATE rpa_apps SET script_path=?,script_filename=?,requirements_text=?,env_path=?,revision=?,
                environment_status='ready',environment_error='',install_log=?,updated_by=?,updated_at=? WHERE id=?""",
                (new["path"], filename, requirements, str(path), revision, "项目依赖安装和核验通过", actor["id"], now, app_id))
            conn.execute("""UPDATE tasks SET script_path=?,version=version+1,updated_by=?,updated_at=?
                WHERE id=?""", (new["path"], actor["id"], now, task_id))
            conn.execute("""UPDATE maintenance_policies SET active_version_id=?,version=version+1,
                updated_at=? WHERE task_id=?""", (new["id"], now, task_id))
            _remember(conn, task, new, project, restore)
            description = descriptions.switch(conn, task, current["id"], new["id"], summary)
            facts.update(target="controller", version_id=new["id"], project_digest=digest)
            conn.execute("""INSERT INTO environment_records(app_id,revision,version_id,env_path,requirements_hash,
                target,status,evidence,completed_at) VALUES(?,?,?,?,?,'controller','ready',?,?)""",
                (app_id, revision, new["id"], str(path), deps.digest(requirements), json.dumps(facts), now))
            action = "restore_project_package" if restore is not None else "update_project_package"
            origin = f"恢复 v{restore} 为" if restore is not None else "更新为"
            security.write_audit(request, actor, action, target_type="task", target_id=task_id,
                summary=f"本机 ZIP {origin} v{new['sequence']}，{base} → {digest}，未触发运行", conn=conn)
            after = _snapshot(conn, task_id, actor)
            for field in ("trigger_type", "trigger_config", "target_host_id", "enabled", "next_run_at",
                          "last_run_at", "name", "timeout_seconds", "created_by"):
                _check(after[0][field] == task[field], "任务配置发生变化，取消发布")
            _check(after[2]["digest"] == digest and after[2]["entry"] == project["entry"]
                   and after[3]["id"] == new["id"], "版本回读不一致")
            _check(after[0]["description"] == description, "任务说明回读不一致")
            result = _status(after)
            if summary is not None:
                result.update(description=description, description_notice=summary.get("notice",""))
            return result
    except Exception:
        # Only discard our unpublished venv. An ambiguous commit never invalidates an active environment.
        live = database.fetch_one("SELECT env_path FROM rpa_apps WHERE id=?", (app_id,))
        if live and live["env_path"] == app["env_path"]:
            env._remove_candidate_environment(path, app_id=app_id, revision=revision, active_env_path=live["env_path"])
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", type=int)
    parser.add_argument("--user", required=True)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--base")
    parser.add_argument("--version", type=int)
    parser.add_argument("--sha256")
    parser.add_argument("--decisions", default="[]")
    args = parser.parse_args()
    password = getpass.getpass("SpiderFly password: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\r\n")
    user = security.authenticate_user(args.user, password)
    _check(user is not None, "登录失败")
    actor = security.super_admin_user(user)
    if args.archive is None:
        return inspect_active(args.task, actor)
    _check(args.base and args.version and args.sha256, "请指定原版本、原包和新包的完整摘要")
    request = Request({"type": "http", "client": ("local-cli", 0), "headers": []})
    with args.archive.open("rb") as stream:
        content = stream.read(packages.MAX_ARCHIVE_BYTES + 1)
    return release(request, actor, args.task, content, base=args.base, version=args.version,
                   digest=args.sha256, decisions=json.loads(args.decisions))


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False))
    except HTTPException as exc:
        sys.exit(str(exc.detail))
    except (RuntimeError, ValueError, OSError) as exc:
        sys.exit(str(exc))
