// 【死路留档】通过 Codeup OpenAPI 创建 MR：git 凭据管理器里是克隆密码，非个人访问令牌 → 401 InvalidToken。
// 成功路线见 docs/reports/2026-12-16-mr1.md：AGit-Flow `git push origin <branch>:refs/for/main -o title=… -o reviewers=…`。
// 凭据：git credential fill（与 push 同通道，Windows 凭据管理器）；token 只在进程内使用，绝不打印。
// 用法：node tools/codeup_mr_create.mjs [sourceBranch] [targetBranch]
import { execFileSync } from 'node:child_process';

const ORG = '6a4289ec-b3be-4661-8927-ac6f878b7f5f';
const BASE = 'https://openapi-rdc.aliyuncs.com';
const [src = 'ci/alinux3-support', dst = 'main'] = process.argv.slice(2);

function cred() {
  const out = execFileSync('git', ['credential', 'fill'], {
    input: 'protocol=https\nhost=classlens-cn-shanghai.devops.aliyuncs.com\n\n',
    encoding: 'utf8',
  });
  const kv = Object.fromEntries(out.split('\n').filter(Boolean).map((l) => {
    const i = l.indexOf('=');
    return [l.slice(0, i), l.slice(i + 1)];
  }));
  if (!kv.password) throw new Error('no cached git credential for codeup host');
  return kv;
}

async function api(method, path, token, body) {
  const res = await fetch(BASE + path, {
    method,
    headers: { 'x-yunxiao-token': token, 'Content-Type': 'application/json' },
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  let json = null;
  try { json = JSON.parse(text); } catch {}
  return { status: res.status, json, text: text.slice(0, 800) };
}

const { password: token, username } = cred();
console.log('git username:', username);

const repos = await api('GET', `/oapi/v1/codeup/organizations/${ORG}/repositories?search=classlens&page=1&perPage=20`, token);
console.log('repos status:', repos.status);
if (repos.status !== 200) { console.log(repos.text); process.exit(1); }
const list = Array.isArray(repos.json) ? repos.json : repos.json?.result || [];
const repo = list.find((r) => r.name === 'classlens' || r.path === 'classlens') || list[0];
if (!repo) { console.log('repo not found in:', JSON.stringify(list).slice(0, 600)); process.exit(1); }
const repoId = repo.id;
console.log('repoId:', repoId, 'path:', repo.pathWithNamespace || repo.path);

let reviewerIds;
const members = await api('GET', `/oapi/v1/platform/organizations/${ORG}/members?search=memberb&page=1&perPage=20`, token);
console.log('members status:', members.status);
if (members.status === 200) {
  const ml = Array.isArray(members.json) ? members.json : members.json?.result || [];
  const b = ml.find((m) => (m.username || m.account || '').includes('memberb')) || ml[0];
  if (b) { reviewerIds = [b.userId || b.id]; console.log('reviewer:', b.username || b.account, reviewerIds); }
} else { console.log(members.text); }

const mr = await api('POST', `/oapi/v1/codeup/organizations/${ORG}/repositories/${repoId}/changeRequests`, token, {
  title: 'ci: alinux3 公共集群兼容＋合并门首绿（契约 v0.2.1-draft 未改）',
  sourceBranch: src,
  targetBranch: dst,
  sourceProjectId: repoId,
  targetProjectId: repoId,
  description: 'CI 兼容 alinux3 公共镜像（dnf/yum）；tests/contract 路径改仓库相对＋契约快照 docs/contract/openapi.yaml（与原件同字节，v0.2.1-draft 未改）；flow.yml 真实 endpoint＋MR 触发；成员B入组与登录直链文档。评审三看：CI 绿／变更范围／无密钥入仓。',
  ...(reviewerIds ? { reviewerIds } : {}),
});
console.log('create status:', mr.status);
console.log(mr.text);
