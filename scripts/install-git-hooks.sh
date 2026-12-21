#!/usr/bin/env bash
# 启用受版本管理的仓库 Git hooks（.githooks）：pre-push 门禁 + Git LFS 钩子。
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"

git config --local core.hooksPath .githooks
chmod +x .githooks/*

echo "已启用仓库 Git hooks：core.hooksPath=.githooks"
echo "pre-push 会运行 scripts/verify --all，并保留 Git LFS 的 pre-push 校验。"
