"""本地 Deep Agent 图验证；模型和沙箱使用替身，Nacos 配置使用 Mock。"""

import asyncio
import importlib
import json
import shutil
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import deepagents
import pytest
from deepagents.backends import FilesystemBackend
from langchain.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.utils.function_calling import convert_to_openai_tool

from agent_project.infra.nacos.nacos_schemas import AgentSpec
from agent_project.domains.memory.store import RawMessage
from agent_project.domains.memory import tools

agent_module = importlib.import_module("agent_project.agents.memory_agent")
factories = importlib.import_module("agent_project.agents.base.agent_factory")
ROOT = Path(__file__).resolve().parents[2]
CONFIG = {"configurable": {"langgraph_auth_user_id": "alice"}, "recursion_limit": 60}


def call(name, args, id):
    return AIMessage(content="", tool_calls=[{"id": id, "name": name, "args": args}])


class ToolModel(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


@pytest.fixture
def setup_agent(monkeypatch, tmp_path):
    memory = tmp_path / "root/memory"
    shutil.copytree(ROOT / "deploy/sandbox/memory", memory)
    (memory / "scenarios").mkdir()
    monkeypatch.setattr(
        agent_module.memory_agent_factory, "get_backend",
        lambda: FilesystemBackend(root_dir=tmp_path, virtual_mode=True),
    )
    resource = ROOT / "assets/nacos/memory_agent"
    config = json.loads((resource / "config.json").read_text())
    config["mcps"] = {}
    config["system_prompt"] = (resource / "AGENTS.md").read_text()
    remote_spec = AsyncMock(return_value=AgentSpec.model_validate(config))
    monkeypatch.setattr(factories, "get_agent_spec", remote_spec)
    monkeypatch.setattr(agent_module.memory_agent_factory, "agent_config", None)
    constructor = Mock(wraps=deepagents.create_deep_agent)
    monkeypatch.setattr(factories, "create_deep_agent", constructor)

    def load(model):
        monkeypatch.setattr(agent_module.memory_agent_factory, "_get_model", lambda: model)
        return asyncio.run(agent_module.factory())

    yield memory, load, constructor
    assert remote_spec.await_count >= 1
    assert all(call.args == ("memory_agent",) for call in remote_spec.await_args_list)


def test_supplied_material_drives_wiki_update(monkeypatch, setup_agent):
    memory, load, constructor = setup_agent
    original = (memory / "INDEX.md").read_text()
    updated = "# 记忆范围\n\n- [A客户采购报价](scenarios/A客户采购报价/INDEX.md)：预算与部署待确认项。\n"
    scene = "# A客户采购报价\n\n预算30万元已确认，部署条件待补充。依据：message-1。\n"
    calls, bound = [], set()

    class RecordingModel(ToolModel):
        def bind_tools(self, tools, **kwargs):
            bound.update(convert_to_openai_tool(t)["function"]["name"] for t in tools)
            return self

        def _generate(self, messages, *args, **kwargs):
            calls.append(messages.copy())
            return super()._generate(messages, *args, **kwargs)

    model = RecordingModel(responses=[
        call("read_file", {"file_path": "/root/memory/INDEX.md"}, "read-index"),
        call("get_raw_message", {"message_id": "message-1"}, "get-source"),
        call("write_file", {
            "file_path": "/root/memory/scenarios/A客户采购报价/INDEX.md", "content": scene,
        }, "write-scene"),
        call("edit_file", {
            "file_path": "/root/memory/INDEX.md", "old_string": original, "new_string": updated,
        }, "edit-index"),
        call("read_file", {"file_path": "/root/memory/INDEX.md"}, "verify-index"),
        AIMessage(content="已更新场景入口和总索引；部署条件仍待确认。"),
    ])
    source = HumanMessage(id="message-1", content="A客户预算已确认30万元，部署条件待补充。")
    stored = RawMessage(
        id="message-1", user_id="alice", thread_id="thread-1", agent_name="main_agent",
        sequence=1, role="user", message_type="user", created_at=1000,
        message=source.model_dump(mode="json"), text=source.text,
    )
    get_message = AsyncMock(return_value=stored)
    monkeypatch.setattr(tools.raw_message, "get_message", get_message)
    inputs = [
        SystemMessage(id="old-system", content="历史系统说明，不是维护指令"),
        source,
        AIMessage(id="message-2", content="", tool_calls=[{
            "id": "old-call", "name": "must_not_execute", "args": {},
        }]),
        ToolMessage(id="message-3", content="历史工具结果", tool_call_id="old-call"),
    ]
    before = [m.model_dump(mode="json") for m in inputs]
    agent = load(model)
    material = HumanMessage(name="memory_update", content=json.dumps(before, ensure_ascii=False),
                            additional_kwargs={"type": "event"})
    result = asyncio.run(agent.ainvoke({"input_messages": [material]}, config=CONFIG))
    assert (memory / "INDEX.md").read_text() == updated
    assert (memory / "scenarios/A客户采购报价/INDEX.md").read_text() == scene
    assert "部署条件仍待确认" in result["messages"][-1].text
    assert {"read_file", "write_file", "edit_file", "get_raw_message", "list_raw_messages", "search_raw_messages"} <= bound
    constructor.assert_called_once()
    assert isinstance(constructor.call_args.kwargs["backend"], FilesystemBackend)
    assert "add_messages" not in bound
    first = next(m for m in calls[0] if m.name == "memory_update")
    assert first.additional_kwargs["type"] == "event"
    assert json.loads(json.loads(first.text)["content"]) == before
    assert [m.model_dump(mode="json") for m in inputs] == before
    assert not any(isinstance(m, ToolMessage) and m.tool_call_id == "old-call" for m in result["messages"])
    assert len([m for m in calls[0] if isinstance(m, SystemMessage)]) == 1
    get_message.assert_awaited_once_with("message-1", user_id="alice")


def test_no_update_can_finish_without_database_queries(monkeypatch, setup_agent):
    memory, load, _ = setup_agent
    original = {p.relative_to(memory): p.read_bytes() for p in memory.rglob("*") if p.is_file()}
    queries = []
    for name in ("get_message", "list_messages", "search_messages"):
        query = AsyncMock(side_effect=AssertionError("不应自动查库"))
        monkeypatch.setattr(tools.raw_message, name, query)
        queries.append(query)
    agent = load(ToolModel(responses=[AIMessage(content="本轮只有问候，没有需要更新的记忆。")]))
    result = asyncio.run(agent.ainvoke({"input_messages": [HumanMessage(content="你好")]}, config=CONFIG))
    assert "没有需要更新" in result["messages"][-1].text
    assert {p.relative_to(memory): p.read_bytes() for p in memory.rglob("*") if p.is_file()} == original
    for query in queries:
        query.assert_not_awaited()


def test_incremental_messages_update_existing_wiki(monkeypatch, setup_agent):
    memory, load, _ = setup_agent
    scene_path = "/root/memory/scenarios/星河科技采购/INDEX.md"
    scene_file = memory / "scenarios/星河科技采购/INDEX.md"
    initial_scene = "预算36万元，交付日期待确认。"
    updated_scene = "预算42万元，交付日期为12月20日。"
    user_text = "汇报先写结论，再列待确认事项。"
    experience_text = "离线部署前核对镜像与依赖清单；本次补齐后复测通过。"
    initial_index = (memory / "INDEX.md").read_text()
    index = "[星河科技采购](scenarios/星河科技采购/INDEX.md)；用户偏好与离线部署经验。"
    first = load(ToolModel(responses=[
        call("write_file", {"file_path": scene_path, "content": initial_scene}, "scene"),
        call("edit_file", {"file_path": "/root/memory/user/INDEX.md",
                           "old_string": (memory / "user/INDEX.md").read_text(),
                           "new_string": user_text}, "user"),
        call("edit_file", {"file_path": "/root/memory/experience/INDEX.md",
                           "old_string": (memory / "experience/INDEX.md").read_text(),
                           "new_string": experience_text}, "experience"),
        call("edit_file", {"file_path": "/root/memory/INDEX.md",
                           "old_string": initial_index, "new_string": index}, "index"),
        AIMessage(content="已维护三层记忆。"),
    ]))
    initial_messages = [HumanMessage(content=f"星河科技预算36万元，交付日期待确认。{user_text}{experience_text}")]
    asyncio.run(first.ainvoke({"input_messages": initial_messages}, config=CONFIG))
    assert scene_file.read_text() == initial_scene

    requests = []

    class RecordingModel(ToolModel):
        def _generate(self, messages, *args, **kwargs):
            requests.append(messages.copy())
            return super()._generate(messages, *args, **kwargs)

    second = load(RecordingModel(responses=[
        call("read_file", {"file_path": "/root/memory/INDEX.md"}, "read-index"),
        call("read_file", {"file_path": scene_path}, "read-scene"),
        call("edit_file", {"file_path": scene_path, "old_string": initial_scene,
                           "new_string": updated_scene}, "update-scene"),
        AIMessage(content="已更新原采购事项。"),
    ]))
    delta = HumanMessage(content="星河科技预算改为42万元，交付日期确定为12月20日。")
    result = asyncio.run(second.ainvoke({"input_messages": [delta]}, config=CONFIG))

    assert [json.loads(message.text)["content"] for message in requests[0] if isinstance(message, HumanMessage)] == [delta.text]
    assert any(isinstance(message, ToolMessage) and initial_scene in message.text
               for message in result["messages"])
    assert scene_file.read_text() == updated_scene
    assert len(list((memory / "scenarios").iterdir())) == 1
    assert (memory / "user/INDEX.md").read_text() == user_text
    assert (memory / "experience/INDEX.md").read_text() == experience_text


def test_same_thread_replaces_old_messages_and_summary(monkeypatch, setup_agent):
    from langgraph.checkpoint.memory import InMemorySaver

    _, load, _ = setup_agent
    requests = []

    class RecordingModel(ToolModel):
        def _generate(self, messages, *args, **kwargs):
            contents = [json.loads(message.text)["content"]
                        for message in messages if isinstance(message, HumanMessage)]
            requests.append(contents)
            if contents == ["提取失败"]:
                raise ValueError("提取失败")
            return super()._generate(messages, *args, **kwargs)

    agent = load(RecordingModel(responses=[AIMessage(content="已提取")]))
    # Server 为独立入口注入检查点；同一 Agent、同一线程连续运行。
    agent = agent.copy(update={"checkpointer": InMemorySaver()})
    config = {**CONFIG, "configurable": {**CONFIG["configurable"], "thread_id": "memory-thread"}}

    async def run():
        await agent.ainvoke({"input_messages": [HumanMessage(content="旧预算30万元")]}, config)
        await agent.aupdate_state(config, {"_summarization_event": {
            "cutoff_index": 1,
            "summary_message": HumanMessage(content="旧摘要，不能进入下一轮"),
        }})
        # SDK 发送 JSON 字典；一批可包含多条消息，必须全部保留。
        result = await agent.ainvoke({"input_messages": [
            HumanMessage(content="预算更新为42万元").model_dump(mode="json"),
            HumanMessage(content="交付日期12月20日").model_dump(mode="json"),
        ]}, config)
        assert [m.content for m in result["messages"]] == ["预算更新为42万元", "交付日期12月20日", "已提取"]
        assert result["input_messages"] == []
        state = await agent.aget_state(config)
        assert state.values["_summarization_event"] is None
        with pytest.raises(ValueError, match="提取失败"):
            await agent.ainvoke({"input_messages": [HumanMessage(content="提取失败")]}, config)
        result = await agent.ainvoke({"input_messages": [HumanMessage(content="失败后新一轮")]}, config)
        assert [m.content for m in result["messages"]] == ["失败后新一轮", "已提取"]

    asyncio.run(run())
    assert requests == [["旧预算30万元"], ["预算更新为42万元", "交付日期12月20日"],
                        ["提取失败"], ["失败后新一轮"]]


def test_service_factory_trace_covers_both_calls(monkeypatch, setup_agent):
    from langchain_core.callbacks import BaseCallbackHandler
    from types import SimpleNamespace

    wrapper = importlib.import_module("agent_project.infra.observability.trace_wrapper")
    handlers = []

    class RecordingHandler(BaseCallbackHandler):
        def __init__(self, **kwargs):
            self.metadata = []
            handlers.append(self)

        def on_chain_start(self, serialized, inputs, *, run_id, **kwargs):
            self.metadata.append(kwargs.get("metadata", {}))

    monkeypatch.setattr(wrapper, "CallbackHandler", RecordingHandler)
    monkeypatch.setattr(wrapper, "get_thread_id", lambda: "memory-session")
    monkeypatch.setattr(agent_module.memory_agent_factory, "_get_model", lambda: ToolModel(responses=[AIMessage(content="完成")]))
    config = {"configurable": {"langgraph_auth_user_id": "alice", "thread_id": "memory-session"}}

    async def run():
        for text in ("预算36万元。", "预算改为42万元。"):
            runtime = SimpleNamespace(user=SimpleNamespace(identity="alice"))
            async with agent_module.factory_with_trace(config, runtime) as agent:
                await agent.ainvoke({"input_messages": [HumanMessage(content=text)]}, config=config)

    asyncio.run(run())
    assert len(handlers) == 2
    for handler in handlers:
        assert handler.metadata
        assert all(item["langfuse_user_id"] == "alice" for item in handler.metadata)
        assert all(item["langfuse_session_id"] == "memory-session" for item in handler.metadata)


def test_notebook_sdk_sends_only_each_round_messages(monkeypatch):
    import ast

    import httpx
    from langgraph_sdk.client import LangGraphClient
    from pydantic import SecretStr

    from agent_project.core.config.agent_settings import AgentSettings
    from agent_project.core.security import agent_token

    settings = AgentSettings(
        _env_file=None, server_url="http://agent.test",
        token_secret=SecretStr("memory-sdk-test-secret-" * 3),
    )
    monkeypatch.setattr(agent_token, "agent_settings", settings)
    requests = []

    def handle(request):
        assert request.url.path == "/runs/wait"
        token = request.headers["authorization"].removeprefix("Bearer ")
        assert agent_token.verify_agent_token(token) == "alice"
        payload = json.loads(request.content)
        requests.append(payload)
        return httpx.Response(200, json={"messages": [{"type": "ai", "content": "完成"}]})

    def get_client(*, url, headers):
        return LangGraphClient(httpx.AsyncClient(
            base_url=url, headers=headers, transport=httpx.MockTransport(handle),
        ))

    graphs = json.loads((ROOT / "langgraph.json").read_text())["graphs"]
    assert graphs["memory_agent"] == "agent_project.agents.memory_agent:factory_with_trace"
    notebook_path = ROOT / "课件/24. 分层记忆提取.ipynb"
    if not notebook_path.exists():
        pytest.skip("当前仓库不包含课件目录，跳过 Notebook SDK 示例校验")
    notebook = json.loads(notebook_path.read_text())
    source = next("".join(cell["source"]) for cell in notebook["cells"]
                  if "async def extract_memory" in "".join(cell["source"]))
    definition = next(node for node in ast.parse(source).body if isinstance(node, ast.AsyncFunctionDef))
    namespace = {
        "get_client": get_client, "agent_settings": settings,
        "create_agent_token": agent_token.create_agent_token, "user_id": "alice",
    }
    exec(compile(ast.Module(body=[definition], type_ignores=[]), "notebook-sdk", "exec"), namespace)
    rounds = [[HumanMessage(content="预算36万元。")], [HumanMessage(content="预算改为42万元。")]]

    async def run():
        for messages in rounds:
            result = await namespace["extract_memory"](messages)
            assert result["messages"][-1]["content"] == "完成"

    asyncio.run(run())
    assert len(requests) == 2
    for payload, messages in zip(requests, rounds, strict=True):
        assert payload["assistant_id"] == "memory_agent"
        assert payload["input"]["input_messages"] == [message.model_dump(mode="json") for message in messages]
        assert payload["config"] == {"recursion_limit": 100}
    graphs = json.loads((ROOT / "langgraph.json").read_text())["graphs"]
    assert graphs["memory_agent"] == "agent_project.agents.memory_agent:factory_with_trace"

