"""Read-only advice for the creation form. No task, receipt or schedule is written here."""
import hashlib
import io
import json
from zipfile import BadZipFile, ZipFile

from .. import database, environments, project_packages
from ..project_archive import _members
from ..scheduling import INTERVAL_SECONDS, normalize_trigger
from . import creation_requests


def _rule(kind, encoded):
    config = normalize_trigger(kind, json.loads(encoded))
    if kind == 'interval':
        return config['value'] * INTERVAL_SECONDS[config['unit']]
    return config


def _files(content):
    # ZIP order, compression and timestamps can differ when the same project is repacked.
    with ZipFile(io.BytesIO(content)) as archive:
        members, directories = _members(archive)
        files = {}
        for path, item in members.items():
            with archive.open(item) as stream:
                files[path] = hashlib.file_digest(stream, 'sha256').digest()
        return files, set(directories)


def find_matches(*, actor_id, request_id, name, host_id, kind, config, filename, content,
                 project=None, project_content=None):
    rule = _rule(kind, config)
    params = {'host': host_id, 'kind': kind}
    if project:
        program = 'JOIN project_packages p ON p.app_id=t.app_id AND p.entry=:entry'
        params['entry'] = project['entry']
    else:
        _, source = environments.validate_python_upload(filename, content)
        params['source'] = source.replace('\r\n', '\n').replace('\r', '\n')
        program = """
            JOIN maintenance_policies m ON m.task_id=t.id
            JOIN task_code_versions v ON v.id=m.active_version_id AND v.task_id=t.id
                                      AND v.source=:source
            LEFT JOIN project_packages p ON p.app_id=t.app_id
        """
    with database.connection() as conn:
        conn.execute('BEGIN')
        # Let the existing upload path replay a committed receipt or report a name conflict.
        if creation_requests.find(conn, actor_id, 'task', request_id):
            return []
        if conn.execute('SELECT 1 FROM rpa_apps WHERE name=? AND archived=0', (name.strip(),)).fetchone():
            return []
        if not project and not database.table_exists(conn, 'maintenance_policies'):
            return []
        rows = conn.execute(f"""
            SELECT t.id, t.name, t.enabled, t.trigger_config, t.app_id, p.digest
            FROM tasks t JOIN rpa_apps a ON a.id=t.app_id AND a.archived=0
            {program}
            WHERE t.archived=0 AND t.target_host_id IS :host AND t.trigger_type=:kind
              AND p.app_id IS {'NOT NULL' if project else 'NULL'}
            ORDER BY t.enabled DESC, t.id DESC
        """, params).fetchall()

    # Close the database snapshot before doing any archive I/O.
    matches = []
    incoming = None
    for row in rows:
        try:
            if _rule(kind, row['trigger_config']) != rule:
                continue
            if project and row['digest'] != project['digest']:
                if incoming is None:
                    incoming = _files(project_content)
                saved = project_packages._verified_content(environments.RPA_APPS_DIR, row)
                if _files(saved) != incoming:
                    continue
        except (ValueError, TypeError, OSError, BadZipFile, RuntimeError):
            # An unreadable old record must not block a valid upload.
            continue
        matches.append({'id': row['id'], 'name': row['name'], 'enabled': bool(row['enabled'])})
    return matches
