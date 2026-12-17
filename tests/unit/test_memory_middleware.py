"""记忆中间件的本地假模型、沙箱 Mock 和检查点验证。"""

import asyncio
import json
from copy import deepcopy
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from deepagents import DeepAgentState
from deepagents.backends.protocol import FileDownloadResponse
from langchain.agents import create_agent
from langchain.agents.middleware import AgentState
from langchain.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain.tools import ToolRuntime, tool
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.runtime import ExecutionInfo, Runtime
from langgraph.types import Command, Overwrite

from agent_project.domains.memory import middleware as module
from agent_project.agents.middlewares.structured_message import structured_message


@pytest.fixture
def saved_batches(monkeypatch):
    batches = []

    async def save(messages, user_id):
        batches.append((messages, user_id))
        return asyncio.create_task(asyncio.sleep(0))

    monkeypatch.setattr(module, 'save_memory', save)
    return batches


@pytest.fixture
def read_index(monkeypatch):
    read = AsyncMock(return_value=[FileDownloadResponse(
        path='/root/memory/INDEX.md', content='# 记忆索引一'.encode(),
    )])
    monkeypatch.setattr(module.SandboxBackend, 'adownload_files', read)
    return read


@pytest.mark.parametrize('state_schema', [AgentState, DeepAgentState])
@pytest.mark.parametrize('command_result', [False, True])
def test_timestamps_persist_across_turns(monkeypatch, state_schema, command_result, saved_batches, read_index):
    clock = iter(range(100, 120))
    monkeypatch.setattr(module, 'time_ns', lambda: next(clock) * 1_000_000)

    @tool
    def lookup(runtime: ToolRuntime) -> str | Command:
        """查询业务资料。"""
        if command_result:
            return Command(update={'messages': [ToolMessage(
                content='查到资料', tool_call_id=runtime.tool_call_id,
            )]})
        return '查到资料'

    calls = []

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, *args, **kwargs):
            calls.append(deepcopy(messages))
            return super()._generate(messages, *args, **kwargs)

    model = Model(responses=[
        AIMessage(content='', tool_calls=[{'name': 'lookup', 'args': {}, 'id': 'call'}]),
        AIMessage(content='答复'),
        AIMessage(content='继续答复'),
        AIMessage(content='下一轮答复'),
    ])
    agent = create_agent(
        model=model, tools=[lookup], middleware=[module.MemoryMiddleware(), structured_message],
        state_schema=state_schema, checkpointer=InMemorySaver(),
    )
    inputs = [
        HumanMessage(content='旧问题', id='old-user'),
        AIMessage(content='旧回答', id='old-ai'),
        HumanMessage(content='新问题', id='new-user', additional_kwargs={'type': 'event'}),
    ]
    original = deepcopy(inputs)

    async def run():
        config = {'configurable': {'thread_id': 'timestamps', 'langgraph_auth_user_id': 'owner'}}
        result = await agent.ainvoke({'messages': inputs}, config)
        messages = result['messages']
        assert len(messages) == 6
        assert [m.additional_kwargs['created_at'] for m in messages[:2]] == [100, 100]
        assert [m.additional_kwargs['created_at'] for m in messages[2:]] == [100, 101, 102, 103]
        assert messages[2].additional_kwargs['type'] == 'event'
        assert read_index.await_count == 1
        assert len(calls) == 2
        read_index.assert_awaited_with(['/root/memory/INDEX.md'])
        read_index.return_value = [FileDownloadResponse(
            path='/root/memory/INDEX.md', content='# 记忆索引二'.encode(),
        )]
        saved = deepcopy(messages)
        result = await agent.ainvoke({'messages': [HumanMessage(
            content='继续', additional_kwargs={'created_at': 42},
        )]}, config)
        assert result['messages'][:6] == saved
        assert result['messages'][6].additional_kwargs['created_at'] == 42
        assert result['messages'][7].additional_kwargs['created_at'] == 111
        snapshot = await agent.aget_state(config)
        assert snapshot.values['messages'] == result['messages']
        assert snapshot.values['next_archive_sequence'] == 8
        assert snapshot.values['last_archived_message_id'] == result['messages'][-1].id
        assert [len(batch) for batch, _ in saved_batches] == [6, 2]
        assert all(user_id == 'owner' for _, user_id in saved_batches)
        records = [record for batch, _ in saved_batches for record in batch]
        assert [record.sequence for record in records] == list(range(8))
        assert [record.message for record in records] == [m.model_dump(mode='json') for m in result['messages']]
        assert [record.role for record in records] == ['user', 'assistant', 'user', 'assistant', 'tool', 'assistant', 'user', 'assistant']
        assert records[2].message_type == 'event'
        assert all(record.thread_id == 'timestamps' for record in records)
        assert all(record.agent_scope == 'main' for record in records)
        assert records[6].created_at == 42

        # 缩短消息历史，但保留归档位置；序号仍从图状态继续。
        await agent.aupdate_state(config, {'messages': Overwrite([result['messages'][-1]])})
        await agent.ainvoke({'messages': [HumanMessage(content='下一轮')]}, config)
        assert [record.sequence for record in saved_batches[-1][0]] == [8, 9]
        snapshot = await agent.aget_state(config)
        assert snapshot.values['next_archive_sequence'] == 10
        assert read_index.await_count == 3
        assert len(calls) == 4
        assert snapshot.values['memory_index'] == '# 记忆索引二'
        assert all(m.additional_kwargs.get('type') != 'memory' for m in snapshot.values['messages'])
        for request, index in zip(calls, ['# 记忆索引一', '# 记忆索引一', '# 记忆索引二', '# 记忆索引二'], strict=True):
            assert sum(m.additional_kwargs.get('type') == 'memory' for m in request) == 1
            assert request[-1].additional_kwargs['type'] == 'memory'
            payload = json.loads(request[-1].content)
            assert payload['type'] == 'memory'
            assert payload['content'] == index
            assert datetime.fromisoformat(payload['timestamp']).utcoffset().total_seconds() == 28800
            assert 'type 为 memory 的 JSON' in request[0].text

    asyncio.run(run())
    assert inputs == original


