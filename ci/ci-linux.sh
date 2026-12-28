#!/usr/bin/env bash
# ClassLens 合并门 CI（Linux，云效 Flow 公共构建集群 alinux3／本地 ubuntu）：pytest 契约＋离线 e2e。
# 不含 cloud key、不调付费 ASR：smoke_check/在线 e2e 留本地人工门（见 docs/repo-setup.md）。
# 本地 Linux/WSL 复跑：bash ci/ci-linux.sh
set -euo pipefail
cd "$(dirname "$0")/.."

# 0) 包管理器：Flow 官方公共镜像仅 alinux3（dnf/yum）；本地 ubuntu 走 apt
PKG=""
if command -v apt-get >/dev/null 2>&1; then PKG=apt
elif command -v dnf >/dev/null 2>&1; then PKG=dnf
elif command -v yum >/dev/null 2>&1; then PKG=yum
fi

# 0.5) curl 先行（内网镜像探测要用）
if ! command -v curl >/dev/null 2>&1; then
  case "$PKG" in
    apt) apt-get update -y; apt-get install -y --no-install-recommends curl ca-certificates ;;
    dnf|yum) "$PKG" install -y curl ;;
  esac
fi
PIP_INDEX=https://mirrors.aliyun.com/pypi/simple/
if [ "$PKG" != apt ] && [ -n "$PKG" ]; then
  # alinux3 镜像自带 docker-ce/epel 海外源：元数据几十 MB 且仅几十 kB/s（首跑实测 epel 14MB 耗 5:36），本门用不到，禁用
  "$PKG" config-manager --set-disabled 'docker-ce*' epel 2>/dev/null \
    || sed -i 's/^enabled *= *1/enabled=0/' /etc/yum.repos.d/docker-ce*.repo /etc/yum.repos.d/epel*.repo 2>/dev/null || true
  # 公共集群即阿里云 ECS：探测内网镜像（无出口带宽限制），探不通回落公网源
  if curl -fsS --max-time 8 -o /dev/null http://mirrors.cloud.aliyuncs.com/alinux/3/os/x86_64/repodata/repomd.xml; then
    sed -i 's|mirrors.aliyun.com|mirrors.cloud.aliyuncs.com|g' /etc/yum.repos.d/*.repo
    # 内网镜像 HTTPS 证书只覆盖 mirrors.aliyun.com/ssl.aliyuncs.com（首跑实测 hostname mismatch），
    # 故 pip 走内网 http＋trusted-host（阿里云 ECS 官方用法）；yum baseurl 本就是 http 不受影响
    PIP_INDEX=http://mirrors.cloud.aliyuncs.com/pypi/simple/
    echo "using aliyun internal mirrors"
  fi
fi

# 1) Python >=3.10（优先 3.11+；镜像过旧时按发行版补 python3.11）
PY=""
for c in python3.13 python3.12 python3.11 python3; do
  if command -v "$c" >/dev/null 2>&1; then
    ok="$("$c" -c 'import sys;print(sys.version_info[:2]>=(3,10))' 2>/dev/null || echo False)"
    if [ "$ok" = "True" ]; then PY="$c"; break; fi
  fi
done
if [ -z "$PY" ]; then
  case "$PKG" in
    apt) apt-get update -y; apt-get install -y --no-install-recommends python3.11 python3.11-venv ;;
    dnf|yum) "$PKG" install -y --setopt=install_weak_deps=False python3.11 python3.11-pip ;;
    *) echo "no package manager available to install python3.11" >&2; exit 1 ;;
  esac
  PY=python3.11
fi
"$PY" -m venv .venv-ci
. .venv-ci/bin/activate
# 内网 http 源失败时回落公网 https（证书覆盖 mirrors.aliyun.com），保证单轮内自愈
pip install -q -i "$PIP_INDEX" --trusted-host mirrors.cloud.aliyuncs.com -r server/requirements.txt \
  || pip install -q -i https://mirrors.aliyun.com/pypi/simple/ -r server/requirements.txt
python -m pytest tests/contract -q

# 2) Node >=18 ＋ pnpm 9（lockfileVersion 9.0）＋ Playwright chromium
if ! command -v node >/dev/null 2>&1 || [ "$(node -p 'process.versions.node.split(".")[0]')" -lt 18 ]; then
  # 发行版无关：npmmirror 直取 node20 二进制包（公共集群固定 linux/amd64）
  curl -fsSL https://registry.npmmirror.com/-/binary/node/v20.18.1/node-v20.18.1-linux-x64.tar.gz -o /tmp/node20.tar.gz
  tar -xzf /tmp/node20.tar.gz -C /usr/local --strip-components=1
  rm -f /tmp/node20.tar.gz
fi
node -v
npm config set registry https://registry.npmmirror.com
npm i -g pnpm@9
pnpm config set registry https://registry.npmmirror.com
pnpm install --frozen-lockfile
export PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright
if [ "$PKG" = apt ]; then
  pnpm exec playwright install --with-deps chromium
else
  # alinux3/RHEL 系：playwright install-deps 仅支持 debian 系，手工补 chromium 运行库
  "$PKG" install -y --setopt=install_weak_deps=False nss nspr atk at-spi2-atk cups-libs libdrm libXcomposite libXdamage \
    libXext libXfixes libXrandr libXrender libXi libXtst mesa-libgbm pango cairo \
    alsa-lib libxkbcommon libX11 libxcb dbus-libs expat
  "$PKG" install -y google-noto-sans-cjk-ttc-fonts || echo "warn: CJK fonts missing, screenshots may show tofu"
  pnpm exec playwright install chromium
fi

# 3) 离线 e2e（webServer 用 venv python 起静态服务；forceOffline 不依赖 8000 后端）
CLASSLENS_PYTHON="$PWD/.venv-ci/bin/python" CLASSLENS_PORT=8090 pnpm e2e
echo CI_GATE_OK
