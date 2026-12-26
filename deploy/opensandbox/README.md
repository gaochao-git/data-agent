# OpenSandbox 独立部署

OpenSandbox 控制面（`opensandbox-server`）的独立部署包：**一台装了 Docker 的机器**专门跑 OpenSandbox server 与其创建的沙箱容器，data-agent 应用通过 HTTP 调用它。

部署方式：**宿主机进程手动启动**（server 不走容器；Docker 只作为沙箱 runtime）。当前暂不使用 systemd，`opensandbox-server.service` 保留为后续可选的托管模板。

## 目录内容

| 文件 | 用途                                                                                            |
|---|-----------------------------------------------------------------------------------------------|
| `conf/config.toml.example` | server 配置模板（`[runtime]` / `[storage]` / `[docker]` / `[egress]` 等）；按实际环境复制为 `conf/config.toml`，不入库 |
| `conf/config.toml` | 本机实际 server 配置，手动启动的 `--config` 参数使用；已 gitignore，不入库                                          |
| `opensandbox-server.service` | systemd unit 模板（当前手动启动不使用，后续可选）                                                               |
| `start-local.sh` | 本地管理脚本：`run/start/stop/restart/status`，读取 `conf/config.toml`，自动定位 conda 环境中的 `opensandbox-server` |
| `Dockerfile` | 自建业务沙箱镜像定义（当前为最小 `python:3.12-slim-bookworm`，仅含 Python，时区固定为 `Asia/Shanghai`，后续按需追加依赖）                              |

本目录不包含以下运行时组件，由 server 按配置在目标机器上拉起：

- `opensandbox/execd`、`opensandbox/egress`：server 创建沙箱时使用的 sidecar 镜像（版本见 `conf/config.toml.example`）
- 业务沙箱镜像 `chatdata-sandbox:3.12`：由本目录 `Dockerfile` 自建，data-agent 侧 `OPENSANDBOX_IMAGE` 指定；沙箱默认断网，需要新增 Python 依赖或系统工具时修改 `Dockerfile` 重新构建并分发到沙箱宿主机
- 共享存储：宿主机需把 data-agent 的 `CHAT_DATA_HOME` 以**相同绝对路径**挂载进来

## 前置条件

- Linux + Docker Engine 20.10+（server 进程需要访问 `/var/run/docker.sock`）
- Linux 内核支持 nftables（模板 `[egress] mode = "dns+nft"` 依赖它做 L3/L4 默认拒绝；不支持 gVisor，使用 runc 或 Kata）
- Python 3.10+
- 共享存储（`CHAT_DATA_HOME`）需要在 data-agent 机器与沙箱机上使用**相同绝对路径**挂载（例如 `/data/chat_data`），且内容为同一份存储；沙箱命令默认以 data-agent 应用进程的 uid/gid 执行（通过 `RunCommandOpts.uid/gid` 下发，可用 `OPENSANDBOX_COMMAND_UID/GID` 覆盖），因此该 uid/gid 在沙箱机侧也必须对共享存储有写权限（避免 NFS `root_squash`、跨机用户映射差异导致写失败或属主不一致）
- 沙箱机内网 IP，data-agent 机器可访问：`8090`（控制面）与 `40000-60000`（沙箱数据面端口段）
- 镜像准备：
  ```bash
  # 基础镜像（Dockerfile 的 FROM；首次构建需要能拉取，网络受限时可先单独 docker pull）
  docker pull python:3.12-slim-bookworm
  docker pull opensandbox/execd:release-1.3.1
  docker pull opensandbox/egress:release-1.3.1

  # 自建业务沙箱镜像（在本目录执行；当前基于 python:3.12-slim-bookworm，不含 Ubuntu；
  # 需要 Python 依赖或系统工具时改 Dockerfile 后重建）
  docker build -t chatdata-sandbox:3.12 .
  # 离线分发到沙箱宿主机（docker save 的 tar 已包含全部层，无需再单独分发基础镜像）：
  # docker save chatdata-sandbox:3.12 -o chatdata-sandbox-3.12.tar
  # docker load -i chatdata-sandbox-3.12.tar
  ```

## 部署步骤

1. 安装 server（版本与 execd/egress 同为 `1.3.1`）：

   ```bash
   python3 -m venv /opt/opensandbox/venv
   /opt/opensandbox/venv/bin/pip install opensandbox-server==1.3.1
   ```

2. 在仓库目录内准备配置与密钥（当前手动部署，不使用 `/etc/opensandbox`；后续改用 systemd 时把 `conf/config.toml` 复制为 `/etc/opensandbox/conf/config.toml`）：

   ```bash
   cd deploy/opensandbox
   cp conf/config.toml.example conf/config.toml   # 已有本地 conf/config.toml 时不要覆盖
   chmod 600 conf/config.toml
   ```

   - 修改 `conf/config.toml`：`storage.allowed_host_paths` 改为共享存储挂载路径；`docker.host_ip` 与 `docker.publish_host` 改为沙箱机内网 IP
   - 在 `conf/config.toml` 的 `[server]` 写 `api_key = "<明文 API Key>"`；留空时不启用单租户鉴权（仅限本机调试）
   - `conf/config.toml` 已加入 `.gitignore`，不要提交真实环境配置和密钥

