import os
import sys
from unittest.mock import patch

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))

from apps.agent_app.agent_service.run.redis_event_bus import (
    RedisEventBus,
    RedisRunOwnerMismatchError,
    _is_stale_transport_error,
    _socket_keepalive_options,
)
from utils.crypto import encrypt_password


class _FakeRedis:
    async def xread(self, streams, count, block):
        assert streams == {"chatdata:run:run-1:events": "0-0"}
        assert count == 100
        assert block == 6000
        return [
            (
                "chatdata:run:run-1:events",
                [
                    (
                        "1740000000000-0",
                        {
                            "run_id": "run-1",
                            "conversation_id": "conv-1",
                            "user_id": "user-1",
                            "event_id": "event-1",
                            "event_type": "message",
                            "sequence_no": "1",
                            "payload": "event: message\\ndata: {}\\n\\n",
                        },
                    ),
                ],
            ),
        ]


def test_stale_transport_classification_only_matches_closed_transport():
    assert _is_stale_transport_error(RuntimeError("unable to perform operation on <TCPTransport closed=True>")) is True
    assert _is_stale_transport_error(RuntimeError("handler is closed")) is True
    assert _is_stale_transport_error(RuntimeError("real logic error")) is False


def test_stale_transport_classification_accepts_closed_asyncio_writer():
    assert _is_stale_transport_error(TypeError("'NoneType' object is not callable")) is True
    assert _is_stale_transport_error(TypeError("other type error")) is False


@pytest.mark.asyncio
async def test_claim_owner_rebuilds_closed_transport_and_retries(monkeypatch):
    class StaleRedis:
        def __init__(self):
            self.closed = False
            self.calls = 0

        async def eval(self, *_args, **_kwargs):
            self.calls += 1
            raise RuntimeError("unable to perform operation on <TCPTransport closed=True>")

        async def aclose(self):
            self.closed = True
            current["client"] = GoodRedis()

    class GoodRedis:
        async def eval(self, *_args, **_kwargs):
            return 1

    current = {"client": StaleRedis()}
    bus = RedisEventBus()
    bus._redis = current["client"]
    monkeypatch.setattr(
        "apps.agent_app.agent_service.run.redis_event_bus.RedisEventBus.redis",
        property(lambda _self: current["client"]),
    )

    await bus.claim_run_owner("run-1", "1:token")

    assert current["client"].__class__ is GoodRedis
    assert bus._redis is None


@pytest.mark.asyncio
async def test_claim_owner_rebuilds_closed_asyncio_writer_and_retries(monkeypatch):
    class StaleRedis:
        def __init__(self):
            self.closed = False

        async def eval(self, *_args, **_kwargs):
            raise TypeError("'NoneType' object is not callable")

        async def aclose(self):
            self.closed = True
            current["client"] = GoodRedis()

    class GoodRedis:
        async def eval(self, *_args, **_kwargs):
            return 1

    current = {"client": StaleRedis()}
    bus = RedisEventBus()
    bus._redis = current["client"]
    monkeypatch.setattr(
        "apps.agent_app.agent_service.run.redis_event_bus.RedisEventBus.redis",
        property(lambda _self: current["client"]),
    )

    await bus.claim_run_owner("run-1", "1:token")

    assert current["client"].__class__ is GoodRedis
    assert bus._redis is None


@pytest.mark.asyncio
async def test_operation_runtime_error_is_not_retried(monkeypatch):
    class BrokenRedis:
        async def eval(self, *_args, **_kwargs):
            raise RuntimeError("real logic error")

    bus = RedisEventBus()
    bus._redis = BrokenRedis()
    monkeypatch.setattr(
        "apps.agent_app.agent_service.run.redis_event_bus.RedisEventBus.redis",
        property(lambda _self: _self._redis),
    )
    with pytest.raises(RuntimeError, match="real logic error"):
        await bus.claim_run_owner("run-1", "1:token")


def test_stale_transport_classification_accepts_redis_connection_error():
    assert _is_stale_transport_error(RedisConnectionError("connection reset")) is True
    assert _is_stale_transport_error(ValueError("other")) is False


