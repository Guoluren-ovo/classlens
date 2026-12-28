/**
 * 课镜 ClassLens · IndexedDB 本地音频存储
 * 库名/仓库名与契约 types.ts 常量一致：classlens-local / audio
 * 音频"本地留存、云端即焚"：回跳一律用本地副本（URL.createObjectURL）。
 * 暴露全局 window.CLIDB。
 */
(function () {
  'use strict';
  var DB_NAME = 'classlens-local';
  var STORE = 'audio';
  var FILE_STORE = 'resourceFiles';
  var DB_VERSION = 2;
  var _dbPromise = null;

  function open() {
    if (_dbPromise) return _dbPromise;
    _dbPromise = new Promise(function (resolve, reject) {
      if (!window.indexedDB) { reject(new Error('当前浏览器不支持 IndexedDB')); return; }
      var req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = function () {
        var db = req.result;
        if (!db.objectStoreNames.contains(STORE)) {
          db.createObjectStore(STORE, { keyPath: 'lessonId' });
        }
        if (!db.objectStoreNames.contains(FILE_STORE)) {
          db.createObjectStore(FILE_STORE, { keyPath: 'id' });
        }
      };
      req.onsuccess = function () { resolve(req.result); };
      req.onerror = function () { reject(req.error || new Error('IndexedDB 打开失败')); };
      req.onblocked = function () { reject(new Error('IndexedDB 被其他标签页占用，请关闭后重试')); };
    });
    return _dbPromise;
  }

  function tx(mode, fn) {
    return open().then(function (db) {
      return new Promise(function (resolve, reject) {
        var t = db.transaction(STORE, mode);
        var store = t.objectStore(STORE);
        var out = fn(store);
        t.oncomplete = function () { resolve(out && out.result !== undefined ? out.result : undefined); };
        t.onerror = function () { reject(t.error || new Error('IndexedDB 事务失败')); };
        t.onabort = function () { reject(t.error || new Error('IndexedDB 事务中止')); };
      });
    });
  }

  /** 存音频副本。meta: {filename, durationMs} */
  function saveAudio(lessonId, blob, meta) {
    meta = meta || {};
    var rec = {
      lessonId: lessonId,
      blob: blob,
      mime: blob.type || 'audio/webm',
      filename: meta.filename || (lessonId + '.audio'),
      size: blob.size,
      durationMs: meta.durationMs == null ? null : meta.durationMs,
      savedAt: new Date().toISOString()
    };
    return tx('readwrite', function (store) { return store.put(rec); }).then(function () { return rec; });
  }

  /** 取音频记录（含 blob）；不存在返回 undefined */
  function getAudio(lessonId) {
    return open().then(function (db) {
      return new Promise(function (resolve, reject) {
        var t = db.transaction(STORE, 'readonly');
        var req = t.objectStore(STORE).get(lessonId);
        req.onsuccess = function () { resolve(req.result); };
        req.onerror = function () { reject(req.error); };
      });
    });
  }

  function deleteAudio(lessonId) {
    return tx('readwrite', function (store) { return store.delete(lessonId); });
  }

  /** 仅列出 lessonId 键（避免把大 blob 全读出来） */
  function listKeys() {
    return open().then(function (db) {
      return new Promise(function (resolve, reject) {
        var t = db.transaction(STORE, 'readonly');
        var req = t.objectStore(STORE).getAllKeys();
        req.onsuccess = function () { resolve(req.result || []); };
        req.onerror = function () { reject(req.error); };
      });
    });
  }

  function clearAll() {
    return tx('readwrite', function (store) { return store.clear(); });
  }

  /* ---------- 资源库 v2（2026-12-22）：我的资料离线文件副本（resourceFiles store） ---------- */
  function fileTx(mode, fn) {
    return open().then(function (db) {
      return new Promise(function (resolve, reject) {
        var t = db.transaction(FILE_STORE, mode);
        var store = t.objectStore(FILE_STORE);
        var out = fn(store);
        t.oncomplete = function () { resolve(out && out.result !== undefined ? out.result : undefined); };
        t.onerror = function () { reject(t.error || new Error('IndexedDB 事务失败')); };
        t.onabort = function () { reject(t.error || new Error('IndexedDB 事务中止')); };
      });
    });
  }

  /** 存资料文件副本。meta: {filename, mime} */
  function saveResourceFile(id, blob, meta) {
    meta = meta || {};
    var rec = {
      id: id,
      blob: blob,
      mime: (blob && blob.type) || meta.mime || 'application/octet-stream',
      filename: meta.filename || (id + '.bin'),
      size: blob ? blob.size : 0,
      savedAt: new Date().toISOString()
    };
    return fileTx('readwrite', function (store) { return store.put(rec); }).then(function () { return rec; });
  }

  function getResourceFile(id) {
    return open().then(function (db) {
      return new Promise(function (resolve, reject) {
        var t = db.transaction(FILE_STORE, 'readonly');
        var req = t.objectStore(FILE_STORE).get(id);
        req.onsuccess = function () { resolve(req.result); };
        req.onerror = function () { reject(req.error); };
      });
    });
  }

  function deleteResourceFile(id) {
    return fileTx('readwrite', function (store) { return store.delete(id); });
  }

  function clearResourceFiles() {
    return fileTx('readwrite', function (store) { return store.clear(); });
  }

  window.CLIDB = {
    DB_NAME: DB_NAME,
    STORE: STORE,
    FILE_STORE: FILE_STORE,
    open: open,
    saveAudio: saveAudio,
    getAudio: getAudio,
    deleteAudio: deleteAudio,
    listKeys: listKeys,
    clearAll: clearAll,
    saveResourceFile: saveResourceFile,
    getResourceFile: getResourceFile,
    deleteResourceFile: deleteResourceFile,
    clearResourceFiles: clearResourceFiles
  };
})();