def test_after_model_fills_missing_times(monkeypatch):
    monkeypatch.setattr(module, 'time_ns', lambda: 999_000_000)
    messages = [
        AIMessage(content='回答', additional_kwargs={'created_at': 10, 'other': True}),
        ToolMessage(content='结构化输出', tool_call_id='structured'),
    ]
    before = deepcopy(messages)
    result = asyncio.run(module.MemoryMiddleware().aafter_model(
        {'messages': messages}, Runtime(),
    ))
    assert messages == before
    assert result['messages'][0].additional_kwargs == messages[0].additional_kwargs
    assert result['messages'][1].additional_kwargs['created_at'] == 999


def test_archive_failure_keeps_progress_and_skips_system(monkeypatch):
    monkeypatch.setattr(module, 'get_user_id', lambda: 'owner')
    save = AsyncMock(side_effect=RuntimeError('archive failed'))
    monkeypatch.setattr(module, 'save_memory', save)
    middleware = module.MemoryMiddleware()
    runtime = Runtime(execution_info=ExecutionInfo(
        checkpoint_id='checkpoint', checkpoint_ns='child|MemoryMiddleware.aafter_agent:task', task_id='task',
        thread_id='thread', run_id='run',
    ))
    state = {
        'messages': [
            HumanMessage(id='old', content='旧消息', additional_kwargs={'created_at': 1}),
            SystemMessage(id='system', content='系统指令'),
            AIMessage(id='new', content='新回复', additional_kwargs={'created_at': 2}),
        ],
        'last_archived_message_id': 'old',
        'next_archive_sequence': 12,
    }
    before = deepcopy(state)
    with pytest.raises(RuntimeError, match='archive failed'):
        asyncio.run(middleware.aafter_agent(state, runtime))
    assert state == before
    records, user_id = save.call_args.args
    assert user_id == 'owner'
    assert len(records) == 1
    assert records[0].message['id'] == 'new'
    assert records[0].sequence == 12
    assert records[0].run_id == 'run'
    assert records[0].agent_scope == 'child'
    assert middleware._to_raw_messages(state, runtime, 'owner')[0].id == records[0].id
    assert middleware._to_raw_messages(state, runtime, 'other')[0].id != records[0].id


@pytest.mark.parametrize('enable_trim,tokens', [(False, 100), (True, 99)])
def test_after_agent_does_not_wait_for_extraction(monkeypatch, enable_trim, tokens):
    monkeypatch.setattr(module, 'get_user_id', lambda: 'owner')
    runtime = Runtime(execution_info=ExecutionInfo(
        checkpoint_id='checkpoint', checkpoint_ns='', task_id='task', thread_id='thread',
    ))
    state = {'messages': [AIMessage(
        id='new', content='回复', additional_kwargs={'created_at': 2},
        usage_metadata={'input_tokens': tokens, 'output_tokens': 0, 'total_tokens': tokens},
    )]}
    middleware = module.MemoryMiddleware(config=module.MemoryConfig(
        enable_trim=enable_trim, trim_threshold_tokens=100,
    ))

    async def run():
        gate = asyncio.Event()

        async def extract():
            await gate.wait()

        task = asyncio.create_task(extract())
        save = AsyncMock(return_value=task)
        monkeypatch.setattr(module, 'save_memory', save)
        update = await middleware.aafter_agent(state, runtime)
        assert update == {'last_archived_message_id': 'new', 'next_archive_sequence': 1}
        assert not task.done()
        state.update(update)
        assert await middleware.aafter_agent(state, runtime) is None
        assert save.await_count == 1
        gate.set()
        await task

    asyncio.run(run())