3. 启动与管理 server：

   ```bash
   cd deploy/opensandbox
   ./start-local.sh          # 前台运行，Ctrl+C 停止
   ./start-local.sh start    # 后台启动（pid 在 pid/）
   ./start-local.sh status   # 查看运行状态、监听地址与 health
   ./start-local.sh stop     # 停止
   ./start-local.sh restart  # 重启后台进程
   ```

   - 脚本读取 `conf/config.toml`，自动在 `opensandbox-server` conda 环境或 `/opt/opensandbox/venv/bin` 中定位可执行文件
   - 日志由 `conf/config.toml` 的 `[log]` 配置，server 自己写 `file_path` / `access_file_path`；启动脚本不解析或改写日志配置，后台模式 stdout/stderr 丢弃（启动失败时查看配置日志，或前台执行 `./start-local.sh` 排查）
   - OpenSandbox server 本身不支持 pid 文件配置，pid 由启动脚本维护在 `OPENSANDBOX_RUN_DIR`（默认 `pid/`）下
   - 可用环境变量覆盖：`OPENSANDBOX_CONFIG`（配置文件路径）、`OPENSANDBOX_SERVER_BIN`（可执行文件路径）、`OPENSANDBOX_RUN_DIR`（pid 目录）；若设置 `OPENSANDBOX_SERVER_API_KEY`，它会覆盖 `conf/config.toml` 的 `server.api_key`
   - server 进程需要能访问 Docker socket（例如当前用户属于 `docker` 组）。当前不启用 systemd；后续需要托管时再使用 `opensandbox-server.service`。

4. 验证：

   ```bash
   curl -fsS http://127.0.0.1:8090/health
   curl -fsS http://127.0.0.1:8090/version
   # 在 data-agent 机器上验证连通性
   curl -fsS http://<SANDBOX_HOST_INTRANET_IP>:8090/health
   ```

## data-agent 侧配置

在 data-agent 机器的环境配置文件（`server/conf/.env-{env}`，本地 dev 为 `server/conf/.env-dev`）中：

```
OPENSANDBOX_URL=http://<SANDBOX_HOST_INTRANET_IP>:8090
OPENSANDBOX_API_KEY=<SM4 加密后的 API Key，明文与沙箱机 conf/config.toml 的 server.api_key 一致>
OPENSANDBOX_IMAGE=chatdata-sandbox:3.12
```

业务镜像演进：需要新增 Python 包或 CLI 工具时，修改本目录 `Dockerfile` 后重新 `docker build`、`docker save`、在沙箱宿主机 `docker load`，再更新 `OPENSANDBOX_IMAGE` 的 tag（建议每次变更递增 tag，避免宿主机缓存旧镜像）。

防火墙只需放行 data-agent 机器到沙箱机的 `8090` 与 `40000-60000`（端口段按并发量可收窄，但范围至少跨 100）。

## 沙箱网络策略

模板 `[egress] mode = "dns+nft"` 与 data-agent 默认的 `OPENSANDBOX_NETWORK_DEFAULT_ACTION=deny`（`OPENSANDBOX_NETWORK_ALLOW_TARGETS` 为空）配合时：

- 外部域名解析由 egress DNS 代理直接返回 `NXDOMAIN`，不会转发到上游 DNS；
- nftables 默认拒绝直连 IP、未放行端口和 DoT 等绕过路径，沙箱不能主动访问外部网络；
- 如需放行特定域名/地址，在 data-agent 侧配置 `OPENSANDBOX_NETWORK_ALLOW_TARGETS`；
- 不要改成 `mode = "dns"`：该模式只过滤域名，无法阻断直接按 IP 发起的连接。也不要设置 `OPENSANDBOX_NETWORK_DEFAULT_ACTION=allow`，否则请求不带 `networkPolicy`，server 不会挂载 egress sidecar。

## 升级与运维注意

- 升级时 **server、`execd_image`、`egress.image` 同版本一起升**（当前目标版本 `1.3.1`）
- 1.3.0 起 `runtime.execd_run_as_init` 默认 `true`（server 注入 `EXECD_INIT=1`，execd 接管沙箱进程树）；如业务沙箱镜像不兼容可显式设 `false` 回退经典拓扑
- 单机为单点；当前手动启动不会自动拉起，data-agent 侧对 OpenSandbox 不可达已有可读降级。高可用不是靠前置 nginx，需多宿主或用官方 Kubernetes 部署
- 改 `conf/config.toml` 后执行 `./start-local.sh restart`（前台运行时先 `Ctrl+C` 再重新启动）；以后若启用 systemd，则改用 `systemctl restart opensandbox-server`
