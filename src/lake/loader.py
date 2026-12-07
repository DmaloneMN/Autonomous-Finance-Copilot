"""Build the finance lakehouse: load sample data through Bronze, Silver and Gold.

Into ADLS Gen2 (after `az login`, or in Azure Cloud Shell):

    python -m src.lake.loader --account <storage-account> [--container finance-lakehouse]

Your identity needs "Storage Blob Data Contributor" on the storage account.

Into a local folder (no Azure needed):

    python -m src.lake.loader --local .lake

Re-running is safe: every table is overwritten with a fresh version (Delta keeps history).
"""
from __future__ import annotations

import argparse
from pathlib import Path

from src.lake.pipeline import DATASETS_DIR, run_pipeline
from src.lake.storage import LakeStorage


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the finance lakehouse.")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--account", help="ADLS Gen2 storage account name")
    target.add_argument("--local", help="Local folder to write Delta tables to")
    parser.add_argument("--container", default="finance-lakehouse", help="ADLS container")
    parser.add_argument("--datasets", default=str(DATASETS_DIR), help="Folder of source CSVs")
    args = parser.parse_args(argv)

    if args.account:
        storage = LakeStorage(account_name=args.account, container=args.container, local_path="")
    else:
        storage = LakeStorage(account_name="", local_path=args.local)

    print(f"Writing to {storage.location}")
    result = run_pipeline(storage, Path(args.datasets))
    for table, rows in result.tables.items():
        print(f"  {table:<32} {rows:>5} rows")
    print("Lakehouse is ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
