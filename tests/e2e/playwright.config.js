/* 课镜 ClassLens · Playwright 配置
 * 运行：在本目录 npm i -D @playwright/test && npx playwright install chromium && npx playwright test
 * webServer 自动起静态服务（8080）；解释器优先 CLASSLENS_PYTHON，否则探测当前用户目录下
 * DSH bundled python，再退回 PATH 的 python（源码不含任何机器/用户硬编码路径）。
 * 默认全部走离线演示模式（helpers.js 注入 forceOffline），不依赖 8000 后端。
 */
'use strict';
const path = require('path');
const fs = require('fs');
const os = require('os');

const bundledPython = path.join(os.homedir(), '.dsh', 'dsh-runtimes',
  'dsh-primary-runtime', 'dependencies', 'python', 'python.exe');
const PYTHON = process.env.CLASSLENS_PYTHON ||
  (fs.existsSync(bundledPython) ? bundledPython : 'python');
const webDir = path.resolve(__dirname, '..', '..', 'web');
// 8080 可能被本机其他程序占用（实测 Steam CEF 调试占用 8080）：用 CLASSLENS_PORT 覆盖
const PORT = process.env.CLASSLENS_PORT || '8080';

module.exports = {
  testDir: __dirname,
  timeout: 90000,
  expect: { timeout: 10000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://127.0.0.1:' + PORT,
    viewport: { width: 1280, height: 900 },
    trace: 'retain-on-failure',
  },
  webServer: {
    // no-store 静态服务：裸 http.server 无 Cache-Control，浏览器启发式缓存会供旧页（12/21 实测）
    command: '"' + PYTHON + '" "' + path.resolve(__dirname, '..', '..', 'tools', 'static_server.py') + '" ' + PORT + ' "' + webDir + '"',
    url: 'http://127.0.0.1:' + PORT + '/index.html',
    reuseExistingServer: true,
    timeout: 60000,
  },
};
