"""Small portable daemonizer used by manage.sh."""

import os
import subprocess
import sys
from pathlib import Path


def main() -> None:
    if len(sys.argv) != 6:
        raise SystemExit("usage: daemonize.py <python> <module> <cwd> <log> <pid>")
    python_bin, module, cwd, log_file, pid_file = sys.argv[1:]
    log_path = Path(log_file)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab") as log_handle:
        process = subprocess.Popen(
            [python_bin, "-m", module],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
            env=os.environ.copy(),
        )
    Path(pid_file).write_text(f"{process.pid}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
