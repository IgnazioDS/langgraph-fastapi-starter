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

from langchain_core.tools import BaseTool, tool
from langgraph.prebuilt import InjectedState
from openai import OpenAI

from app.config import config
from app.db.connection import db_conn
from app.db.queries import DOCUMENTS_TABLE_EXISTS, SEARCH_DOCUMENTS

logger = logging.getLogger(__name__)

_MAX_DOCUMENTS = 20


def search_documents(query: str, tenant_id: str, top_k: int = 5) -> list[str]:
    """Return the tenant's document chunks closest to the query, best match first."""
    with db_conn() as conn, conn.cursor() as cur:
        cur.execute(DOCUMENTS_TABLE_EXISTS)
        row = cur.fetchone()
    if row is None or not row[0]:
        return []  # Checked first, so the embedding call is only paid for when it is useful.

    client = OpenAI(
        api_key=config.openai_api_key,
        base_url=config.openai_base_url,
        timeout=config.llm_timeout,
    )
    embedding = client.embeddings.create(input=query, model=config.embedding_model)

    with db_conn() as conn, conn.cursor() as cur:
        cur.execute(
            SEARCH_DOCUMENTS,
            {
                "embedding": str(embedding.data[0].embedding),
                "tenant_id": tenant_id,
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
    except Exception:
        # The model gets a neutral message: exception text can contain internal details.
        logger.exception("web_search_failed")
        return "Web search failed. Answer without it."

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
    except Exception:
        logger.exception("retrieve_documents_failed")
        return "Document retrieval failed. Answer without it."
    return "\n\n".join(documents) if documents else "No matching documents."


# All tools available to the agent.
TOOLS: list[BaseTool] = [web_search, retrieve_documents]
