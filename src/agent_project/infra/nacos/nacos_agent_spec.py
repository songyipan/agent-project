from agent_project.infra.nacos.nacos_schemas import AgentSpec
from agent_project.infra.nacos.nacos_access_token import get_access_token
from agent_project.core.config.nacos_settings import nacos_settings
from agent_project.infra.nacos.nacos_mcp import get_mcps
from agent_project.core.utils.func_tools import func_cache
from agent_project.infra.nacos.nacos_prompt import get_prompts
from agent_project.infra.nacos.nacos_skill import save_skills
import asyncio
import json
import httpx


@func_cache(ttl=nacos_settings.ttl, lazy=True)
async def get_agent_spec(agent_name: str, *, sync_skills: bool = True) -> AgentSpec:
    """读取 Agent 配置；不使用 Skill 的调用方可关闭共享卷同步。"""
    access_token = await get_access_token()
    async with httpx.AsyncClient(
        base_url=nacos_settings.server_address, headers={"accessToken": access_token}
    ) as client:
        response = await client.get(
            "/nacos/v3/client/ai/agentspecs",
            params={
                "namespaceId": nacos_settings.namespace_id,
                "name": agent_name,
                "label": "production",
            },
        )
        response = response.json()
    if response["code"] != 0:
        return AgentSpec(name=agent_name)

    response = response["data"]
    config = response.get("content", {})
    config = json.loads(config)
    if "mcps" in config:
        config["mcps"] = await get_mcps(config["mcps"])

    system_prompt = (
        response.get("resource", {})
        .get(f"instruction_{agent_name}/AGENTS__MD", {})
        .get("content", "")
    )

    config["name"] = agent_name
    link_prompts = config.get("link_prompts", [])
    prompt = await get_prompts(link_prompts)
    config["system_prompt"] = system_prompt + "\n\n" + prompt
    if sync_skills:
        skills = config.get("skills", [])
        await save_skills(agent_name, skills)
    return AgentSpec.model_validate(config)


if __name__ == "__main__":

    async def main():
        await get_agent_spec("main_agent")
        await get_agent_spec("main_agent")
        await get_agent_spec("main_agent")
        await get_agent_spec("retrieve_agent")
        await get_agent_spec("retrieve_agent")
        await get_agent_spec("retrieve_agent")
        await asyncio.sleep(5)
        await get_agent_spec("main_agent")
        await get_agent_spec("retrieve_agent")
        await asyncio.sleep(5)

    asyncio.run(main())
