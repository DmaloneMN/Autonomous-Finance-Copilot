"""Turn repo files into search documents for the finance knowledge index.

Sources:
  knowledge/*.md (except README.md)       one document per "## " section (policies, procedures)
  samples/datasets/vendor_master.csv      one document per vendor
  samples/datasets/finance_transactions.csv  one document per transaction
"""
from __future__ import annotations

import csv
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
KNOWLEDGE_DIR = REPO_ROOT / "knowledge"
DATASETS_DIR = REPO_ROOT / "samples" / "datasets"

_KEY_UNSAFE = re.compile(r"[^A-Za-z0-9_\-=]")


def make_key(*parts: str) -> str:
    """Build a valid search document key (letters, digits, '_', '-', '=')."""
    return _KEY_UNSAFE.sub("-", "-".join(parts)).strip("-").lower()


def markdown_documents(directory: Path = KNOWLEDGE_DIR) -> Iterator[dict[str, Any]]:
    """Split each markdown file into one document per '## ' section.

    The file's front line '<!-- category: policy -->' sets the category (default 'policy').
    """
    for path in sorted(directory.glob("*.md")):
        if path.name.lower() == "readme.md":
            continue
        text = path.read_text(encoding="utf-8")
        category_match = re.search(r"<!--\s*category:\s*([\w-]+)\s*-->", text)
        category = category_match.group(1) if category_match else "policy"
        doc_title_match = re.search(r"^# (.+)$", text, re.MULTILINE)
        doc_title = doc_title_match.group(1).strip() if doc_title_match else path.stem
        sections = re.split(r"^## ", text, flags=re.MULTILINE)
        for section in sections[1:]:
            heading, _, body = section.partition("\n")
            body = body.strip()
            if not body:
                continue
            yield {
                "id": make_key("kb", path.stem, heading),
                "title": f"{doc_title}: {heading.strip()}",
                "content": body,
                "category": category,
                "source": f"knowledge/{path.name}",
                "tags": [doc_title],
            }


def vendor_documents(path: Path = DATASETS_DIR / "vendor_master.csv") -> Iterator[dict[str, Any]]:
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            content = (
                f"Vendor {row['vendor_name']} ({row['vendor_id']}) supplies {row['category']}. "
                f"Status: {row['status']}. Payment terms: {row['payment_terms']}. "
                f"Contract {row['contract_start']} to {row['contract_end']}. "
                f"Annual spend: {float(row['annual_spend_usd']):,.2f} USD "
                f"(billed in {row['currency']}, country {row['country']})."
            )
            yield {
                "id": make_key("vendor", row["vendor_id"]),
                "title": f"Vendor profile: {row['vendor_name']}",
                "content": content,
                "category": "vendor",
                "source": "samples/datasets/vendor_master.csv",
                "tags": [row["vendor_name"], row["category"], row["status"]],
            }


def transaction_documents(
    path: Path = DATASETS_DIR / "finance_transactions.csv",
) -> Iterator[dict[str, Any]]:
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            content = (
                f"Transaction {row['transaction_id']} on {row['date']}: "
                f"{float(row['amount']):,.2f} {row['currency']} to {row['vendor_name']} "
                f"for {row['description']}. Category {row['category']}, cost center "
                f"{row['cost_center']}, GL account {row['gl_account']}, approved by "
                f"{row['approved_by']}."
            )
            yield {
                "id": make_key(row["transaction_id"]),
                "title": f"Transaction {row['transaction_id']}: {row['vendor_name']}",
                "content": content,
                "category": "transaction",
                "source": "samples/datasets/finance_transactions.csv",
                "tags": [row["vendor_name"], row["category"], row["cost_center"]],
            }


def all_documents() -> list[dict[str, Any]]:
    return [*markdown_documents(), *vendor_documents(), *transaction_documents()]
