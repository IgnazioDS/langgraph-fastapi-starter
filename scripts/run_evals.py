#!/usr/bin/env python3
"""Ask the agent the questions in evals/cases.json and check its answers.

Tests prove the code works. This shows whether the answers are right, so run it after
changing the prompt, the model, or how documents are split. It calls your real model.

A case passes when its source is among the retrieved documents and the answer contains at
least one phrase of every group in "expect". This only looks for words, so ask for specific
facts such as a price: a yes/no question can pass with the wrong answer.

Usage:
    python scripts/run_evals.py
    make eval
"""

import argparse
import asyncio
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pydantic import BaseModel, TypeAdapter  # noqa: E402

EVAL_TENANT = "_evals"  # Kept apart from the documents of real tenants


class Case(BaseModel):
    question: str
    source: str
    expect: list[list[str]]


def failures(case: Case, answer: str, retrieved: list[str]) -> list[str]:
    """Reasons the case failed. Empty if it passed."""
    # Models like to write narrow or non-breaking spaces between a number and its unit
    text = " ".join(answer.lower().replace("’", "'").split())
    problems = [
        f"answer lacks any of {group}"
        for group in case.expect
        if not any(_mentions(text, phrase) for phrase in group)
    ]
    if not any(f"[{case.source}]" in text.splitlines() for text in retrieved):
        problems.append(f"{case.source} was not retrieved")
    return problems


def _mentions(text: str, phrase: str) -> bool:
    """Whether the phrase occurs as whole words, so "25" does not match "2025"."""
    return re.search(rf"(?<!\w){re.escape(phrase.lower())}(?!\w)", text) is not None


async def run(cases: list[Case]) -> int:
    """Run every case, print the results, and return the number that passed."""
    from langchain_core.messages import HumanMessage, ToolMessage

    from app.graph.graph import build_graph
    from app.graph.tools import retrieve_documents

    graph = build_graph()
    passed = 0
    for number, case in enumerate(cases, 1):
        result = await graph.ainvoke(
            {
                "messages": [HumanMessage(case.question)],
                "session_id": "eval",
                "tenant_id": EVAL_TENANT,
                "context": [],
                "run_id": f"eval_{number}",
                "input_tokens": 0,
                "output_tokens": 0,
            }
        )
        answer = str(result["messages"][-1].text)
        # The agent can find a document in the first search or later, with its tool
        found_by_tool = [
            str(message.text)
            for message in result["messages"]
            if isinstance(message, ToolMessage) and message.name == retrieve_documents.name
        ]
        problems = failures(case, answer, [*result["context"], *found_by_tool])
        passed += not problems
        print(f"{'FAIL' if problems else 'PASS'}  {case.question}")
        for problem in problems:
            print(f"      {problem}")
        if problems:
            print(f"      answer: {answer}")
    return passed


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the agent's answers")
    parser.add_argument("--cases", type=Path, default=ROOT / "evals" / "cases.json")
    parser.add_argument("--documents", type=Path, default=ROOT / "examples" / "documents")
    parser.add_argument(
        "--min-pass-rate", type=float, default=1.0, help="Exit 1 below this (default: 1.0)"
    )
    args = parser.parse_args()

    try:
        from app.config import config
        from app.db.connection import close_pool, init_pool
        from app.services.document_service import DocumentService, read_documents

        cases = TypeAdapter(list[Case]).validate_json(args.cases.read_bytes())
        if not cases:
            raise ValueError(f"{args.cases} has no cases")
        init_pool()
        try:
            DocumentService().ingest(
                read_documents(args.documents, root=args.documents),
                EVAL_TENANT,
                prune_prefix="",  # This tenant holds nothing else
            )
            passed = asyncio.run(run(cases))
        finally:
            close_pool()
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    print(f"\n{passed}/{len(cases)} passed with {config.llm_model}")
    return 0 if passed / len(cases) >= args.min_pass_rate else 1


if __name__ == "__main__":
    sys.exit(main())
