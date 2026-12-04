"""SSH client used only for slow-query log collection."""

import io
import os

import paramiko

from .config import MCP_DIAG_SSH_KEY_FILE, MCP_DIAG_SSH_PORT, MCP_DIAG_SSH_USERNAME
from .output import debug_log


class SSHClient:
    def __init__(
        self,
        host: str,
        port: int | None = None,
        username: str | None = None,
        password: str | None = None,
        key_file: str | None = None,
    ):
        self.host = host
        self.port = port if port is not None else MCP_DIAG_SSH_PORT
        self.username = username if username is not None else MCP_DIAG_SSH_USERNAME
        self.password = password
        self.key_file = key_file if key_file is not None else MCP_DIAG_SSH_KEY_FILE
        self._client: paramiko.SSHClient | None = None

    def _load_private_key(self, key_path: str) -> paramiko.PKey:
        expanded_key_path = os.path.expanduser(key_path)
        key_loaders = (
            ("Ed25519", getattr(paramiko, "Ed25519Key", None)),
            ("RSA", getattr(paramiko, "RSAKey", None)),
            ("ECDSA", getattr(paramiko, "ECDSAKey", None)),
        )

        last_error: Exception | None = None
        for key_type_name, key_cls in key_loaders:
            if key_cls is None:
                continue
            try:
                pkey = key_cls.from_private_key_file(expanded_key_path)
                debug_log(f"[SSH {self.host}] loaded private key type={key_type_name} path={expanded_key_path}")
                return pkey
            except paramiko.PasswordRequiredException as exc:
                raise ValueError(f"SSH 私钥需要口令，当前不支持带口令私钥: {expanded_key_path}") from exc
            except Exception as exc:
                last_error = exc

        try:
            with open(expanded_key_path, encoding="utf-8") as f:
                key_text = f.read()
            for key_type_name, key_cls in key_loaders:
                if key_cls is None:
                    continue
                try:
                    pkey = key_cls.from_private_key(io.StringIO(key_text))
                    debug_log(
                        f"[SSH {self.host}] loaded private key(type=text) type={key_type_name} path={expanded_key_path}"
                    )
                    return pkey
                except paramiko.PasswordRequiredException as exc:
                    raise ValueError(f"SSH 私钥需要口令，当前不支持带口令私钥: {expanded_key_path}") from exc
                except Exception as exc:
                    last_error = exc
        except Exception as exc:
            last_error = exc

        raise ValueError(f"无法解析 SSH 私钥文件: {expanded_key_path}, err={last_error}")

    def connect(self) -> paramiko.SSHClient:
        if self._client is not None:
            return self._client

        self._client = paramiko.SSHClient()
        self._client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        connect_kwargs = {
            "hostname": self.host,
            "port": self.port,
            "username": self.username,
            "timeout": 5,
            "allow_agent": False,
            "look_for_keys": False,
        }

        if self.key_file and os.path.exists(os.path.expanduser(self.key_file)):
            expanded_key_path = os.path.expanduser(self.key_file)
            connect_kwargs["pkey"] = self._load_private_key(expanded_key_path)
            debug_log(
                f"[SSH {self.host}] connect with key username={self.username} "
                f"port={self.port} key_file={expanded_key_path}"
            )
        elif self.password:
            connect_kwargs["password"] = self.password
            debug_log(f"[SSH {self.host}] connect with password username={self.username} port={self.port}")
        else:
            debug_log(f"[SSH {self.host}] connect without password/key username={self.username} port={self.port}")

        self._client.connect(**connect_kwargs)
        return self._client

    def exec_command(self, command: str, timeout: int = 30) -> tuple:
        debug_log(f"[SSH {self.host}] {command}")
        client = self.connect()
        _stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
        return stdout.read().decode(), stderr.read().decode()

    def get_sftp(self) -> paramiko.SFTPClient:
        return self.connect().open_sftp()

    def close(self) -> None:
        if self._client:
            self._client.close()
            self._client = None

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()


def get_ssh_client(host: str) -> SSHClient:
    return SSHClient(host)
