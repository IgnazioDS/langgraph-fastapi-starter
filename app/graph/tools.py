# EXTENSION POINT: Add your custom tools here.
# Each tool is a function decorated with @tool.
# Add it to the TOOLS list at the bottom of this file. nodes.py binds that list to the
# model and graph.py executes it, so there is nothing else to register.
#
# Example:
# @tool
# def query_your_database(query: str) -> str:
#     """Query your product database. Use when the user asks about..."""
#     ...
#
# If a tool reads tenant data, take the tenant from the graph state as retrieve_documents
# does. Never let the model supply it.

import logging
from typing import Annotated

from langchain_core.tools import BaseTool, ToolException, tool
from langgraph.prebuilt import InjectedState

from app.config import config
from app.db.connection import db_conn
from app.db.queries import SEARCH_DOCUMENTS, TENANT_HAS_DOCUMENTS
from app.graph.embeddings import embed

logger = logging.getLogger(__name__)

_MAX_DOCUMENTS = 20


def search_documents(query: str, tenant_id: str, top_k: int = 5) -> list[str]:
    """Return the tenant's document chunks that match the query, by meaning and by keywords."""
    scope = {"tenant_id": tenant_id, "embedding_model": config.embedding_model}
    with db_conn() as conn, conn.cursor() as cur:
        cur.execute(TENANT_HAS_DOCUMENTS, scope)
        row = cur.fetchone()
    if row is None or not row[0]:
        return []  # Checked first, so the embedding call is only paid for when it is useful.

    [embedding] = embed([query])
    with db_conn() as conn, conn.cursor() as cur:
        cur.execute(
            SEARCH_DOCUMENTS,
            {
                **scope,
                "query": query,
                "embedding": str(embedding),
                "top_k": max(1, min(top_k, _MAX_DOCUMENTS)),
            },
        )
        return [f"[{source}]\n{content}" for content, source in cur.fetchall()]


@tool
def web_search(query: str) -> str:
    """Search the web for current information. Use when the user asks about recent events,
    facts you may not know, or anything that requires up-to-date information."""
    if not config.tavily_api_key:
        return "Web search is not configured. Set TAVILY_API_KEY to enable it."

    try:
        from tavily import TavilyClient

        results = TavilyClient(api_key=config.tavily_api_key).search(query=query, max_results=3)
    except Exception as e:
        # The model gets a neutral message: exception text can contain internal details.
        logger.exception("web_search_failed")
        raise ToolException("Web search failed. Answer without it.") from e

    formatted = [
        f"**{r.get('title', 'No title')}**\n{r.get('url', '')}\n{r.get('content', 'No content')}"
        for r in results.get("results", [])
    ]
    return "\n\n".join(formatted) if formatted else "No results found."


@tool
def retrieve_documents(
    query: str,
    tenant_id: Annotated[str, InjectedState("tenant_id")],
    top_k: int = 5,
) -> str:
    """Retrieve relevant documents from the knowledge base. Use when the user asks about
    topics that may be covered in indexed documents."""
    try:
        documents = search_documents(query, tenant_id, top_k)
    except Exception as e:
        logger.exception("retrieve_documents_failed")
        raise ToolException("Document retrieval failed. Answer without it.") from e
    return "\n\n".join(documents) if documents else "No matching documents."


# All tools available to the agent.
TOOLS: list[BaseTool] = [web_search, retrieve_documents]

# A ToolException reaches the model as a message instead of ending the run. Raise one for
# failures the model can work around, and the step is logged with status=error.
for _tool in TOOLS:
    _tool.handle_tool_error = True
