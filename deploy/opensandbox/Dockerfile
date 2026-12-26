# OpenSandbox 业务沙箱镜像：Python 3.12（最小版本，仅验证 Python 执行链路）
# 构建（在 deploy/opensandbox 目录执行）：
#   docker build -t chatdata-sandbox:3.12 .
# 沙箱默认禁止外网，运行时无法 pip install；后续需要新依赖或系统工具时在此追加并重新构建镜像。
FROM python:3.12-slim-bookworm

ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 TZ=Asia/Shanghai

# 固定为北京时间（镜像内已有 tzdata zoneinfo）
RUN ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo "$TZ" > /etc/timezone