@pytest.mark.asyncio
async def test_reset_ops_client_ignores_other_and_survives_close_error(monkeypatch):
    class CloseErrorRedis:
        async def aclose(self):
            raise RuntimeError("close failed")

    bus = RedisEventBus()
    bus._redis = CloseErrorRedis()
    other = object()
    await bus._reset_ops_client(other)  # 不是当前客户端：直接返回
    assert bus._redis is not None

    await bus._reset_ops_client(bus._redis)  # 关闭异常只记录，仍置空
    assert bus._redis is None


@pytest.mark.asyncio
async def test_read_run_rebuilds_closed_transport_and_retries(monkeypatch):
    class StaleReadRedis:
        def __init__(self):
            self.closed = False

        async def xread(self, *_args, **_kwargs):
            raise RuntimeError("unable to perform operation on <TCPTransport closed=True>")

        async def aclose(self):
            self.closed = True
            current["client"] = GoodReadRedis()

    class GoodReadRedis:
        async def xread(self, *_args, **_kwargs):
            return []

    current = {"client": StaleReadRedis()}
    bus = RedisEventBus()
    bus._read_redis = current["client"]
    monkeypatch.setattr(
        "apps.agent_app.agent_service.run.redis_event_bus.RedisEventBus.read_redis",
        property(lambda _self: current["client"]),
    )

    assert await bus.read_run("run-1", "0-0") == []
    assert current["client"].__class__ is GoodReadRedis
    assert bus._read_redis is None


@pytest.mark.asyncio
async def test_read_run_does_not_retry_non_transport_error(monkeypatch):
    class BrokenReadRedis:
        async def xread(self, *_args, **_kwargs):
            raise ValueError("bad read")

    bus = RedisEventBus()
    bus._read_redis = BrokenReadRedis()
    monkeypatch.setattr(
        "apps.agent_app.agent_service.run.redis_event_bus.RedisEventBus.read_redis",
        property(lambda _self: _self._read_redis),
    )
    with pytest.raises(ValueError, match="bad read"):
        await bus.read_run("run-1", "0-0")


@pytest.mark.asyncio
async def test_ops_cover_release_exists_and_latest_id():
    class OpsRedis:
        async def eval(self, *_args, **_kwargs):
            return 1

        async def exists(self, *_args, **_kwargs):
            return True

        async def xrevrange(self, *_args, **_kwargs):
            return [("1740000000000-0", {"event_type": "done", "sequence_no": "9"})]

    bus = RedisEventBus()
    bus._redis = OpsRedis()
    await bus.release_run_owner("run-1", "1:token")
    assert await bus.run_stream_exists("run-1") is True
    assert await bus.latest_run_event_id("run-1") == "1740000000000-0"


def test_lazy_client_lock_for_new_instances():
    bus = RedisEventBus.__new__(RedisEventBus)
    assert bus._lock() is bus._lock()


@pytest.mark.asyncio
async def test_read_run_preserves_redis_stream_id():
    bus = RedisEventBus()
    bus._read_redis = _FakeRedis()

    events = await bus.read_run("run-1", "0-0")

    assert events[0]["stream_id"] == "1740000000000-0"
    assert events[0]["sequence_no"] == "1"
    assert events[0]["payload"].startswith("event: message")


@pytest.mark.asyncio
async def test_publish_sets_stream_ttl_in_same_redis_script():
    class PublishRedis:
        def __init__(self):
            self.eval_calls = []

        async def eval(self, script, numkeys, *args):
            self.eval_calls.append((script, numkeys, args))
            return ["1740000000000-0", "1"]

    redis = PublishRedis()
    bus = RedisEventBus()
    bus._redis = redis

    stream_id = await bus.publish(
        run_id="run-1",
        conversation_id="conv-1",
        user_id="user-1",
        event_id="event-1",
        event_type="message",
        payload="event: message\ndata: {}\n\n",
        owner_token="1:owner-1",
    )

    assert stream_id == "1740000000000-0"
    assert len(redis.eval_calls) == 1
    script, numkeys, args = redis.eval_calls[0]
    assert numkeys == 4
    assert "XADD" in script
    assert script.count("XADD") == 1  # 只写实时 Stream，无持久化副本
    assert "redis.call('EXPIRE', KEYS[1], ARGV[7])" in script
    assert "redis.call('EXPIRE', KEYS[4], ARGV[7])" in script
    assert "redis.call('GET', KEYS[3])" in script
    assert "redis.call('SET', KEYS[3], stream_id, 'EX', ARGV[7])" in script
    assert args[2] == "chatdata:run:run-1:event:event-1"
    assert args[3] == "chatdata:run:run-1:owner"
    assert args[-2].isdigit()
    assert args[-1] == "1:owner-1"


