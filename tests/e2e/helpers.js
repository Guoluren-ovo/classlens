/* 课镜 ClassLens e2e 公共工具
 * - test：在每个页面加载前注入 localStorage.classlens.forceOffline='1'，
 *   使三个关键流在无后端（离线演示模式）下可重复运行；横幅会显式标注离线。
 * - buildSilentWav：生成指定秒数的静音 PCM16 WAV（Node Buffer），
 *   用于"导入→对齐→回跳"流：时长必须覆盖 mock 句子的时间戳（最大 1230s）。
 */
'use strict';
const fs = require('fs');
const path = require('path');
const { test: base, expect } = require('@playwright/test');

const test = base.extend({
  page: async ({ page }, use) => {
    await page.addInitScript(() => {
      try { localStorage.setItem('classlens.forceOffline', '1'); } catch (e) { /* ignore */ }
    });
    await use(page);
  },
});

/** 生成静音 WAV（单声道 PCM16）。seconds 建议 ≥ 1300 以覆盖 mock 全部时间戳。 */
function buildSilentWav(seconds, sampleRate) {
  sampleRate = sampleRate || 8000;
  const n = Math.floor(seconds * sampleRate);
  const buf = Buffer.alloc(44 + n * 2); // alloc 已清零 = 静音
  buf.write('RIFF', 0);
  buf.writeUInt32LE(36 + n * 2, 4);
  buf.write('WAVE', 8);
  buf.write('fmt ', 12);
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20);   // PCM
  buf.writeUInt16LE(1, 22);   // mono
  buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(sampleRate * 2, 28);
  buf.writeUInt16LE(2, 32);
  buf.writeUInt16LE(16, 34);
  buf.write('data', 36);
  buf.writeUInt32LE(n * 2, 40);
  return buf;
}

/** 静音音频 fixture 自愈：tools/fixtures/*.wav 按"音频不入库"口径被 .gitignore 排除，
 *  全新 clone / CI 检出里没有 sample_audio.wav（video-deck ② 曾在 setInputFiles 处 ENOENT）。
 *  缺失时按 tools/make_fixtures.py 同参生成：60s / 16kHz / 单声道 PCM16 静音（1,920,044 字节）。
 *  返回 sample_audio.wav 的绝对路径。 */
function ensureSampleAudio() {
  const file = path.join(__dirname, '..', '..', 'tools', 'fixtures', 'sample_audio.wav');
  if (!fs.existsSync(file)) {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, buildSilentWav(60, 16000));
  }
  return file;
}

module.exports = { test, expect, buildSilentWav, ensureSampleAudio };
