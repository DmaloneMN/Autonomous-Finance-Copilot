"""Create or update the finance knowledge index and load documents into it.

Run from the repository root after `az login` (or in Azure Cloud Shell):

    python -m src.knowledge.loader --endpoint https://<search-service>.search.windows.net

Your identity needs "Search Service Contributor" (to create the index) and
"Search Index Data Contributor" (to upload documents) on the search service.
Re-running is safe: the index is updated in place and documents are upserted by id.
"""
from __future__ import annotations

import argparse
import sys
from typing import Any

from azure.identity import DefaultAzureCredential
from azure.search.documents import SearchClient
from azure.search.documents.indexes import SearchIndexClient

from src.knowledge.documents import all_documents
from src.knowledge.index_schema import build_index

BATCH_SIZE = 500


def load(endpoint: str, index_name: str, documents: list[dict[str, Any]]) -> int:
    credential = DefaultAzureCredential()
    index_client = SearchIndexClient(endpoint=endpoint, credential=credential)
    index_client.create_or_update_index(build_index(index_name))
    print(f"Index '{index_name}' is ready.")

    search_client = SearchClient(endpoint=endpoint, index_name=index_name, credential=credential)
    failed = 0
    for start in range(0, len(documents), BATCH_SIZE):
        batch = documents[start : start + BATCH_SIZE]
        results = search_client.merge_or_upload_documents(documents=batch)
        for result in results:
            if not result.succeeded:
                failed += 1
                print(f"  failed: {result.key}: {result.error_message}", file=sys.stderr)
    print(f"Uploaded {len(documents) - failed} of {len(documents)} documents.")
    return failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--endpoint", required=True, help="https://<name>.search.windows.net")
    parser.add_argument("--index", default="finance-knowledge", help="Index name")
    parser.add_argument(
        "--dry-run", action="store_true", help="List the documents without contacting Azure"
    )
    args = parser.parse_args(argv)

    documents = all_documents()
    if args.dry_run:
        for doc in documents:
            print(f"{doc['category']:<12} {doc['id']:<45} {doc['title']}")
        print(f"{len(documents)} documents.")
        return 0
    return 1 if load(args.endpoint, args.index, documents) else 0


if __name__ == "__main__":
    raise SystemExit(main())
