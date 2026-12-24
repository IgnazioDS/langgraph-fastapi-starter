from unittest.mock import patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.config import config
from app.graph.graph import build_graph
from app.graph.nodes import retrieve_context
from app.graph.tools import retrieve_documents, search_documents, web_search
from app.services.document_service import Document, DocumentService
from tests.conftest import FakeEmbeddings, FakeLLM
from tests.test_graph.test_nodes import _make_state


@pytest.fixture
def documents(embeddings: FakeEmbeddings) -> None:
    service = DocumentService()
    service.ingest([Document("a.md", "blue whales"), Document("b.md", "red apples")], "t1")
    service.ingest([Document("c.md", "red apples of another tenant")], "t2")


def test_search_without_documents_makes_no_embedding_call(embeddings: FakeEmbeddings) -> None:
    assert search_documents("q", "t1") == []
    assert embeddings.texts == []


def test_search_is_ranked_and_tenant_scoped(documents: None) -> None:
    assert search_documents("red apples", "t1") == ["[b.md]\nred apples", "[a.md]\nblue whales"]
    assert search_documents("red apples", "t1", top_k=1) == ["[b.md]\nred apples"]
    assert search_documents("red apples", "unknown") == []


def _axis(index: int) -> list[float]:
    return [1.0 if i == index else 0.0 for i in range(3)]


def test_search_finds_exact_words_that_the_embedding_misses(embeddings: FakeEmbeddings) -> None:
    documents = [Document(f"{i}.md", f"Filler text {i}") for i in range(8)]
    documents.append(Document("ropes.md", "Climbing ropes cannot be returned"))
    # The embedding ranks the right document last
    vectors = {d.text: [1.0, 0.1 * i, 0.0] for i, d in enumerate(documents)}
    question = "Can I return a rope? It's for a friend & me: 'urgent' | <b>!"
    vectors[question] = _axis(0)

    def fake(texts: list[str]) -> list[list[float]]:
        return [vectors[text] for text in texts]

    with (
        patch("app.services.document_service.embed", fake),
        patch("app.graph.tools.embed", fake),
    ):
        DocumentService().ingest(documents, "t1")
        assert search_documents(question, "t1")[0] == (
            "[ropes.md]\nClimbing ropes cannot be returned"
        )


def test_search_ranks_by_meaning_when_no_word_matches(embeddings: FakeEmbeddings) -> None:
    documents = [Document("a.md", "apples"), Document("b.md", "bananas"), Document("c.md", "kiwi")]
    vectors = {"apples": _axis(1), "bananas": _axis(0), "kiwi": [0.5, 0.5, 0.0], "???": _axis(0)}

    def fake(texts: list[str]) -> list[list[float]]:
        return [vectors[text] for text in texts]

    with (
        patch("app.services.document_service.embed", fake),
        patch("app.graph.tools.embed", fake),
    ):
        DocumentService().ingest(documents, "t1")
        found = search_documents("???", "t1")
    assert found == ["[b.md]\nbananas", "[c.md]\nkiwi", "[a.md]\napples"]


def test_search_ignores_vectors_of_another_model(
    documents: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config, "embedding_model", "another-model")
    assert search_documents("red apples", "t1") == []


def test_model_cannot_choose_the_tenant() -> None:
    assert set(retrieve_documents.tool_call_schema.model_json_schema()["properties"]) == {
        "query",
        "top_k",
    }


async def test_agent_runs_tool_with_tenant_from_state(
    documents: None, llm: FakeLLM
) -> None:
    call = {"name": "retrieve_documents", "args": {"query": "q"}, "id": "c1", "type": "tool_call"}
    llm.reply("", tool_calls=[call])
    llm.reply("done")
    state = _make_state(messages=[HumanMessage("q")], tenant_id="t2")

    result = await build_graph().ainvoke(state)

    tool_message = result["messages"][-2]
    assert tool_message.content == "[c.md]\nred apples of another tenant"
    assert result["messages"][-1].content == "done"
    assert (result["input_tokens"], result["output_tokens"]) == (20, 10)
    assert "[c.md]\nred apples of another" in str(llm.prompts[0][0].content)  # Retrieved context


def test_retrieval_failure_never_reaches_the_prompt() -> None:
    state = _make_state(messages=[HumanMessage("q")])
    with patch("app.graph.nodes.search_documents", side_effect=RuntimeError("secret")):
        assert retrieve_context(state) == {"context": []}
    with patch("app.graph.tools.search_documents", side_effect=RuntimeError("secret")):
        result = retrieve_documents.invoke({"query": "q", "tenant_id": "t1"})
    assert result == "Document retrieval failed. Answer without it."


def test_retrieve_context_skips_empty_messages() -> None:
    assert retrieve_context(_make_state()) == {"context": []}
    assert retrieve_context(_make_state(messages=[AIMessage(" ")])) == {"context": []}


def test_web_search(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.graph.tools.config.tavily_api_key", None)
    assert "not configured" in web_search.invoke({"query": "q"})

    monkeypatch.setattr("app.graph.tools.config.tavily_api_key", "key")
    with patch("tavily.TavilyClient") as cls:
        cls.return_value.search.return_value = {
            "results": [{"title": "T", "url": "https://e.com", "content": "C"}]
        }
        assert web_search.invoke({"query": "q"}) == "**T**\nhttps://e.com\nC"
        cls.return_value.search.side_effect = RuntimeError("secret")
        assert web_search.invoke({"query": "q"}) == "Web search failed. Answer without it."