@pytest.mark.parametrize('result', [
    FileDownloadResponse(path='/root/memory/INDEX.md', error='file_not_found'),
    FileDownloadResponse(path='/root/memory/INDEX.md', content=None),
])
def test_index_read_failure_does_not_reuse_old_index(monkeypatch, result):
    monkeypatch.setattr(module.SandboxBackend, 'adownload_files', AsyncMock(return_value=[result]))
    state = {'messages': [], 'memory_index': '旧索引'}
    with pytest.raises(RuntimeError, match='读取记忆总索引失败'):
        asyncio.run(module.MemoryMiddleware().abefore_agent(state, Runtime()))
    assert state['memory_index'] == '旧索引'


@pytest.mark.parametrize('outcome', ['success', 'failure', 'cancel'])
def test_trim_waits_for_extraction(monkeypatch, outcome):
    monkeypatch.setattr(module, 'get_user_id', lambda: 'owner')
    middleware = module.MemoryMiddleware(config=module.MemoryConfig(trim_threshold_tokens=100))
    runtime = Runtime(execution_info=ExecutionInfo(
        checkpoint_id='checkpoint', checkpoint_ns='', task_id='task', thread_id='thread',
    ))
    state = {
        'messages': [
            SystemMessage(id='system', content='保留系统指令'),
            HumanMessage(id='old-user', content='旧问题'),
            AIMessage(id='old-ai', content='旧回答'),
            HumanMessage(id='new-user', content='新问题', additional_kwargs={'created_at': 1}),
            AIMessage(id='new-ai', content='新回答', additional_kwargs={'created_at': 2},
                usage_metadata={'input_tokens': 90, 'output_tokens': 10, 'total_tokens': 100}),
        ],
        'last_archived_message_id': 'old-ai',
        'next_archive_sequence': 2,
    }
    before = deepcopy(state)

    async def run():
        gate = asyncio.Event()

        async def extract():
            await gate.wait()
            if outcome == 'failure':
                raise RuntimeError('extraction failed')

        task = asyncio.create_task(extract())
        save = AsyncMock(return_value=task)
        monkeypatch.setattr(module, 'save_memory', save)
        pending = asyncio.create_task(middleware.aafter_agent(state, runtime))
        await asyncio.sleep(0)
        assert save.await_count == 1
        assert not pending.done()
        assert state == before
        if outcome == 'cancel':
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
        else:
            gate.set()
            if outcome == 'failure':
                with pytest.raises(RuntimeError, match='extraction failed'):
                    await pending
            else:
                update = await pending
                assert update['last_archived_message_id'] == 'new-ai'
                assert update['next_archive_sequence'] == 4
                retained = update['messages'].value
                assert retained[0] == before['messages'][0]
                assert retained[1].additional_kwargs['type'] == 'history_placeholder'
                assert retained[2:] == before['messages'][3:]
        assert state == before

    asyncio.run(run())


