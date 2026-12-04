#!/usr/bin/env bash
set -euo pipefail

SERVER_NAME="ontology_query_server"
MODULE="mcp_servers.${SERVER_NAME}"
SERVER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SERVER_DIR}/../.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"
RUN_DIR="${SERVER_DIR}/.run"
PID_FILE="${RUN_DIR}/server.pid"
LOG_FILE="${RUN_DIR}/server.log"


process_matches() {
    local pid="$1"
    local command
    command="$(ps -p "${pid}" -o command= 2>/dev/null || true)"
    [[ "${command}" == *"-m ${MODULE}"* ]]
}


find_pid() {
    if [[ -f "${PID_FILE}" ]]; then
        local recorded_pid
        recorded_pid="$(tr -d '[:space:]' < "${PID_FILE}")"
        if [[ -n "${recorded_pid}" ]] && process_matches "${recorded_pid}"; then
            printf '%s\n' "${recorded_pid}"
            return 0
        fi
    fi

    local discovered_pid
    discovered_pid="$(pgrep -f "python.*-m ${MODULE}" | head -n 1 || true)"
    if [[ -n "${discovered_pid}" ]]; then
        printf '%s\n' "${discovered_pid}"
        return 0
    fi
    return 1
}


require_python() {
    if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
        printf 'Python not found: %s\n' "${PYTHON_BIN}" >&2
        exit 1
    fi
    if ! "${PYTHON_BIN}" -c "import mcp" >/dev/null 2>&1; then
        printf 'Python environment is missing MCP SDK: %s\n' "${PYTHON_BIN}" >&2
        exit 1
    fi
}


start_server() {
    if [[ ! -f "${SERVER_DIR}/.env" ]]; then
        printf 'Missing environment file: %s/.env\n' "${SERVER_DIR}" >&2
        exit 1
    fi

    local pid
    if pid="$(find_pid)"; then
        mkdir -p "${RUN_DIR}"
        printf '%s\n' "${pid}" > "${PID_FILE}"
        printf '%s is already running (pid=%s)\n' "${SERVER_NAME}" "${pid}"
        return 0
    fi

    require_python
    mkdir -p "${RUN_DIR}"
    printf 'Starting %s with %s\n' "${SERVER_NAME}" "${PYTHON_BIN}"
    "${PYTHON_BIN}" "${SERVER_DIR}/daemonize.py" \
        "${PYTHON_BIN}" "${MODULE}" "${REPO_ROOT}" "${LOG_FILE}" "${PID_FILE}" >/dev/null

    sleep 1
    pid="$(tr -d '[:space:]' < "${PID_FILE}")"
    if process_matches "${pid}"; then
        printf '%s started (pid=%s, log=%s)\n' "${SERVER_NAME}" "${pid}" "${LOG_FILE}"
        return 0
    fi

    rm -f "${PID_FILE}"
    printf '%s failed to start. Recent log:\n' "${SERVER_NAME}" >&2
    tail -n 40 "${LOG_FILE}" >&2 || true
    exit 1
}


stop_server() {
    local pid
    if ! pid="$(find_pid)"; then
        rm -f "${PID_FILE}"
        printf '%s is not running\n' "${SERVER_NAME}"
        return 0
    fi

    printf 'Stopping %s (pid=%s)\n' "${SERVER_NAME}" "${pid}"
    kill -TERM "${pid}" 2>/dev/null || true
    for _ in $(seq 1 30); do
        if ! process_matches "${pid}"; then
            rm -f "${PID_FILE}"
            printf '%s stopped\n' "${SERVER_NAME}"
            return 0
        fi
        sleep 0.5
    done

    printf '%s did not stop gracefully; sending SIGKILL\n' "${SERVER_NAME}" >&2
    kill -KILL "${pid}" 2>/dev/null || true
    sleep 0.5
    rm -f "${PID_FILE}"
    if process_matches "${pid}"; then
        printf 'Failed to stop %s (pid=%s)\n' "${SERVER_NAME}" "${pid}" >&2
        exit 1
    fi
    printf '%s stopped\n' "${SERVER_NAME}"
}


status_server() {
    local pid
    if pid="$(find_pid)"; then
        printf '%s is running (pid=%s, log=%s)\n' "${SERVER_NAME}" "${pid}" "${LOG_FILE}"
        return 0
    fi
    printf '%s is stopped\n' "${SERVER_NAME}"
    return 3
}


case "${1:-}" in
    start) start_server ;;
    stop) stop_server ;;
    status) status_server ;;
    restart)
        stop_server
        start_server
        ;;
    *)
        printf 'Usage: %s {start|stop|status|restart}\n' "$0" >&2
        exit 2
        ;;
esac
