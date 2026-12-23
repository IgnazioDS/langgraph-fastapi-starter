from pathlib import Path

import pytest

from app.graph.tools import search_documents
from app.services.document_service import (
    Document,
    DocumentService,
    IngestResult,
    read_documents,
    source_name,
    split_text,
)
from tests.conftest import FakeEmbeddings


def test_split_keeps_short_text_whole() -> None:
    assert split_text("# Title\n\nOne.\n\n\nTwo.\n") == ["# Title\n\nOne.\n\nTwo."]
    assert split_text(" \n\n ") == []


def test_split_repeats_the_heading_of_a_continued_section() -> None:
    text = "## Rules\n\n" + "\n\n".join(f"Rule {i} " + "x" * 30 for i in range(4))
    chunks = split_text(text, max_chars=100)
    assert len(chunks) == 2
    assert all(chunk.startswith("## Rules\n\nRule") for chunk in chunks)
    assert all(f"Rule {i} " in "".join(chunks) for i in range(4))


@pytest.mark.parametrize("text", ["word " * 500, "x" * 2000, "A sentence. " * 200])
def test_split_breaks_oversized_paragraphs_without_losing_text(text: str) -> None:
    chunks = split_text(f"# T\n\n{text}", max_chars=200)
    assert max(map(len, chunks)) <= 200
    body = "".join(chunk.removeprefix("# T") for chunk in chunks)
    assert "".join(body.split()) == "".join(text.split())


def test_split_uses_the_heading_of_the_right_section() -> None:
    text = "## Returns\n\nA.\n## Warranty\n### Tents\n" + "Covered ten years. " * 20
    chunks = split_text(text, max_chars=100)
    assert chunks[0].startswith("## Returns\n\nA.\n\n## Warranty")
    assert len(chunks) > 3
    assert all(chunk.startswith("### Tents") for chunk in chunks[1:])


def test_split_does_not_take_code_comments_for_headings() -> None:
    text = "## Setup\n\n```bash\n# install\n\n# run\n```\n\n" + "Some text. " * 20
    chunks = split_text(text, max_chars=100)
    assert chunks[0].startswith("## Setup\n\n```bash\n# install\n\n# run\n```")
    assert all(chunk.startswith("## Setup") for chunk in chunks)


def test_read_documents_names_a_file_the_same_however_it_is_loaded(tmp_path: Path) -> None:
    folder = tmp_path / "handbook"
    (folder / "hr").mkdir(parents=True)
    (folder / "hr" / "leave.md").write_bytes(b"\xef\xbb\xbf# Leave")  # With a byte order mark
    (folder / "a.TXT").write_text("A")
    (folder / "logo.png").write_bytes(b"\xff")
    leave = Document("handbook/hr/leave.md", "# Leave")
    assert read_documents(folder, tmp_path) == [Document("handbook/a.TXT", "A"), leave]
    assert read_documents(folder / "hr", tmp_path) == [leave]
    assert read_documents(folder / "hr" / "leave.md", tmp_path) == [leave]

    (tmp_path / "current").symlink_to(folder)
    assert source_name(tmp_path / "current", tmp_path) == "current"


def test_read_documents_skips_hidden_files_but_not_a_hidden_parent(tmp_path: Path) -> None:
    folder = tmp_path / ".cache" / "docs"
    (folder / ".trash").mkdir(parents=True)
    (folder / ".trash" / "old.md").write_text("old")
    (folder / ".draft.md").write_text("draft")
    (folder / "a.md").write_text("A")
    assert read_documents(folder, folder) == [Document("a.md", "A")]


def test_read_documents_rejects_unusable_files(tmp_path: Path) -> None:
    (tmp_path / "latin.txt").write_bytes(b"caf\xe9")
    with pytest.raises(ValueError, match=r"latin\.txt is not UTF-8"):
        read_documents(tmp_path, tmp_path)
    (tmp_path / "latin.txt").write_bytes(b"a\x00b")
    with pytest.raises(ValueError, match="NUL"):
        read_documents(tmp_path, tmp_path)
    (tmp_path / "a.pdf").write_bytes(b"")
    with pytest.raises(ValueError, match="only .md, .txt"):
        read_documents(tmp_path / "a.pdf", tmp_path)
    with pytest.raises(ValueError, match="does not exist"):
        read_documents(tmp_path / "missing", tmp_path)
    with pytest.raises(ValueError, match="is not inside"):
        source_name(tmp_path, tmp_path / "elsewhere")


def test_ingest_embeds_only_what_changed(embeddings: FakeEmbeddings) -> None:
    service = DocumentService()
    first = [Document("d/a.md", "apples"), Document("d/b.md", "bananas")]
    assert service.ingest(first, "t1") == IngestResult(2, 0, 0, 2)

    embeddings.texts.clear()
    changed = [first[0], Document("d/b.md", "blueberries")]
    assert service.ingest(changed, "t1") == IngestResult(1, 1, 0, 1)
    assert embeddings.texts == ["blueberries"]
    assert sorted(search_documents("fruit", "t1")) == ["[d/a.md]\napples", "[d/b.md]\nblueberries"]


def test_prune_only_touches_its_own_folder_and_tenant(embeddings: FakeEmbeddings) -> None:
    service = DocumentService()
    old = [Document("d/a.md", "apples"), Document("d/old.md", "old"), Document("d2/x.md", "x")]
    service.ingest(old, "t1")
    service.ingest(old, "t2")

    assert service.ingest(old[:1], "t1", prune_prefix="d/").removed == 1
    assert sorted(search_documents("q", "t1")) == ["[d/a.md]\napples", "[d2/x.md]\nx"]
    assert len(search_documents("q", "t2")) == 3

    assert service.ingest([], "t1", prune_prefix="d/").removed == 1
    assert search_documents("q", "t1") == ["[d2/x.md]\nx"]
