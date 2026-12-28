// 提取 tests/e2e/*.js 里 locator()/getByTestId() 的选择器原子（#id / .class / [data-*]），
// 作为重设计（MR#13）必须保留的兼容基线。跑法：node tools/selector_baseline.mjs > docs/reports/redesign-selector-baseline.txt
import { readFileSync, readdirSync } from 'node:fs';
const dir = 'tests/e2e';
const atoms = new Set();
for (const f of readdirSync(dir).filter((x) => x.endsWith('.spec.js'))) {
  const src = readFileSync(`${dir}/${f}`, 'utf8');
  const lits = [...src.matchAll(/locator\(\s*'([^']+)'/g), ...src.matchAll(/getByTestId\(\s*'([^']+)'/g)].map((m) => m[1]);
  for (const lit of lits) {
    for (const m of lit.matchAll(/#[\w-]+|\.[\w-]+|\[[^\]]+\]/g)) atoms.add(m[0]);
    if (/^[\w-]+$/.test(lit)) atoms.add(`[data-testid="${lit}"]`);
  }
}
console.log([...atoms].sort().join('\n'));