@pytest.mark.asyncio
async def test_newer_owner_generation_fences_old_publisher():
    class OwnerRedis:
        def __init__(self):
            self.owner = None

        async def eval(self, script, _numkeys, *_args):
            if "incoming_generation" in script:
                incoming = _args[1]
                incoming_generation = int(incoming.split(":", 1)[0])
                current_generation = int(self.owner.split(":", 1)[0]) if self.owner else 0
                if self.owner and current_generation >= incoming_generation and self.owner != incoming:
                    return 0
                self.owner = incoming
                return 1
            if "RUN_OWNER_MISMATCH" in script:
                owner_token = _args[-1]
                if owner_token != self.owner:
                    raise ResponseError("RUN_OWNER_MISMATCH")
                return ["1740000000000-0", "1"]
            return 0

    redis = OwnerRedis()
    bus = RedisEventBus()
    bus._redis = redis

    await bus.claim_run_owner("run-1", "1:old")
    await bus.claim_run_owner("run-1", "2:new")

    with pytest.raises(RedisRunOwnerMismatchError):
        await bus.publish(
            run_id="run-1",
            conversation_id="conv-1",
            user_id="user-1",
            event_id="event-1",
            event_type="message",
            payload="event: message\ndata: {}\n\n",
            owner_token="1:old",
        )

    assert (
        await bus.publish(
            run_id="run-1",
            conversation_id="conv-1",
            user_id="user-1",
            event_id="event-2",
            event_type="message",
            payload="event: message\ndata: {}\n\n",
            owner_token="2:new",
        )
        == "1740000000000-0"
    )


@pytest.mark.asyncio
async def test_renew_run_owner_requires_exact_owner_token():
    class OwnerRedis:
        owner = "2:current"

        async def eval(self, script, _numkeys, *_args):
            assert "EXPIRE" in script
            return 1 if _args[1] == self.owner else 0

    bus = RedisEventBus()
    bus._redis = OwnerRedis()

    await bus.renew_run_owner("run-1", "2:current")
    with pytest.raises(RedisRunOwnerMismatchError):
        await bus.renew_run_owner("run-1", "1:stale")


# ---------------------------------------------------------------------------
# 哨兵模式连接
# ---------------------------------------------------------------------------


def test_sentinel_mode_resolves_master_via_sentinel(monkeypatch):
    monkeypatch.setenv("ENCRYPT_KEY", "00" * 16)
    monkeypatch.setenv("CHAT_DATA_REDIS_SENTINELS", "10.0.0.1:26379, 10.0.0.2:26379")
    monkeypatch.setenv("CHAT_DATA_REDIS_MASTER_NAME", "chatdata-master")
    monkeypatch.setenv("CHAT_DATA_REDIS_PASSWORD", encrypt_password("secret"))

    bus = RedisEventBus()
    with patch("apps.agent_app.agent_service.run.redis_event_bus.Sentinel") as sentinel_cls:
        sentinel_cls.return_value.master_for.return_value = object()
        assert bus.redis is not None

    addrs, kwargs = sentinel_cls.call_args.args[0], sentinel_cls.call_args.kwargs
    assert addrs == [("10.0.0.1", 26379), ("10.0.0.2", 26379)]
    assert kwargs["password"] == "secret"
    # sentinel 密码未单独配置时不下发 password 键（不继承 master 密码）
    assert "password" not in kwargs["sentinel_kwargs"]
    assert kwargs["socket_connect_timeout"] == 5.0

    master_kwargs = sentinel_cls.return_value.master_for.call_args.kwargs
    assert sentinel_cls.return_value.master_for.call_args.args == ("chatdata-master",)
    assert master_kwargs["decode_responses"] is True
    assert master_kwargs["db"] == 0  # 缺省逻辑库 0，等价于旧 URL 无 /N 后缀
    assert master_kwargs["health_check_interval"] == 30
    assert master_kwargs["socket_keepalive"] is True
    # 操作档：非阻塞命令短超时 + 单次重试，claim/publish 故障时秒级失败
    assert master_kwargs["socket_timeout"] == 4.0
    assert master_kwargs["retry"]._retries == 1
    # failover 窗口旧连接收到 READONLY 错误必须可重试自愈
    from redis.exceptions import ReadOnlyError

    assert ReadOnlyError in master_kwargs["retry"]._supported_errors


