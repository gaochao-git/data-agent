"""ChatData 启动装配对 Agent Port 的绑定测试。"""


def test_app_startup_binds_subagent_task_service_port():
    """子任务账本服务由 ChatData 启动入口显式绑定，不依赖实现模块 import 副作用。"""
    from apps.agent_app.agent_core.contracts.subagent_task import get_subagent_task_service
    from apps.agent_app.agent_service.run.subagent_task_service import subagent_task_service
    from bootstrap import initialize_chat_data_app

    initialize_chat_data_app()
    assert get_subagent_task_service() is subagent_task_service


def test_app_startup_binds_project_skill_name_catalog():
    """启动装配必须注册项目技能名目录，用户/插件侧才能做全局唯一校验。"""
    from apps.agent_app.agent_core.contracts.project_capability import project_skill_names
    from bootstrap import initialize_chat_data_app

    initialize_chat_data_app()
    assert "semantic-query" in project_skill_names()
