# OpenSandbox 独立部署

OpenSandbox 控制面（`opensandbox-server`）的独立部署包：**一台装了 Docker 的机器**专门跑 OpenSandbox server 与其创建的沙箱容器，data-agent 应用通过 HTTP 调用它。

部署方式：**宿主机进程 + systemd**（server 不走容器；Docker 只作为沙箱 runtime）。

## 目录内容

| 文件 | 用途 |
|---|---|
| `config.toml` | server 配置模板（`[runtime]` / `[storage]` / `[docker]` / `[egress]` 等） |
| `opensandbox-server.service` | systemd unit 模板 |
| `.env.example` | 部署变量与 API Key 示例（占位，不含真实密钥） |

本目录不包含以下运行时组件，由 server 按配置在目标机器上拉起：

- `opensandbox/execd`、`opensandbox/egress`：server 创建沙箱时使用的 sidecar 镜像（版本见 `config.toml`）
- 业务沙箱镜像 `ubuntu-chatdata:22.04-amd64`：data-agent 侧 `OPENSANDBOX_IMAGE` 指定，需提前 `docker load` 或从镜像仓库拉取
- 共享存储：宿主机需把 data-agent 的 `CHAT_DATA_HOME` 以**相同绝对路径**挂载进来

## 前置条件

- Linux + Docker Engine 20.10+（server 进程需要访问 `/var/run/docker.sock`）
- Linux 内核支持 nftables（模板 `[egress] mode = "dns+nft"` 依赖它做 L3/L4 默认拒绝；不支持 gVisor，使用 runc 或 Kata）
- Python 3.10+
- 共享存储在沙箱机上挂载到与 data-agent 相同的绝对路径（例如 `/data/chat_data`），并确认 data-agent 命令进程的 uid/gid 对该目录有写权限
- 沙箱机内网 IP，data-agent 机器可访问：`8090`（控制面）与 `40000-60000`（沙箱数据面端口段）
- 镜像准备：
  ```bash
  docker pull opensandbox/execd:release-1.3.1
  docker pull opensandbox/egress:release-1.3.1
  docker load -i ubuntu-chatdata-22.04-amd64.tar   # 或从镜像仓库 pull
  ```

## 部署步骤

1. 安装 server（版本与 execd/egress 同为 `1.3.1`）：

   ```bash
   python3 -m venv /opt/opensandbox/venv
   /opt/opensandbox/venv/bin/pip install opensandbox-server==1.3.1
   ```

2. 准备配置与密钥：

   ```bash
   sudo mkdir -p /etc/opensandbox
   sudo cp config.toml /etc/opensandbox/config.toml
   sudo cp .env.example /etc/opensandbox/opensandbox-server.env
   sudo chmod 600 /etc/opensandbox/opensandbox-server.env
   ```

   - 修改 `/etc/opensandbox/config.toml`：`storage.allowed_host_paths` 改为共享存储挂载路径；`docker.host_ip` 与 `docker.publish_host` 改为沙箱机内网 IP
   - 在 `/etc/opensandbox/opensandbox-server.env` 写入 `OPENSANDBOX_SERVER_API_KEY=<明文 API Key>`

3. 启动 systemd 服务：

   ```bash
   sudo useradd --system --home-dir /var/lib/opensandbox --shell /usr/sbin/nologin opensandbox
   sudo usermod -aG docker opensandbox
   sudo cp opensandbox-server.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now opensandbox-server
   ```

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
OPENSANDBOX_API_KEY=<SM4 加密后的 API Key，明文与 OPENSANDBOX_SERVER_API_KEY 一致>
OPENSANDBOX_IMAGE=ubuntu-chatdata:22.04-amd64
```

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
- 单机为单点：systemd 已配 `Restart=always`；data-agent 侧对 OpenSandbox 不可达已有可读降级。高可用不是靠前置 nginx，需多宿主或用官方 Kubernetes 部署
- 改 `config.toml` 后执行 `sudo systemctl restart opensandbox-server`
