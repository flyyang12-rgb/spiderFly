"""Send only independently produced check results. This client never parses failure logs."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import time

from .policy import Strict, Identifier
from .worker import exchange


class Source(Strict):
    controller: str
    asset: Identifier
    reports: str


def check_once(source, post):
    folder = Path(source.reports)
    if not folder.is_absolute() or not folder.is_dir():
        raise ValueError('需要独立核验输出目录')
    checks = post('pending', {})['checks']
    sent = 0
    for item in checks:
        job = item['job']
        if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}', job):
            continue
        path = folder / (job + '.json')
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 8192:
            continue
        try:
            data = json.loads(path.read_text(encoding='utf-8-sig'))
            if (not isinstance(data, dict) or data.pop('asset', None) != source.asset
                    or data.get('job') != job or data.get('ended') != item['ended']):
                continue
            fields = {'job','ended','checked_at','batch','retry_finished','broken','category','expected','actual','baseline'}
            if not data.keys() <= fields:
                continue
            post('check', dict(data, generation=item['generation']))
            sent += 1
        except (ValueError, TypeError, RuntimeError, OSError):
            print('一份独立核验结果暂不可用，等待下轮核对。', file=sys.stderr)
    return sent


def main():
    parser = argparse.ArgumentParser(description='传递独立的只读业务核验结果')
    parser.add_argument('config', type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--pending', action='store_true')
    mode.add_argument('--once', action='store_true')
    mode.add_argument('--watch', action='store_true')
    args = parser.parse_args()
    source = Source.model_validate_json(args.config.read_text(encoding='utf-8-sig'))
    post = exchange(source.controller, source.asset, os.environ.pop('SF_REPAIR_VERIFIER_KEY', ''))
    if args.pending:
        print(json.dumps(post('pending', {}), ensure_ascii=False))
        return
    while True:
        try:
            count = check_once(source, post)
            if count or args.once:
                print(f'已提交 {count} 份核验结果', flush=True)
        except (OSError, ValueError, RuntimeError, KeyError):
            print('暂不能与主控核对，请检查登记与连接。', file=sys.stderr)
            if args.once:
                raise SystemExit(1)
        if args.once:
            break
        time.sleep(30)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, RuntimeError):
        sys.exit('请检查核验服务配置。')
