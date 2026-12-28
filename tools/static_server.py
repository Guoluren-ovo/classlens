"""课镜 ClassLens · 开发/内测定向静态服务（替代 python -m http.server）。

为什么不用裸 http.server：它只发 Last-Modified、不发 Cache-Control，
浏览器按 RFC 7234 启发式新鲜度 (Date-Last-Modified)*10% 缓存旧页面，
改版后用户窗口可能数天不更新（2026-12-21 实测命中）。本服务对一切响应
加 Cache-Control: no-store，保证每次加载都取盘上最新文件。

用法：python tools/static_server.py [port] [directory]
默认 8090 / 仓库内 web/。仅开发/内测用途，非生产部署方案。
"""
import sys
import os
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


class NoStoreHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8090
    directory = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'web')
    handler = partial(NoStoreHandler, directory=directory)
    srv = ThreadingHTTPServer(('0.0.0.0', port), handler)
    print(f'serving {directory} on http://0.0.0.0:{port} (Cache-Control: no-store)', flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    main()