@pytest.mark.parametrize('state_schema', [AgentState, DeepAgentState])
def test_trim_keeps_current_turn_and_sequence(state_schema, saved_batches, read_index):
    @tool
    def lookup() -> str:
        """查询资料。"""
        return '查询结果'

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    usage = {'input_tokens': 90, 'output_tokens': 10, 'total_tokens': 100}
    agent = create_agent(
        model=Model(responses=[
            AIMessage(content='第一轮回复'),
            AIMessage(content='', tool_calls=[{'name': 'lookup', 'args': {}, 'id': 'call'}], usage_metadata=usage),
            AIMessage(content='第二轮回复', usage_metadata=usage),
            AIMessage(content='第三轮回复', usage_metadata=usage),
        ]),
        tools=[lookup],
        middleware=[module.MemoryMiddleware(config=module.MemoryConfig(trim_threshold_tokens=100))],
        state_schema=state_schema, checkpointer=InMemorySaver(),
    )

    async def run():
        config = {'configurable': {'thread_id': 'trim', 'langgraph_auth_user_id': 'owner'}}
        await agent.ainvoke({'messages': [HumanMessage(content='第一问')]}, config)
        result = await agent.ainvoke({'messages': [HumanMessage(content='第二问')]}, config)
        messages = result['messages']
        assert len(messages) == 5
        assert messages[0].additional_kwargs['type'] == 'history_placeholder'
        assert [message.type for message in messages[1:]] == ['human', 'ai', 'tool', 'ai']
        assert messages[1].content == '第二问'
        assert messages[2].tool_calls[0]['id'] == messages[3].tool_call_id
        result = await agent.ainvoke({'messages': [HumanMessage(content='第三问')]}, config)
        messages = result['messages']
        assert len(messages) == 3
        assert messages[0].additional_kwargs['type'] == 'history_placeholder'
        assert messages[1].content == '第三问'
        snapshot = await agent.aget_state(config)
        assert snapshot.values['next_archive_sequence'] == 8
        assert snapshot.values['last_archived_message_id'] == messages[-1].id
        records = [record for batch, _ in saved_batches for record in batch]
        assert [record.sequence for record in records] == list(range(8))
        assert all(record.message_type != 'history_placeholder' for record in records)
        assert 'history_placeholder' in module.MEMORY_SYSTEM_PROMPT

    asyncio.run(run())


def test_token_threshold_uses_latest_usage_and_estimates_when_missing():
    middleware = module.MemoryMiddleware(config=module.MemoryConfig(trim_threshold_tokens=100))
    old = AIMessage(content='旧回复', usage_metadata={'input_tokens': 200, 'output_tokens': 0, 'total_tokens': 200})
    latest = AIMessage(content='当前回复', usage_metadata={'input_tokens': 99, 'output_tokens': 0, 'total_tokens': 99})
    assert not middleware._should_trim({'messages': [old, latest]})
    assert middleware._should_trim({'messages': [AIMessage(content='a' * 1000)]})
    assert not middleware._should_trim({'messages': [AIMessage(content='短回复')]})


def test_main_agent_mounts_memory_with_single_json_envelope(monkeypatch, saved_batches, read_index):
    from agent_project.agents.main_agent import MainAgentFactory
    from agent_project.agents.memory_agent import MemoryAgentFactory
    from agent_project.agents.middlewares import ontology_context

    monkeypatch.setattr(ontology_context, 'execute_sparql', AsyncMock(return_value={'results': {'bindings': []}}))
    calls = []
    bound_tools = set()

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            from langchain_core.utils.function_calling import convert_to_openai_tool
            bound_tools.update(convert_to_openai_tool(tool)['function']['name'] for tool in tools)
            return self

        def _generate(self, messages, *args, **kwargs):
            calls.append(deepcopy(messages))
            return super()._generate(messages, *args, **kwargs)

    factory = MainAgentFactory()
    assert [m.name for m in factory.get_middlewares()] == [
        'turn_summary', 'OntologyContextMiddleware', 'MemoryMiddleware', 'structured_message',
    ]
    assert not any(isinstance(m, module.MemoryMiddleware) for m in MemoryAgentFactory().get_middlewares())

    async def run():
        agent = await factory.create_agent(
            model=Model(responses=[
                AIMessage(content='第一轮回复'),
                AIMessage(content='第二轮回复', usage_metadata={
                    'input_tokens': 29990, 'output_tokens': 10, 'total_tokens': 30000,
                }),
            ]),
            system_prompt='主 Agent 系统指令', tools=[], subagents=[], skills=[],
            checkpointer=InMemorySaver(),
        )
        config = {'configurable': {'thread_id': 'main-memory', 'langgraph_auth_user_id': 'owner'}}
        await agent.ainvoke({'messages': [HumanMessage(content='第一问')]}, config)
        result = await agent.ainvoke({'messages': [HumanMessage(content='第二问')]}, config)
        assert len(result['messages']) == 3
        assert result['messages'][0].additional_kwargs['type'] == 'history_placeholder'
        assert result['messages'][1].content == '第二问'
        assert result['turn_summary'][-1]['content'] == '第二轮回复'
        state = await agent.aget_state(config)
        assert state.values['next_archive_sequence'] == 4

    asyncio.run(run())
    assert {'get_raw_message', 'list_raw_messages', 'search_raw_messages'} <= bound_tools
    assert read_index.await_count == 2
    assert [len(batch) for batch, _ in saved_batches] == [2, 2]
    for messages in calls:
        assert '主 Agent 系统指令' in messages[0].text
        payload = json.loads(messages[-1].content)
        assert payload['type'] == 'memory'
        assert payload['content'] == '# 记忆索引一'
        assert sum(m.additional_kwargs.get('type') == 'memory' for m in messages) == 1
