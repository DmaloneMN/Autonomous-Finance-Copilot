"""Read and write Delta tables in the finance lakehouse.

Two backends, chosen by settings:
  ADLS Gen2   ADLS_ACCOUNT_NAME is set. Signs in with DefaultAzureCredential (the app's
              managed identity in Azure, your `az login` locally) and hands deltalake a
              short-lived bearer token, so no account keys or connection strings are used.
  Local disk  LAKE_LOCAL_PATH is set (or passed). For development and tests.

Tables live at  <root>/<zone>/<table>, with zone one of bronze, silver, gold.
A Fabric lakehouse can later read the same tables through a OneLake shortcut to this
storage account, with no data copy.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd
from azure.core.credentials import AccessToken, TokenCredential
from deltalake import DeltaTable, write_deltalake

from src.config import settings

if TYPE_CHECKING:
    from azure.storage.filedatalake import FileSystemClient

STORAGE_SCOPE = "https://storage.azure.com/.default"
ZONES = ("bronze", "silver", "gold")
_TOKEN_REFRESH_MARGIN_SECONDS = 300


class LakeStorage:
    def __init__(
        self,
        *,
        account_name: str | None = None,
        container: str | None = None,
        local_path: str | Path | None = None,
        credential: TokenCredential | None = None,
    ) -> None:
        self.account_name = (
            account_name if account_name is not None else settings.adls_account_name
        )
        self.container = container or settings.adls_container
        local = local_path if local_path is not None else settings.lake_local_path
        self.local_path = Path(local).resolve() if local else None
        self._credential = credential
        self._token: AccessToken | None = None

    @property
    def configured(self) -> bool:
        return bool(self.account_name) or self.local_path is not None

    @property
    def location(self) -> str:
        if self.account_name:
            return f"abfss://{self.container}@{self.account_name}.dfs.core.windows.net"
        if self.local_path is not None:
            return str(self.local_path)
        raise RuntimeError("Lake is not configured: set ADLS_ACCOUNT_NAME or LAKE_LOCAL_PATH.")

    def table_uri(self, zone: str, table: str) -> str:
        if zone not in ZONES:
            raise ValueError(f"Unknown zone '{zone}'. Use one of {ZONES}.")
        return f"{self.location}/{zone}/{table}"

    def _storage_options(self) -> dict[str, str] | None:
        if not self.account_name:
            return None
        if self._credential is None:
            from azure.identity import DefaultAzureCredential

            self._credential = DefaultAzureCredential()
        token = self._token
        if token is None or token.expires_on - time.time() < _TOKEN_REFRESH_MARGIN_SECONDS:
            token = self._credential.get_token(STORAGE_SCOPE)
            self._token = token
        return {"account_name": self.account_name, "bearer_token": token.token}

    def write_table(self, dataframe: pd.DataFrame, zone: str, table: str) -> str:
        uri = self.table_uri(zone, table)
        if self.local_path is not None and not self.account_name:
            Path(uri).parent.mkdir(parents=True, exist_ok=True)
        write_deltalake(
            uri,
            dataframe,
            mode="overwrite",
            schema_mode="overwrite",
            storage_options=self._storage_options(),
        )
        return uri

    # ── plain files (used for run history) ──────────────────────────────────

    def _file_system(self) -> FileSystemClient:
        from azure.storage.filedatalake import DataLakeServiceClient

        if self._credential is None:
            from azure.identity import DefaultAzureCredential

            self._credential = DefaultAzureCredential()
        service = DataLakeServiceClient(
            account_url=f"https://{self.account_name}.dfs.core.windows.net",
            credential=self._credential,
        )
        return service.get_file_system_client(self.container)

    def _local_root(self) -> Path:
        if self.local_path is None:
            raise RuntimeError("Lake is not configured: set ADLS_ACCOUNT_NAME or LAKE_LOCAL_PATH.")
        return self.local_path

    def _local_file(self, path: str) -> Path:
        root = self._local_root()
        target = (root / path).resolve()
        if root not in target.parents:
            raise ValueError(f"Path escapes the lake folder: {path}")
        return target

    def write_text(self, path: str, text: str) -> None:
        if self.account_name:
            self._file_system().get_file_client(path).upload_data(
                text.encode("utf-8"), overwrite=True
            )
            return
        target = self._local_file(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def read_text(self, path: str) -> str:
        if self.account_name:
            data: bytes = self._file_system().get_file_client(path).download_file().readall()
            return data.decode("utf-8")
        return self._local_file(path).read_text(encoding="utf-8")

    def list_files(self, prefix: str) -> list[str]:
        """Paths of all files under prefix, relative to the container, sorted."""
        if self.account_name:
            from azure.core.exceptions import ResourceNotFoundError

            try:
                paths = self._file_system().get_paths(path=prefix, recursive=True)
                return sorted(p.name for p in paths if not p.is_directory)
            except ResourceNotFoundError:
                return []
        root = self._local_file(prefix)
        if not root.exists():
            return []
        return sorted(
            str(f.relative_to(self._local_root())).replace("\\", "/")
            for f in root.rglob("*") if f.is_file()
        )

    def read_table(self, zone: str, table: str) -> pd.DataFrame:
        table_obj = DeltaTable(self.table_uri(zone, table), storage_options=self._storage_options())
        return table_obj.to_pandas(engine="datafusion")
