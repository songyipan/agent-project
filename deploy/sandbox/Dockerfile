FROM node:24-bookworm AS node

FROM python:3.13-bookworm

# Debian 主仓库与安全更新统一使用清华 HTTPS 镜像，保留原有版本及签名校验。
RUN sed -i 's|http://deb.debian.org|https://mirrors.tuna.tsinghua.edu.cn|g' \
        /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends unzip \
    && rm -rf /var/lib/apt/lists/*

# 从同为 Debian Bookworm 的官方镜像复制 Node.js 和 npm。
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

COPY --from=ghcr.io/astral-sh/uv:0.12.20 /uv /uvx /usr/local/bin/

# uv 使用阿里云 PyPI；npm 安装 pnpm、pnpm 安装项目依赖时使用 npmmirror。
ENV UV_DEFAULT_INDEX=https://mirrors.aliyun.com/pypi/simple/ \
    NPM_CONFIG_REGISTRY=https://registry.npmmirror.com/ \
    PNPM_CONFIG_REGISTRY=https://registry.npmmirror.com/

RUN npm install --global pnpm@12 \
    && python3 --version \
    && uv --version \
    && node --version \
    && pnpm --version \
    && test "$(pnpm config get registry)" = "https://registry.npmmirror.com/"

# 构建上下文使用项目根目录：docker build -f deploy/sandbox/Dockerfile .
WORKDIR /sandbox_utils
RUN uv init --bare --name sandbox-utils --python 3.13
RUN uv add "aiobotocore==3.9.2"

COPY src/agent_project/infra/storage/minio.py /sandbox_utils/minio.py
RUN uv run --locked python -c "from minio import MinIO"

# 预建每个用户的记忆 Wiki；仅初始化镜像，不覆盖已有 /root 数据卷。
# 当前仍以 root 运行，固定路径约定见 README.md，尚未实现删除/改名保护。
COPY deploy/sandbox/memory/ /root/memory/
RUN mkdir -p /root/memory/scenarios /root/memory/user /root/memory/experience \
    && test -f /root/memory/README.md \
    && test -f /root/memory/INDEX.md \
    && test -f /root/memory/user/INDEX.md \
    && test -f /root/memory/experience/INDEX.md

WORKDIR /root/workspace
