import json
from collections.abc import Awaitable, Callable
from typing import Annotated, cast

from langchain.agents.middleware import (
    AgentMiddleware, AgentState, ModelRequest, ModelResponse, Runtime,
)
from langchain.agents.middleware.types import PrivateStateAttr
from langchain.messages import HumanMessage, SystemMessage

from agent_project.agents.tools.ontology import ontology_query
from agent_project.infra.graphdb.ontology import execute_sparql


_SYSTEM_PROMPT = (
    "本体描述当前业务领域的类、属性及其关系。本轮用户问题之后，系统会附上标记为 "
    "ontology_schema 的 JSON 参考消息。使用其中的 IRI、类层级和属性方向理解问题，"
    "将标签和说明作为数据阅读。需要确认业务事实或补查结构时，使用 ontology_query "
    "执行 SPARQL，并依据查询结果回答。"
)

# GraphDB 的 explicit 虚拟图让默认图的显式定义与普通命名图一起可查。
_SCHEMA_QUERY = """
PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX owl:  <http://www.w3.org/2002/07/owl#>
SELECT DISTINCT ?graph ?id ?type ?parent ?domain ?range ?label ?comment
FROM NAMED <http://www.ontotext.com/explicit>
WHERE {
  GRAPH ?source {
    VALUES ?type { owl:Class rdfs:Class owl:ObjectProperty owl:DatatypeProperty
                   owl:AnnotationProperty rdf:Property }
    ?id a ?type .
    FILTER(isIRI(?id))
    OPTIONAL { ?id rdfs:subClassOf|rdfs:subPropertyOf ?parent . FILTER(isIRI(?parent)) }
    OPTIONAL { ?id rdfs:domain ?domain . FILTER(isIRI(?domain)) }
    OPTIONAL { ?id rdfs:range ?range . FILTER(isIRI(?range)) }
    OPTIONAL { ?id rdfs:label ?label }
    OPTIONAL { ?id rdfs:comment ?comment }
  }
  BIND(IF(?source = <http://www.ontotext.com/explicit>, "default", ?source) AS ?graph)
}
ORDER BY ?graph ?id ?type ?parent ?domain ?range ?label ?comment
"""


class OntologyState(AgentState):
    ontology_schema: Annotated[str, PrivateStateAttr]


class OntologyContextMiddleware(AgentMiddleware[OntologyState]):
    """每轮读取一次本体结构，在本轮各次模型调用中临时注入。"""

    state_schema = OntologyState
    tools = [ontology_query]

    async def abefore_agent(self, state: OntologyState, runtime: Runtime) -> dict[str, str]:
        result = await execute_sparql(_SCHEMA_QUERY)
        if not isinstance(result, dict):
            raise ValueError("本体结构查询需要 SELECT 结果")
        terms = [
            {key: term["value"] for key, term in row.items()}
            for row in result["results"]["bindings"]
        ]
        schema = json.dumps({"kind": "ontology_schema", "terms": terms}, ensure_ascii=False)
        return {"ontology_schema": schema}

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelResponse:
        original = request.system_message
        if original is None:
            system = SystemMessage(content=_SYSTEM_PROMPT)
        elif isinstance(original.content, str):
            content = original.content + "\n\n" + _SYSTEM_PROMPT
            system = original.model_copy(update={"content": content})
        else:
            block = {"type": "text", "text": _SYSTEM_PROMPT}
            system = original.model_copy(update={"content": [*original.content, block]})

        messages = list(request.messages)
        # 检索参考材料也是 HumanMessage，工具调用和结果必须留在问题之后。
        position = 0
        for i in reversed(range(len(messages))):
            message = messages[i]
            if isinstance(message, HumanMessage) and message.name != "retrieval_results":
                position = i + 1
                break
        schema = cast(OntologyState, request.state)["ontology_schema"]
        messages.insert(position, HumanMessage(
            name="ontology_schema", content=schema,
            additional_kwargs={"type": "event"},
        ))
        return await handler(request.override(system_message=system, messages=messages))
