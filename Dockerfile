# syntax=docker/dockerfile:1

# 第一阶段：构建 React 前端
FROM node:22-alpine AS web-builder

WORKDIR /build/web

COPY web/package.json web/package-lock.json ./
RUN npm ci

COPY web/ ./
RUN npm run build


# 第二阶段：构建 Python 运行镜像
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 先复制安装项目所需文件
COPY pyproject.toml README.md ./
COPY src/ ./src/

# 安装 KamaClaude 及其依赖
RUN pip install .

# 复制数据库迁移文件
COPY alembic.ini ./
COPY alembic/ ./alembic/

# 复制 React 构建产物
COPY --from=web-builder /build/web/dist ./web/dist

# 创建运行目录和非 root 用户
RUN useradd --create-home --uid 10001 kama \
    && mkdir -p /workspace /home/kama/.kama \
    && chown -R kama:kama /app /workspace /home/kama

USER kama

EXPOSE 7437 8000

CMD ["kama-core"]