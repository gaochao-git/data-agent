# Scripts

在 `server/` 目录执行配置加解密：

```bash
# 生成 16 字节 SM4 密钥，将输出填入对应 conf/.env-{env} 的 ENCRYPT_KEY
python scripts/crypto.py key

# 自动按本机 IP 匹配环境并加载对应 ENCRYPT_KEY 后加密
python scripts/crypto.py encrypt '数据库密码'

# 解密密文
python scripts/crypto.py decrypt 'base64(iv):base64(ciphertext)'

# 解密当前环境文件中的指定配置
python scripts/crypto.py decrypt-env OPENSANDBOX_API_KEY
```

通过 `CHAT_DATA_ENV` 显式指定环境，例如：

```bash
CHAT_DATA_ENV=uat python scripts/crypto.py encrypt '数据库密码'
```

也可使用根目录快捷入口：

```bash
python crypto.py encrypt '数据库密码'
```

## 共享 runtime 清理

```bash
# 默认清理 7 天前过期的 skills.building-* / skills.old-* 临时目录
python scripts/cleanup_shared_runtime.py

# 只查看，不删除
python scripts/cleanup_shared_runtime.py --dry-run

# 自定义保留天数
python scripts/cleanup_shared_runtime.py --max-age-days 14
```

清理只针对 `CHAT_DATA_HOME/threads/{user_id}/runtime/`，不会删除会话 `user-data/`、技能管理源或插件。
建议在低峰期由单个维护任务执行，不要每个应用节点同时跑：

```cron
0 4 * * * cd /path/to/data-agent/server && python scripts/cleanup_shared_runtime.py --max-age-days 7
```

脚本只删除技能快照构建临时目录，不删除已就绪的 `runtime/skills` 快照。

## 旧会话目录迁移到 workspace/.system

新版本把系统数据统一放到会话的 `workspace/.system/`。旧开发数据可按下面步骤迁移：

```bash
cd server

# 1. 先 dry-run，查看将移动多少文件
CHAT_DATA_HOME=/path/to/chat_data python scripts/migrate_workspace_system_layout.py

# 2. 确认后执行
CHAT_DATA_HOME=/path/to/chat_data python scripts/migrate_workspace_system_layout.py --apply
```

迁移映射：

```text
outputs/query_result/   -> workspace/.system/tool-result/
outputs/.tool-offload/  -> workspace/.system/tool-result/
workspace/.system/query_result/  -> workspace/.system/tool-result/
workspace/.system/tool-offload/  -> workspace/.system/tool-result/
```

旧 `workspace/semantic/` 不参与工作区读取、占用统计或沙箱同步。

脚本幂等，目标已存在时不覆盖；只处理会话 `user-data`，不碰用户技能、插件和运行缓存。

注意：历史消息里的旧 `result_path` 不会在数据库里自动改写，旧结果卡片可能需要重新查询或由前端按 `result_id` 重新定位。

## MCP JWT 密钥

每个部署环境只生成一套 RSA 密钥对，不能在每台 ChatData 副本或每个 MCP Server
上分别生成。ChatData 读取私钥签发 JWT，所有 MCP Server 读取同一公钥目录验签。
私钥不得提交到 Git；公钥不是秘密，可以进入模板或部署配置。

公钥目录固定：

```text
server/conf/mcp-jwt-keys/<kid>.pem
```

`kid` 默认取生成当天日期，格式 `public_YYYYMMDD`，例如 `public_20261210.pem`；轮换时投放新的
`<kid>.pem`，并在签发端必须设置 `MCP_IDENTITY_KEY_ID=<kid>`。

私钥默认写到 `server/conf/private.pem`。生产环境应把私钥放到仓库外的受控目录，
并通过 `MCP_IDENTITY_PRIVATE_KEY_FILE` 指定完整文件路径。

从仓库根目录执行：

```bash
umask 077
server/scripts/mcp_jwt_key.sh generate
server/scripts/mcp_jwt_key.sh verify
```

生产环境指定私钥目录：

```bash
umask 077
server/scripts/mcp_jwt_key.sh generate /etc/data-agent/mcp-jwt
server/scripts/mcp_jwt_key.sh verify /etc/data-agent/mcp-jwt
```

然后分别配置：

- 开发 ChatData：`MCP_IDENTITY_PRIVATE_KEY_FILE=<repo>/server/conf/private.pem`
- 生产 ChatData：`MCP_IDENTITY_PRIVATE_KEY_FILE=/etc/data-agent/mcp-jwt/private.pem`
- 每个 MCP Server：`MCP_IDENTITY_PUBLIC_KEY_DIR=<repo>/server/conf/mcp-jwt-keys`

公钥目录支持多把公钥：签发端用 `MCP_IDENTITY_KEY_ID` 把密钥标识写入 JWT header 的
`kid`，各 MCP Server 按 `kid` 选公钥并按 `MCP_IDENTITY_PUBLIC_KEY_REFRESH_SECONDS`
（默认 60s）热加载，可不停机轮换。
