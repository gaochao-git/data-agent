# Agent Workspace（会话工作区虚拟文件系统）

模型可见的会话级虚拟文件系统。核心原则：**模型永远只看到规范虚拟路径，真实存储按后端对接**。

## 规范路径（严进严出，唯一口径）

- 读写域：`/mnt/user-data/{workspace,outputs,memory}/...`；用户上传只读：`/mnt/user-data/uploads/...`
- 系统只读平级域：`/mnt/user-data/project/...`（当前项目映射）、`/mnt/user-data/tool-results/...`（工具外置结果）
- 技能只读：`/mnt/skills/<name>/...`
- 其它形式（裸别名 `/workspace/...`、相对形式 `workspace/...`、`./` 前缀）一律被
  `workspace_path_policy.WORKSPACE_PATH_POLICY.parse` 拒绝，错误消息携带规范形式要求，模型可自纠。
- 输出统一规范前缀：`to_visible_path`（runtime.py）产出 `/mnt/user-data/...`；提示词、工具
  docstring、错误消息、技能内容均以此口径教学。
- 权限分层：`uploads/`、`project/`、`tool-results/` 模型只读（`assert_writable` 强制），人侧不可改删/打包；
  `tool-results/` 由后端专用内部通道写入。发版迁移脚本负责把旧 `workspace/.system/` 一次性迁移至新平级根，运行时不回退读旧目录；
  旧路径字符串仅由 `WORKSPACE_PATH_POLICY.parse` 做纯映射归一化以兼容历史消息。
- 项目文件目录不复制正文：local 后端通过固定受控符号链接 `<user-data>/project` 直达源目录，sandbox 后端把项目源目录直接只读 bind mount 到
  `/mnt/user-data/project`（不挂宿主符号链接），模型统一通过 `/mnt/user-data/project/` 访问。一个会话只允许一个项目，
  项目改名后下次运行会重建固定映射链接，模型侧虚拟路径保持不变。
- 存储分层：项目文件由平台项目域维护，会话只保存受控只读映射；
  运行时技能快照落 `CHAT_DATA_HOME/threads/{user}/runtime/skills/`。

## 模块

| 文件 | 职责 |
|---|---|
| `workspace_path_policy.py` | 路径解析与权限策略（后端无关的单一权威，含 `USER_DATA_VIRTUAL_ROOT`） |
| `runtime.py` | 后端协议（`WorkspaceBackend` / `ExecutableWorkspaceBackend`）、`ConversationWorkspaceRuntime` 门面、`resolve_workspace_path`、`WorkspacePathMapping`（虚拟↔物理翻译）、`create_workspace_backend` 工厂 |
| `workspace_local_backend.py` | local 后端：路径校验后的宿主机文件系统实现；字节级写入与命令执行基线 |
| `workspace_sandbox_backend.py` | sandbox 后端：继承 `LocalWorkspaceBackend` 复用共享存储文件操作，只覆盖 `run_bash` 走一次性 OpenSandbox（`officecli_run` / `render_office_html` 沿用本地实现） |
| `workspace_sandbox_api.py` | OpenSandbox 一次性执行器：SDK 导入、ConnectionConfig、网络策略、Host Volume 组装、`ExecutionSandbox` 生命周期与 `truncate_output` |
| `workspace_change_tracking.py` | 可变区指纹采集与前后对比（命令间接写入归因），local / sandbox 共用 |
| `workspace_search.py` | rg 参数/命令构造与 JSON 输出解析 |
| `workspace_project_mount.py` | 项目只读映射的建立、解析与虚拟路径转换 |
| `officecli_adapter.py` | OfficeCLI 参数解析、路径值提取、argv 翻译 |
| `workspace_special_services.py` | 工具结果写入、产物加载、Office 预览三个 special service |
| `workspace_text_budget.py` | 分页读取的行字符预算 |
| `uploaded_file_parser.py` | 上传文件 → Markdown 解析（markitdown 主链路，`EmptyExtractionError` 表示提取为空） |
| `scanned_pdf.py` | 扫描版 PDF（无文本层）判定、页面渲染与视觉模型转写兜底；由 `file_parse` 在 PDF 空提取时调用 |
| `artifact_registry.py` | outputs 产物识别（chart/dashboard/skill/markdown） |

## 路径映射机制（local 后端）

- **文件工具**：结构化解析——`resolve_workspace_path` 剥规范前缀 → 校验（`..`/symlink/越界/可见根）
  → 拼物理路径；返回值用相对路径现拼规范形式，物理路径不进模型视野。
- **officecli_run 与 local 后端保留的 `run_bash` 基线实现**：`WorkspacePathMapping.translate`
  把虚拟路径翻成宿主物理路径（officecli 按 argv 逐项翻译，不经 shell），`mask` 把输出里的
  物理路径反向遮蔽。物理根含 `/mnt/user-data/` 会被构造期拒绝（防替换自引用膨胀）。
  `bash_run_in_sandbox` 在沙箱内直接使用规范虚拟路径，不再走本地文本翻译。
- `_ALIAS_RE` 裸别名翻译**仅存在于本地命令翻译通道**：是防宿主机同名目录被访问的纵深防御 +
  容错层，不是输入接口（结构化入口一律严格拒绝）。

