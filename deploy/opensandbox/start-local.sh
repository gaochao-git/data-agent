#!/usr/bin/env bash
# 本地管理 OpenSandbox server（macOS/Linux 通用，默认使用本目录实际配置 config.toml）
# 用法: ./start-local.sh [run|start|stop|restart|status]
#   run(默认) 前台运行，Ctrl+C 停止
#   start     后台启动（pid 与控制台输出放在 .run/）
#   stop      停止进程
#   restart   重启后台进程
#   status    查看运行状态、监听地址与健康检查
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_PATH="${OPENSANDBOX_CONFIG:-$SCRIPT_DIR/config.toml}"
CONDA_ENV="${OPENSANDBOX_CONDA_ENV:-opensandbox-server}"
RUN_DIR="${OPENSANDBOX_RUN_DIR:-$SCRIPT_DIR/.run}"
PID_FILE="$RUN_DIR/opensandbox-server.pid"
CONSOLE_LOG_FILE="$RUN_DIR/opensandbox-server.console.log"
COMMAND="${1:-run}"

if [[ ! -f "$CONFIG_PATH" ]]; then
  echo "缺少实际配置文件: $CONFIG_PATH" >&2
  echo "请先执行: cp \"$SCRIPT_DIR/config.toml.example\" \"$CONFIG_PATH\" 并按本地环境修改" >&2
  exit 1
fi

# 优先使用独立 conda 环境/venv 中的 server，避免误用 base 环境里的旧版本
resolve_server_bin() {
  SERVER_BIN="${OPENSANDBOX_SERVER_BIN:-}"
  if [[ -z "$SERVER_BIN" ]]; then
    conda_bases=()
    if command -v conda >/dev/null 2>&1; then
      conda_base="$(conda info --base 2>/dev/null || true)"
      if [[ -n "$conda_base" ]]; then
        conda_bases+=("$conda_base")
      fi
    fi
    conda_bases+=(
      "$HOME/miniconda3" "$HOME/anaconda3" "$HOME/miniforge3"
      "$HOME/work/miniconda3" "$HOME/work/anaconda3" "$HOME/work/miniforge3"
    )

    candidates=("/opt/opensandbox/venv/bin/opensandbox-server")
    for base in "${conda_bases[@]}"; do
      candidates+=("$base/envs/$CONDA_ENV/bin/opensandbox-server")
    done

    for candidate in "${candidates[@]}"; do
      if [[ -x "$candidate" ]]; then
        SERVER_BIN="$candidate"
        break
      fi
    done

    if [[ -z "$SERVER_BIN" ]] && command -v opensandbox-server >/dev/null 2>&1; then
      SERVER_BIN="$(command -v opensandbox-server)"
    fi
  fi

  if [[ -z "$SERVER_BIN" ]]; then
    echo "未找到 opensandbox-server，可通过 OPENSANDBOX_SERVER_BIN 指定可执行文件路径" >&2
    exit 1
  fi
}

process_matches_config() {
  local pid="$1"
  local cmdline
  cmdline="$(ps -p "$pid" -o command= 2>/dev/null || true)"
  [[ -n "$cmdline" && "$cmdline" == *"opensandbox-server --config $CONFIG_PATH"* ]]
}

find_running_pid() {
  if [[ -f "$PID_FILE" ]]; then
    local pid
    pid="$(cat "$PID_FILE" 2>/dev/null || true)"
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null && process_matches_config "$pid"; then
      echo "$pid"
      return 0
    fi
    rm -f "$PID_FILE"
  fi
  local pid
  pid="$(pgrep -f "opensandbox-server --config $CONFIG_PATH" 2>/dev/null | head -1 || true)"
  if [[ -n "$pid" ]]; then
    echo "$pid"
  fi
}

cmd_run() {
  resolve_server_bin
  echo "OpenSandbox server: $SERVER_BIN"
  echo "config: $CONFIG_PATH"
  exec "$SERVER_BIN" --config "$CONFIG_PATH"
}

cmd_start() {
  local pid
  pid="$(find_running_pid)"
  if [[ -n "$pid" ]]; then
    echo "OpenSandbox server 已在运行 (pid=$pid)"
    return 0
  fi
  resolve_server_bin
  mkdir -p "$RUN_DIR"
  nohup "$SERVER_BIN" --config "$CONFIG_PATH" >>"$CONSOLE_LOG_FILE" 2>&1 &
  pid=$!
  echo "$pid" >"$PID_FILE"
  sleep 1
  if ! kill -0 "$pid" 2>/dev/null; then
    echo "启动失败，最近日志 ($CONSOLE_LOG_FILE):" >&2
    tail -n 30 "$CONSOLE_LOG_FILE" >&2 || true
    rm -f "$PID_FILE"
    return 1
  fi
  echo "OpenSandbox server 已后台启动 (pid=$pid)"
  echo "server: $SERVER_BIN"
  echo "config: $CONFIG_PATH"
  echo "console log: $CONSOLE_LOG_FILE"
}

cmd_stop() {
  local pid
  pid="$(find_running_pid)"
  if [[ -z "$pid" ]]; then
    echo "OpenSandbox server 未运行"
    rm -f "$PID_FILE"
    return 0
  fi
  kill -TERM "$pid" 2>/dev/null || true
  for _ in $(seq 1 20); do
    if ! kill -0 "$pid" 2>/dev/null; then
      break
    fi
    sleep 0.5
  done
  if kill -0 "$pid" 2>/dev/null; then
    kill -KILL "$pid" 2>/dev/null || true
  fi
  rm -f "$PID_FILE"
  echo "OpenSandbox server 已停止 (pid=$pid)"
}

cmd_status() {
  local pid
  pid="$(find_running_pid)"
  if [[ -z "$pid" ]]; then
    echo "OpenSandbox server 未运行"
    return 1
  fi
  echo "OpenSandbox server 运行中 (pid=$pid)"
  echo "config: $CONFIG_PATH"
  local listen
  listen="$(lsof -nP -a -p "$pid" -iTCP -sTCP:LISTEN 2>/dev/null | awk 'NR==2 {print $9}' || true)"
  if [[ -n "$listen" ]]; then
    echo "监听: $listen"
  fi
  if [[ -n "$listen" ]] && command -v curl >/dev/null 2>&1; then
    local health_host health
    health_host="$(printf '%s' "$listen" | sed -e 's/^\*:/127.0.0.1:/' -e 's/^0\.0\.0\.0:/127.0.0.1:/' -e 's/^\[::\]:/127.0.0.1:/')"
    health="$(curl -fsS --max-time 3 "http://$health_host/health" 2>/dev/null || true)"
    if [[ -n "$health" ]]; then
      echo "health: $health"
    else
      echo "health: 不可用"
    fi
  fi
}

case "$COMMAND" in
  run)
    cmd_run
    ;;
  start)
    cmd_start
    ;;
  stop)
    cmd_stop
    ;;
  restart)
    cmd_stop
    cmd_start
    ;;
  status)
    cmd_status
    ;;
  *)
    echo "用法: $0 [run|start|stop|restart|status]" >&2
    exit 2
    ;;
esac
