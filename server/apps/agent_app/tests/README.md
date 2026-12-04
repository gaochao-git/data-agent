# Agent App 测试

本目录只放归属于 `agent_app` 的测试：

- Agent 状态、上下文预算、中间件、工具和工作区
- Agent Run 通用协议
- MCP 客户端、插件 manifest、技能加载
- Agent 子包依赖与 ChatData 零依赖边界

涉及 ChatData DAO、数据库表、路由、业务适配器、插件安装、技能 CRUD、
模型注册表实现或完整业务装配的测试，继续放在
`apps/chat_data_app/tests`。

运行：

```bash
cd server
pytest apps/agent_app/tests -q
```
