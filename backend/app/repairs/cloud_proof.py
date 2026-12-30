"""Append the outcome of a completed maintenance run to its project history."""
from datetime import datetime
import logging
from threading import Lock

from .. import database as db
from ..services import yingdao_read
from . import local_cases


_log_lock = Lock()


def changelog(binding, key, version):
    try:
        with _log_lock:
            root, _ = local_cases.project(binding['task']['path'])
            docs = root / 'docs'
            docs.mkdir(exist_ok=True)
            path = docs / 'CHANGELOG.md'
            if (docs.resolve(strict=True) != docs or docs.is_symlink() or docs.is_junction()
                    or path.is_symlink() or path.resolve() != path
                    or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1))):
                raise ValueError()
            stamp = datetime.fromisoformat(db.utc_now()).astimezone(yingdao_read.CN).date()
            step = binding['workflow']
            fields = [' '.join(step[k].split()).replace('|', '｜') for k in ('cause', 'fix', 'verification')]
            with path.open('a+', encoding='utf8') as stream:
                stream.seek(0)
                last = ''
                for last in stream:
                    if last.rstrip().endswith(f'| case_id={key}'):
                        return
                if last and not last.endswith('\n'):
                    stream.write('\n')
                stream.write(' | '.join([str(stamp), *fields, version, f'case_id={key}']) + '\n')
    except Exception as exc:
        logging.getLogger(__name__).warning('维护记录追加失败 %s (%s)', key, type(exc).__name__)
