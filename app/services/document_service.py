# EXTENSION POINT: Change which files are read, or how they are split, here.
# To support PDF or HTML: extract the text in read_documents() and add the suffix.

import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.config import config
from app.db.connection import db_conn
from app.db.queries import (
    DELETE_DOCUMENT,
    DELETE_MISSING_DOCUMENTS,
    GET_DOCUMENT_CHUNKS,
    INSERT_DOCUMENT_CHUNK,
)
from app.graph.embeddings import embed

SUPPORTED_SUFFIXES = frozenset({".md", ".txt"})
MAX_CHUNK_CHARS = 1500

_HEADING = re.compile(r"#{1,6} ")


@dataclass(frozen=True)
class Document:
    source: str  # Shown to the model as the citation, e.g. handbook/returns.md
    text: str


@dataclass(frozen=True)
class IngestResult:
    updated: int  # Documents that were new or changed
    unchanged: int
    removed: int
    chunks: int  # Chunks written for the updated documents


def read_documents(path: Path, root: Path) -> list[Document]:
    """Read one file, or every supported file below a folder. Skips hidden files and folders.

    Sources are paths relative to root, so a file keeps its name however it is loaded.
    """
    if not path.exists():
        raise ValueError(f"{path} does not exist")
    if path.is_file() and path.suffix.lower() not in SUPPORTED_SUFFIXES:
        raise ValueError(f"{path}: only {', '.join(sorted(SUPPORTED_SUFFIXES))} are supported")
    files = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())
    return [
        Document(source_name(file, root), _read_text(file))
        for file in files
        if file.suffix.lower() in SUPPORTED_SUFFIXES
        and not any(part.startswith(".") for part in file.relative_to(path).parts)
    ]


def source_name(path: Path, root: Path) -> str:
    """The path relative to root. Symlinks keep their own name, not their target's."""
    absolute, base = Path(os.path.abspath(path)), Path(os.path.abspath(root))
    if not absolute.is_relative_to(base):
        raise ValueError(f"{path} is not inside {base}. Set the root to a folder that contains it")
    return absolute.relative_to(base).as_posix()


def _read_text(file: Path) -> str:
    try:
        text = file.read_text(encoding="utf-8-sig")  # Also drops a byte order mark
    except UnicodeDecodeError as e:
        raise ValueError(f"{file} is not UTF-8 text") from e
    if "\x00" in text:
        raise ValueError(f"{file} contains NUL characters")
    return text


def split_text(text: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """Split text into chunks of whole paragraphs, breaking up only the oversized ones.

    A chunk that continues a Markdown section starts with that section's heading, so it
    still says what it is about.
    """
    chunks: list[str] = []
    current = heading = ""
    for block, is_heading in _blocks(text):
        if is_heading:
            heading = block.splitlines()[0][: max_chars // 4]
        for index, piece in enumerate(_split_paragraph(block, max_chars - len(heading) - 2)):
            if current and len(current) + 2 + len(piece) > max_chars:
                chunks.append(current)
                current = "" if is_heading and index == 0 else heading
            current = f"{current}\n\n{piece}" if current else piece
    return [*chunks, current] if current else chunks


def _blocks(text: str) -> list[tuple[str, bool]]:
    """Paragraphs, each with whether it starts with a heading. A code block stays whole."""
    blocks: list[tuple[list[str], bool]] = [([], False)]
    fence = ""
    for line in text.splitlines():
        marker = line.strip()[:3]
        is_heading = not fence and _HEADING.match(line) is not None
        if is_heading or (not fence and not line.strip()):
            blocks.append(([], is_heading))
        if marker in ("```", "~~~") and fence in ("", marker):
            fence = "" if fence else marker
        blocks[-1][0].append(line)
    stripped = [("\n".join(lines).strip(), is_heading) for lines, is_heading in blocks]
    return [(block, is_heading) for block, is_heading in stripped if block]


def _split_paragraph(paragraph: str, max_chars: int) -> list[str]:
    pieces = []
    while len(paragraph) > max_chars:
        # Prefer the end of a sentence, then a space, then cut mid-word
        window = paragraph[:max_chars]
        cut = max(window.rfind(". ") + 1, window.rfind("\n")) or window.rfind(" ")
        cut = cut if cut > 0 else max_chars
        pieces.append(paragraph[:cut].strip())
        paragraph = paragraph[cut:].strip()
    return [*pieces, paragraph] if paragraph else pieces


class DocumentService:
    def ingest(
        self, documents: list[Document], tenant_id: str, prune_prefix: str | None = None
    ) -> IngestResult:
        """Store documents for one tenant, replacing earlier versions of the same source.

        Unchanged documents are skipped, so running this again costs nothing.
        With prune_prefix, also deletes the tenant's stored documents whose source starts with
        it and that are not in the list.
        """
        updated = chunks_written = 0
        for document in documents:
            chunks = split_text(document.text)
            if self._stored_chunks(document.source, tenant_id) == chunks:
                continue
            # Embedded before the transaction, so a slow API call holds no connection
            self._replace(document.source, tenant_id, chunks, embed(chunks))
            updated += 1
            chunks_written += len(chunks)

        removed = 0
        if prune_prefix is not None:
            removed = self._prune(tenant_id, prune_prefix, [d.source for d in documents])
        return IngestResult(updated, len(documents) - updated, removed, chunks_written)

    def _stored_chunks(self, source: str, tenant_id: str) -> list[str]:
        with db_conn() as conn, conn.cursor() as cur:
            cur.execute(
                GET_DOCUMENT_CHUNKS,
                {
                    "tenant_id": tenant_id,
                    "source": source,
                    "embedding_model": config.embedding_model,
                },
            )
            return [content for (content,) in cur.fetchall()]

    def _replace(
        self, source: str, tenant_id: str, chunks: list[str], embeddings: list[list[float]]
    ) -> None:
        with db_conn() as conn, conn.cursor() as cur:
            cur.execute(DELETE_DOCUMENT, {"tenant_id": tenant_id, "source": source})
            for index, (content, embedding) in enumerate(zip(chunks, embeddings, strict=True)):
                cur.execute(
                    INSERT_DOCUMENT_CHUNK,
                    {
                        "id": str(uuid.uuid4()),
                        "tenant_id": tenant_id,
                        "source": source,
                        "chunk_index": index,
                        "content": content,
                        "embedding_model": config.embedding_model,
                        "embedding": str(embedding),
                    },
                )

    def _prune(self, tenant_id: str, prefix: str, keep: list[str]) -> int:
        with db_conn() as conn, conn.cursor() as cur:
            cur.execute(
                DELETE_MISSING_DOCUMENTS,
                {"tenant_id": tenant_id, "prefix": prefix, "keep": keep},
            )
            return len({source for (source,) in cur.fetchall()})
