"""Runs the scripts' main() with their real arguments and the test database."""

import json
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest

from app.config import config
from app.db.connection import init_pool
from app.graph.tools import search_documents
from app.services.document_service import read_documents, split_text
from scripts import create_api_key, ingest_documents, revoke_api_key, run_evals
from tests.conftest import FakeEmbeddings, FakeLLM

Run = Callable[..., int]
SAMPLES = Path("examples/documents")


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch) -> Iterator[Run]:
    def call(script: object, *args: str) -> int:
        monkeypatch.setattr("sys.argv", ["script", *args])
        # In a thread, because asyncio.run() would close the event loop the async tests use
        with ThreadPoolExecutor(1) as executor:
            return executor.submit(script.main).result()  # type: ignore[attr-defined]

    yield call
    init_pool()  # The scripts close the pool the other tests share


def test_ingest_sample_documents(
    run: Run, embeddings: FakeEmbeddings, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(ingest_documents, "--path", "examples/documents") == 0
    assert "10 updated" in capsys.readouterr().out
    assert run(ingest_documents, "--path", "examples/documents", "--prune") == 0
    assert "0 updated (0 chunks), 10 unchanged, 0 removed" in capsys.readouterr().out
    init_pool()
    [best] = search_documents("what does express delivery cost", "default", top_k=1)
    assert best.startswith("[examples/documents/shipping.md]")


def test_ingest_reports_errors(
    run: Run, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(ingest_documents, "--path", str(tmp_path)) == 1
    assert "is not inside" in capsys.readouterr().err
    assert run(ingest_documents, "--path", str(tmp_path), "--root", str(tmp_path)) == 1
    assert "No .md or .txt files found" in capsys.readouterr().err


def test_prune_refuses_to_empty_a_folder_or_the_whole_tenant(
    run: Run, embeddings: FakeEmbeddings, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "handbook"
    folder.mkdir()
    (folder / "a.md").write_text("apples")
    args = ("--path", str(folder), "--root", str(tmp_path))
    assert run(ingest_documents, *args) == 0

    (folder / "a.md").unlink()
    assert run(ingest_documents, *args, "--prune") == 1
    assert "No .md or .txt files found" in capsys.readouterr().err
    assert run(ingest_documents, "--path", str(folder), "--root", str(folder), "--prune") == 1
    assert "below the root" in capsys.readouterr().err
    init_pool()
    assert search_documents("q", "default") == ["[handbook/a.md]\napples"]


def test_create_and_revoke_key(run: Run, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(create_api_key, "--name", "k") == 0
    out = capsys.readouterr().out
    key_id = next(line.split()[-1] for line in out.splitlines() if line.startswith("Key ID"))
    assert run(revoke_api_key, "--id", key_id, "--yes") == 0
    assert run(revoke_api_key, "--id", key_id, "--yes") == 1


def test_evals_pass_and_fail(
    run: Run,
    embeddings: FakeEmbeddings,
    llm: FakeLLM,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    case = {
        "question": "What does express delivery cost?",
        "source": "shipping.md",
        "expect": [["12 euros", "€12"]],
    }
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps([case, case]))

    llm.reply("It costs 12\u00a0euros.")
    llm.reply("It is free.")
    assert run(run_evals, "--cases", str(cases)) == 1
    assert f"1/2 passed with {config.llm_model}" in capsys.readouterr().out

    llm.reply("€12")
    llm.reply("No idea.")
    assert run(run_evals, "--cases", str(cases), "--min-pass-rate", "0.5") == 0


def test_evals_count_documents_found_by_the_tool(
    run: Run, embeddings: FakeEmbeddings, llm: FakeLLM, tmp_path: Path
) -> None:
    case = {"question": "Express?", "source": "shipping.md", "expect": [["€12"]]}
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps([case]))
    call = {
        "name": "retrieve_documents",
        "args": {"query": "what does express delivery cost"},
        "id": "c1",
        "type": "tool_call",
    }
    with patch("app.graph.nodes.search_documents", return_value=[]):  # The first search misses
        llm.reply("", tool_calls=[call])
        llm.reply("€12")
        assert run(run_evals, "--cases", str(cases)) == 0
        llm.reply("€12")
        assert run(run_evals, "--cases", str(cases)) == 1


@pytest.mark.parametrize(
    ("answer", "passes"),
    [
        ("It’s €25.", True),
        ("It costs **25 euros**.", True),
        ("I can't find that, but this was updated in 2025.", False),
        ("It costs 125 euros.", False),
    ],
)
def test_evals_match_whole_words(answer: str, passes: bool) -> None:
    case = run_evals.Case(question="q", source="a.md", expect=[["25 euros", "€25"]])
    assert (run_evals.failures(case, answer, ["[a.md]\ntext"]) == []) is passes
    assert run_evals.failures(case, "€25", ["[b.md]\ntext"]) == ["a.md was not retrieved"]


def test_shipped_cases_can_fail_on_retrieval() -> None:
    """Every case names a sample document, and one search cannot return all of them."""
    documents = read_documents(SAMPLES, SAMPLES)
    cases = json.loads(Path("evals/cases.json").read_text())
    assert {case["source"] for case in cases} <= {d.source for d in documents}
    assert sum(len(split_text(d.text)) for d in documents) >= 2 * 5  # Twice the search default
    assert any(len(split_text(d.text)) > 1 for d in documents)
