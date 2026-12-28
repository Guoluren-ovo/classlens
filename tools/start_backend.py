# -*- coding: utf-8 -*-
"""ClassLens 后端启动器：把 classlens.env 注入进程 env 后拉起 uvicorn。

后端 config 优先读已存在的进程 env（其次才 .env），因此日常 cloud/funasr
无需 .env 文件：本启动器读 classlens.env 逐行注入即可。
用法（工作目录任意）：
    .venv/Scripts/python.exe tools/start_backend.py                 # 8000，provider 取自 classlens.env
    .venv/Scripts/python.exe tools/start_backend.py --port 8002 --provider mock --data-dir server/data-test
"""
import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    ap = argparse.ArgumentParser(description="课镜 ClassLens 后端启动器（注入 classlens.env）")
    ap.add_argument('--port', type=int, default=8000)
    ap.add_argument('--provider', default='', help='覆盖 ASR_PROVIDER（mock/cloud/funasr）')
    ap.add_argument('--data-dir', default='', help='覆盖 CLASSLENS_DATA_DIR（隔离实例用）')
    a = ap.parse_args()

    envfile = ROOT / 'classlens.env'
    if envfile.exists():
        for line in envfile.read_text(encoding='utf-8').splitlines():
            m = re.match(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$', line)
            if m:
                os.environ[m.group(1)] = re.sub(r'\s*#.*$', '', m.group(2)).strip()
    else:
        print('WARN: classlens.env not found; using process env / defaults (mock)', flush=True)
    if a.provider:
        os.environ['ASR_PROVIDER'] = a.provider
    if a.data_dir:
        os.environ['CLASSLENS_DATA_DIR'] = a.data_dir

    py = ROOT / '.venv' / 'Scripts' / 'python.exe'
    cmd = [str(py), '-m', 'uvicorn', 'server.app:app', '--host', '127.0.0.1', '--port', str(a.port)]
    print('LAUNCH provider=' + os.environ.get('ASR_PROVIDER', 'mock') + ' port=' + str(a.port), flush=True)
    return subprocess.call(cmd, cwd=str(ROOT))


if __name__ == '__main__':
    sys.exit(main())
