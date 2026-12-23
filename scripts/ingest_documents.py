#!/usr/bin/env python3
"""Load .md and .txt files into the documents table, where the agent can find them.

Run it again after editing files: only changed ones are embedded again.

Usage:
    python scripts/ingest_documents.py --path handbook --tenant-id acme
    make ingest DOCS=handbook TENANT=acme
    make ingest DOCS=handbook TENANT=acme PRUNE=1   # also remove deleted files
    make ingest DOCS=/srv/handbook ROOT=/srv        # a folder outside this one
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def main() -> int:
    parser = argparse.ArgumentParser(description="Load documents for the agent to search")
    parser.add_argument("--path", type=Path, required=True, help="A file or a folder")
    parser.add_argument(
        "--tenant-id",
        default="default",
        help="Tenant whose agent can read the documents (default: default)",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("."),
        help="Documents are named by their path from here, and the agent cites that name "
        "(default: the working directory)",
    )
    parser.add_argument(
        "--prune",
        action="store_true",
        help="Also remove stored documents of this folder that no longer exist in it",
    )
    args = parser.parse_args()
    if args.prune and args.path.is_file():
        parser.error("--prune needs a folder")

    try:
        from app.db.connection import close_pool, init_pool
        from app.services.document_service import DocumentService, read_documents, source_name

        documents = read_documents(args.path, args.root)
        folder = source_name(args.path, args.root)
        if args.prune and folder == ".":
            raise ValueError("--prune needs a folder below the root, not the root itself")
        if not documents:  # Also protects --prune from an empty or wrong folder
            raise ValueError(f"No .md or .txt files found in {args.path}")

        init_pool()
        try:
            result = DocumentService().ingest(
                documents,
                args.tenant_id,
                prune_prefix=f"{folder}/" if args.prune else None,
            )
        finally:
            close_pool()
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    print(
        f"{result.updated} updated ({result.chunks} chunks), {result.unchanged} unchanged, "
        f"{result.removed} removed, for tenant '{args.tenant_id}'"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
