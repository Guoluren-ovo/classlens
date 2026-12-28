// 课镜 UI 重设计（MR#13）e2e 选择器兼容核对。
// 基线 docs/reports/redesign-selector-baseline.txt 由 tools/selector_baseline.mjs 从 tests/e2e 提取；
// 本脚本对基线每个原子（#id / .class / [attr="val"]）在改后 web/ 里核对存在性（markup 或 JS 生成或 CSS 钩子）。
// 跑法：node tools/redesign_compat_check.mjs（workdir=classlens）。全 PASS 退出 0，任一缺失退出 1。
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';

const BASELINE = 'docs/reports/redesign-selector-baseline.txt';
const raw = readFileSync(BASELINE);
const text = (raw[0] === 0xff && raw[1] === 0xfe)
  ? raw.toString('utf16le').replace(/^\uFEFF/, '')
  : raw.toString('utf8').replace(/^\uFEFF/, '');
const atoms = text.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, out);
    else if (/\.(html|js|css|json)$/.test(name)) out.push(p);
  }
  return out;
}
const files = walk('web').map((f) => ({ f, s: readFileSync(f, 'utf8') }));
const codeFiles = files.filter((x) => /\.(html|js|css)$/.test(x.f));

function hits(re, pool = codeFiles) {
  return pool.filter((c) => re.test(c.s)).map((c) => c.f);
}

// selector_baseline.mjs 把裸标签 locator('button'/'textarea') 归一为 [data-testid="…"] 伪原子：
// 真实语义是页面里存在 <button>/<textarea> 元素（markup 或 JS 生成）。
const PSEUDO_TAG = {
  button: /(<button[\s>]|el\(\s*['"]button['"]|createElement\(\s*['"]button['"])/,
  textarea: /(<textarea[\s>]|el\(\s*['"]textarea['"]|createElement\(\s*['"]textarea['"])/
};

const results = [];
for (const atom of atoms) {
  let where = [];
  let note = '';
  if (atom[0] === '#') {
    const id = atom.slice(1);
    const re = new RegExp(
      `(id\\s*=\\s*["']${id}["']|id\\s*:\\s*["']${id}["']|getElementById\\(\\s*["']${id}["']|\\$\\(\\s*["']${id}["'])`);
    where = hits(re);
  } else if (atom[0] === '.') {
    const cls = atom.slice(1);
    const re = new RegExp(
      `(class\\s*=\\s*["'][^"']*\\b${cls}\\b|class\\s*:\\s*["'][^"']*\\b${cls}\\b|` +
      `classList\\.[a-zA-Z]+\\(\\s*["']${cls}["']|\\.${cls}(?=[\\s{:.,\\[>+~]))`);
    where = hits(re);
  } else if (atom[0] === '[') {
    const m = atom.match(/^\[([\w-]+)="([^"]+)"\]$/);
    if (!m) { results.push({ atom, ok: false, note: '无法解析的原子' }); continue; }
    const [, attr, val] = m;
    if (attr === 'data-testid' && PSEUDO_TAG[val]) {
      where = hits(PSEUDO_TAG[val], files.filter((x) => /\.(html|js)$/.test(x.f)));
      note = '伪原子（裸标签 locator）：核对 <' + val + '> 元素存在（markup/JS 生成）';
    } else {
      const literal = new RegExp(
        `(${attr}\\s*=\\s*["']${val}["']|["']${attr}["']\\s*:\\s*["']${val}["']|` +
        `setAttribute\\(\\s*["']${attr}["']\\s*,\\s*["']${val}["'])`);
      where = hits(literal);
      if (!where.length) {
        // 动态值（如 data-sid="s_1" 来自 mock 数据）：属性名须在代码里，值须在 web/ 数据/代码里
        const attrRe = new RegExp(`(${attr}\\s*=|["']${attr}["']\\s*:|setAttribute\\(\\s*["']${attr}["'])`);
        const attrWhere = hits(attrRe);
        const valPats = [`["']${val}["']`, `>${val}<`];
        if (/^\d+$/.test(val)) valPats.push(`[:=]\\s*${val}\\s*[,}\\]]`); // JSON 数值（如 pageNo: 3）
        let valWhere = hits(new RegExp(valPats.join('|')), files);
        let dynamic = '动态值：属性名在代码、值在数据（mock/JS）';
        if (!valWhere.length && attrWhere.length) {
          // 动态拼接（如 'data-testid': 'deck-mode-' + opt.value）：
          // 代码里须有 val 的某个带引号前缀（以 - 结尾），且剩余段出现在代码/数据里
          const dashes = [...val.matchAll(/-/g)].map((m) => m.index);
          let prefixOk = false;
          for (const i of dashes) {
            const prefix = val.slice(0, i + 1);
            const rest = val.slice(i + 1);
            if (!rest) continue;
            const pw = hits(new RegExp(`["']${prefix}["']`));
            const rw = hits(new RegExp(`["']${rest}["']|[:=]\\s*${rest}\\s*[,}\\]]`), files);
            if (pw.length && rw.length) {
              valWhere = [...new Set([...pw, ...rw])];
              dynamic = '动态拼接值：前缀 "' + prefix + '" 在代码、余段 "' + rest + '" 在代码/数据';
              prefixOk = true;
              break;
            }
          }
          void prefixOk;
        }
        if (attrWhere.length && valWhere.length) {
          where = [...new Set([...attrWhere, ...valWhere])];
          note = dynamic;
        }
      }
    }
  } else {
    results.push({ atom, ok: false, note: '未知原子形态' });
    continue;
  }
  results.push({ atom, ok: where.length > 0, where, note });
}

const failed = results.filter((r) => !r.ok);
for (const r of results) {
  const ev = r.where && r.where.length ? r.where.slice(0, 3).join(', ') : '—';
  console.log(`${r.ok ? 'PASS' : 'FAIL'}  ${r.atom}${r.note ? '  [' + r.note + ']' : ''}  ${ev}`);
}
console.log(`\n${results.length - failed.length}/${results.length} 原子存在（基线 ${atoms.length} 行）`);
if (failed.length) {
  console.log('缺失：' + failed.map((r) => r.atom).join(' '));
  process.exit(1);
}
console.log('选择器兼容核对：全 PASS');