#!/usr/bin/env python3
"""Detach an MCP server process from the invoking shell session."""

from __future__ import annotations

import os
import sys


def main() -> int:
    if len(sys.argv) != 6:
        print("usage: daemonize.py PYTHON MODULE REPO_ROOT LOG_FILE PID_FILE", file=sys.stderr)
        return 2

    python_bin, module, repo_root, log_file, pid_file = sys.argv[1:]
    read_fd, write_fd = os.pipe()
    first_child = os.fork()
    if first_child > 0:
        os.close(write_fd)
        raw_pid = os.read(read_fd, 64).decode("ascii").strip()
        os.close(read_fd)
        os.waitpid(first_child, 0)
        if not raw_pid:
            print("daemon process did not report a pid", file=sys.stderr)
            return 1
        print(raw_pid)
        return 0

    os.close(read_fd)
    os.setsid()
    second_child = os.fork()
    if second_child > 0:
        os._exit(0)

    stdin_fd = os.open(os.devnull, os.O_RDONLY)
    log_fd = os.open(log_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    os.dup2(stdin_fd, sys.stdin.fileno())
    os.dup2(log_fd, sys.stdout.fileno())
    os.dup2(log_fd, sys.stderr.fileno())
    os.close(stdin_fd)
    os.close(log_fd)

    daemon_pid = str(os.getpid())
    with open(pid_file, "w", encoding="utf-8") as stream:
        stream.write(f"{daemon_pid}\n")
    os.write(write_fd, daemon_pid.encode("ascii"))
    os.close(write_fd)

    os.chdir(repo_root)
    env = os.environ.copy()
    repo_path = repo_root
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{repo_path}:{existing_pythonpath}" if existing_pythonpath else repo_path
    os.execve(python_bin, [python_bin, "-m", module], env)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