## sandbox 后端（标准 OpenSandbox 用法，仅 `bash_run_in_sandbox` 进沙箱）

- **单一文件真源**：文件读写、列目录、搜索、产物加载全部复用 `LocalWorkspaceBackend`，直接操作
  应用侧共享存储 `CHAT_DATA_HOME`；沙箱不是工作区副本，不通过 Files API 上传/下载工作区，
  没有会话级沙箱缓存、续期或两端同步。
- **一次性执行器**：只有 `bash_run_in_sandbox` 每次调用创建一个沙箱，执行结束（成功或失败）立即
  `kill` + `close`；执行前后由 `workspace_change_tracking` 对比 `workspace/`、`outputs/`
  指纹产出 `changed_files`。
- **`officecli_run` 与 Office HTML 预览留在本地**：两者是固定二进制的结构化文件操作
  （`officecli` 以 argv 数组直执行、不经 shell）且调用频繁，每次创建/销毁沙箱收益低；
  继承 `LocalWorkspaceBackend` 的本地实现，由应用节点安装的 `officecli` 执行，结果 `backend`
  字段如实报告 `local`（沙箱镜像无需内置 `officecli`）。
- **Host Volume 挂载**（创建参数按序传入）：`user-data` 根（`/mnt/user-data`，ro，只作挂载点）、
  `workspace`/`outputs`/`memory`（rw，白名单）、`tool-results`（ro，直挂普通真目录 `<root>/tool-results`）、
  项目源目录（ro，直挂真实 `project.source_root` 到 `/mnt/user-data/project`，仅在已挂载时）、只读
  `uploads`、只读技能快照（`/mnt/skills`，仅在快照目录存在时）。所有只读根均为独立平级挂载，无嵌套顺序依赖；
  项目卷绝不挂宿主 `project` 符号链接路径，避免 Docker 把 symlink 解析成 `/Users/...` 宿主路径泄漏进容器。
  只挂当前会话目录，不挂父目录或 Docker socket；bash 不能修改 user-data 顶层的 `.memory.lock` 等内部文件。
- **同会话串行化**：sandbox 后端的文件/搜索/隐藏结果/Office 预览与 `bash_run_in_sandbox` 共用按
  `workspace_root` + event loop 的 operation lock；同轮并行 tool calls 的读改写和
  `changed_files` 指纹不再交错。local 后端的变更操作（写/改/删/移/复制/建目录/命令执行）也使用
  同一把锁，读操作不串行；写入走原子替换，读者不会看到半截文件。该锁仅进程内，跨 gunicorn
  worker 的同一工作区写入仍需外部互斥。
- **加密 uploads**：开启 `CHAT_DATA_UPLOAD_ENCRYPTION_KEY` 且存在密文上传时，本次沙箱使用
  临时只读明文视图挂到 `/mnt/user-data/uploads`，关闭沙箱后删除；未启用或全是旧明文时
  直接只读挂载原 uploads 目录。
- **部署前提**：OpenSandbox 宿主能按相同路径访问 `CHAT_DATA_HOME`，server 配置的
  `storage.allowed_host_paths` 放行该目录；命令进程 uid/gid 默认跟随应用进程
  （可用 `OPENSANDBOX_COMMAND_UID/GID` 覆盖），共享存储属主/组需允许写入。
  应用节点需安装 `officecli` 和 ripgrep（`file_grep` 复用本地实现，使用宿主 `rg`；
  缺失时返回明确的安装提示）。
- **控制面与数据面**：SDK 直连沙箱数据面，不启用已弃用的 server proxy 通道；网络默认
  `defaultAction=deny`，白名单为空时沙箱无外网（域名返回 `NXDOMAIN`、直连 IP 被丢弃）。
  这依赖 OpenSandbox server 的 `[docker] network_mode=bridge` 与 `[egress] mode=dns+nft`；
  仅 `mode=dns` 只能过滤域名，无法阻断直接按 IP 发起的连接。

## 安全边界定位（重要）

- **路径校验是护栏，不是安全墙**：它防模型无意越界、给直白注入制造审计记录，防不住脚本/
  编码/变量拼接的蓄意绕过。
- 真正的安全边界：sandbox 后端（容器隔离、只有 `bash_run_in_sandbox` 在一次性容器内执行）、env 白名单
  裁剪、文件 mode 只读区、网络白名单、全量事件审计。
- Host Volume 把共享存储直接挂进沙箱：文件工具与 `officecli_run` / Office 预览仍在宿主进程
  执行，只有 `bash_run_in_sandbox` 进入沙箱；写到 `workspace/`、`outputs/` 的变更对宿主立即可见。
- `local 后端 = 可信部署前提`；不可信流量必须使用 sandbox 后端，且应认识到 `officecli_run`
  无论后端都由宿主机执行，文档解析漏洞面在应用节点。即使开启 `CHAT_DATA_BASH_ENABLE`，
  `local` 后端的 Bash 调用仍会被硬拒绝（见上级 README）。

## 会话编排

会话文件列表/文本/原始字节读取、Office 预览、DAO 归属校验等会话级 API 位于
`apps/agent_app/agent_service/workspace/conversation_workspace.py`（本包 `runtime.py` 的符号在该模块 re-export 兼容）。
