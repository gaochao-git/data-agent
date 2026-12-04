"""ChatData 启动装配对 Agent Port 的绑定测试。"""


def test_app_startup_binds_subagent_task_service_port():
    """子任务账本服务由 ChatData 启动入口显式绑定，不依赖实现模块 import 副作用。"""
    from apps.agent_app.contracts.subagent_task import get_subagent_task_service
    from apps.chat_data_app.bootstrap import initialize_chat_data_app
    from apps.chat_data_app.services.agent_run.subagent_task_service import subagent_task_service

    initialize_chat_data_app()
    assert get_subagent_task_service() is subagent_task_service
