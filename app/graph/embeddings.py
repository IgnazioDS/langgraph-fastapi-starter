# EXTENSION POINT: Change how text becomes vectors here.
# Ingestion and search both call embed(), so they always use the same model.

from openai import OpenAI

from app.config import config

_BATCH_SIZE = 100  # Texts per request. Keeps a batch well below the API's token limit.


def embed(texts: list[str]) -> list[list[float]]:
    """Return one vector per text, in the same order."""
    client = OpenAI(
        api_key=config.openai_api_key,
        base_url=config.openai_base_url,
        timeout=config.llm_timeout,
    )
    batches = [texts[i : i + _BATCH_SIZE] for i in range(0, len(texts), _BATCH_SIZE)]
    return [
        item.embedding
        for batch in batches
        for item in client.embeddings.create(input=batch, model=config.embedding_model).data
    ]