def test_sentinel_mode_read_client_uses_relaxed_blocking_profile(monkeypatch):
    """读档客户端（仅 XREAD）：socket 超时受 block 约束而非 20s 旧档，不重试。"""
    monkeypatch.setenv("ENCRYPT_KEY", "00" * 16)
    monkeypatch.setenv("CHAT_DATA_REDIS_SENTINELS", "10.0.0.1:26379")
    monkeypatch.setenv("CHAT_DATA_REDIS_MASTER_NAME", "chatdata-master")

    bus = RedisEventBus()
    with patch("apps.agent_app.agent_service.run.redis_event_bus.Sentinel") as sentinel_cls:
        sentinel_cls.return_value.master_for.return_value = object()
        _ = bus.redis
        _ = bus.read_redis

    assert sentinel_cls.return_value.master_for.call_count == 2
    read_kwargs = sentinel_cls.return_value.master_for.call_args_list[1].kwargs
    assert read_kwargs["db"] == 0
    assert read_kwargs["socket_timeout"] == 10.0
    assert read_kwargs["retry"]._retries == 0


def test_read_socket_timeout_always_exceeds_block_invariant():
    """读档 socket 超时下限恒大于 block，正常阻塞等待不会被误判超时。"""
    from apps.agent_app.agent_service.run.redis_event_bus import (
        REDIS_READ_BLOCK_SECONDS,
        REDIS_READ_SOCKET_TIMEOUT_SECONDS,
    )

    assert REDIS_READ_SOCKET_TIMEOUT_SECONDS >= REDIS_READ_BLOCK_SECONDS + 2.0


def test_sentinel_mode_supports_distinct_encrypted_sentinel_password(monkeypatch):
    monkeypatch.setenv("ENCRYPT_KEY", "00" * 16)
    monkeypatch.setenv("CHAT_DATA_REDIS_SENTINELS", "10.0.0.1:26379")
    monkeypatch.setenv("CHAT_DATA_REDIS_MASTER_NAME", "chatdata-master")
    monkeypatch.setenv("CHAT_DATA_REDIS_PASSWORD", encrypt_password("master-pwd"))
    monkeypatch.setenv("CHAT_DATA_REDIS_SENTINEL_PASSWORD", encrypt_password("sentinel-pwd"))

    bus = RedisEventBus()
    with patch("apps.agent_app.agent_service.run.redis_event_bus.Sentinel") as sentinel_cls:
        sentinel_cls.return_value.master_for.return_value = object()
        assert bus.redis is not None

    kwargs = sentinel_cls.call_args.kwargs
    assert kwargs["password"] == "master-pwd"
    assert kwargs["sentinel_kwargs"]["password"] == "sentinel-pwd"


def test_sentinel_mode_without_sentinel_password_skips_sentinel_auth(monkeypatch):
    """master 有密码而 sentinel 未单独配置：sentinel 连接不发送 AUTH，不继承 master 密码。"""
    monkeypatch.setenv("ENCRYPT_KEY", "00" * 16)
    monkeypatch.setenv("CHAT_DATA_REDIS_SENTINELS", "10.0.0.1:26379")
    monkeypatch.setenv("CHAT_DATA_REDIS_MASTER_NAME", "chatdata-master")
    monkeypatch.setenv("CHAT_DATA_REDIS_PASSWORD", encrypt_password("master-pwd"))
    monkeypatch.delenv("CHAT_DATA_REDIS_SENTINEL_PASSWORD", raising=False)

    bus = RedisEventBus()
    with patch("apps.agent_app.agent_service.run.redis_event_bus.Sentinel") as sentinel_cls:
        sentinel_cls.return_value.master_for.return_value = object()
        assert bus.redis is not None

    kwargs = sentinel_cls.call_args.kwargs
    assert kwargs["password"] == "master-pwd"
    assert "password" not in kwargs["sentinel_kwargs"]


