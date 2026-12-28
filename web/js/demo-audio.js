/**
 * 课镜 ClassLens · 演示音频合成（零依赖）
 * 无麦克风权限或无真实录音时，用本地合成的 WAV 提示音演示完整流程。
 * 诚实标注：这是合成提示音，不是真实课堂录音；转写结果来自内置样例。
 * 暴露全局 window.CLDemo。
 */
(function () {
  'use strict';

  /**
   * 生成 PCM16 单声道 WAV Blob。
   * 每 beepEverySec 秒一段 0.35s 的 440Hz 轻提示音，其余为静音。
   * 默认 8kHz × 1260s ≈ 20MB，覆盖样例课时全部句子时间戳（最大 1230s）。
   */
  function makeDemoWav(opts) {
    opts = opts || {};
    var seconds = opts.seconds || 1260;
    var rate = opts.sampleRate || 8000;
    var beepEvery = opts.beepEverySec || 60;
    var n = Math.floor(seconds * rate);
    var buf = new ArrayBuffer(44 + n * 2);
    var dv = new DataView(buf);
    function wstr(off, s) { for (var i = 0; i < s.length; i++) dv.setUint8(off + i, s.charCodeAt(i)); }
    wstr(0, 'RIFF');
    dv.setUint32(4, 36 + n * 2, true);
    wstr(8, 'WAVE');
    wstr(12, 'fmt ');
    dv.setUint32(16, 16, true);
    dv.setUint16(20, 1, true);       // PCM
    dv.setUint16(22, 1, true);       // mono
    dv.setUint32(24, rate, true);
    dv.setUint32(28, rate * 2, true);
    dv.setUint16(32, 2, true);
    dv.setUint16(34, 16, true);
    wstr(36, 'data');
    dv.setUint32(40, n * 2, true);
    var beepLen = Math.floor(0.35 * rate);
    for (var i = 0; i < n; i++) {
      var t = i / rate;
      var inBeep = (t % beepEvery) < 0.35;
      var v = inBeep ? Math.round(Math.sin(2 * Math.PI * 440 * t) * 0.12 * 32767) : 0;
      dv.setInt16(44 + i * 2, v, true);
    }
    return new Blob([buf], { type: 'audio/wav' });
  }

  window.CLDemo = { makeDemoWav: makeDemoWav };
})();