def test_sentinel_mode_supports_no_password(monkeypatch):
    """哨兵未开认证：两个密码变量都不配置即可，password 传 None。"""
    monkeypatch.setenv("CHAT_DATA_REDIS_SENTINELS", "10.0.0.1:26379")
    monkeypatch.setenv("CHAT_DATA_REDIS_MASTER_NAME", "chatdata-master")
    monkeypatch.delenv("CHAT_DATA_REDIS_PASSWORD", raising=False)
    monkeypatch.delenv("CHAT_DATA_REDIS_SENTINEL_PASSWORD", raising=False)

    bus = RedisEventBus()
    with patch("apps.agent_app.agent_service.run.redis_event_bus.Sentinel") as sentinel_cls:
        sentinel_cls.return_value.master_for.return_value = object()
        assert bus.redis is not None

    kwargs = sentinel_cls.call_args.kwargs
    assert kwargs["password"] is None
    assert "password" not in kwargs["sentinel_kwargs"]


def test_sentinel_mode_selects_db(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_REDIS_SENTINELS", "10.0.0.1:26379")
    monkeypatch.setenv("CHAT_DATA_REDIS_MASTER_NAME", "chatdata-master")
    monkeypatch.setenv("CHAT_DATA_REDIS_DB", "3")

    bus = RedisEventBus()
    with patch("apps.agent_app.agent_service.run.redis_event_bus.Sentinel") as sentinel_cls:
        sentinel_cls.return_value.master_for.return_value = object()
        assert bus.redis is not None

    assert sentinel_cls.return_value.master_for.call_args.kwargs["db"] == 3


def test_sentinel_mode_requires_master_name(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_REDIS_SENTINELS", "10.0.0.1:26379")
    monkeypatch.delenv("CHAT_DATA_REDIS_MASTER_NAME", raising=False)
    bus = RedisEventBus()
    with pytest.raises(ValueError, match="CHAT_DATA_REDIS_MASTER_NAME"):
        _ = bus.redis


def test_missing_sentinels_raises(monkeypatch):
    monkeypatch.delenv("CHAT_DATA_REDIS_SENTINELS", raising=False)
    bus = RedisEventBus()
    with pytest.raises(ValueError, match="CHAT_DATA_REDIS_SENTINELS"):
        _ = bus.redis


def test_invalid_sentinel_addr_raises(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_REDIS_SENTINELS", "no-port-here")
    with pytest.raises(ValueError, match="host:port"):
        RedisEventBus()


def test_socket_keepalive_options_linux_keys(monkeypatch):
    from apps.agent_app.agent_service.run import redis_event_bus

    monkeypatch.setattr(redis_event_bus.socket, "TCP_KEEPIDLE", 4, raising=False)
    monkeypatch.setattr(redis_event_bus.socket, "TCP_KEEPINTVL", 5, raising=False)
    monkeypatch.setattr(redis_event_bus.socket, "TCP_KEEPCNT", 6, raising=False)
    assert redis_event_bus._socket_keepalive_options() == {4: 30, 5: 10, 6: 3}


def test_socket_keepalive_options_macos_fallback(monkeypatch):
    from apps.agent_app.agent_service.run import redis_event_bus

    monkeypatch.delattr(redis_event_bus.socket, "TCP_KEEPIDLE", raising=False)
    monkeypatch.setattr(redis_event_bus.socket, "TCP_KEEPALIVE", 16, raising=False)
    monkeypatch.setattr(redis_event_bus.socket, "TCP_KEEPINTVL", 5, raising=False)
    monkeypatch.setattr(redis_event_bus.socket, "TCP_KEEPCNT", 6, raising=False)
    options = redis_event_bus._socket_keepalive_options()
    assert options[16] == 30
    assert options[5] == 10
    assert options[6] == 3
    assert 4 not in options


def test_socket_keepalive_options_current_platform():
    options = _socket_keepalive_options()
    assert options
    assert all(value in (30, 10, 3) for value in options.values())
