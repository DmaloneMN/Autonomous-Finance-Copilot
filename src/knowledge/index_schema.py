"""Definition of the finance knowledge index in Azure AI Search."""
from __future__ import annotations

from azure.search.documents.indexes.models import (
    SearchableField,
    SearchFieldDataType,
    SearchIndex,
    SimpleField,
)


def build_index(name: str) -> SearchIndex:
    """Keyword-searchable index of policies, procedures and reference data.

    Fields:
      id        unique key (letters, digits, '-', '_', '=' only)
      title     short heading, searchable and boosted by the default ranker
      content   the passage text agents read
      category  policy | procedure | vendor | transaction (filterable)
      source    file the passage came from (filterable)
      tags      free-form labels such as vendor or cost-center names
    """
    return SearchIndex(
        name=name,
        fields=[
            SimpleField(name="id", type=SearchFieldDataType.String, key=True),
            SearchableField(name="title", type=SearchFieldDataType.String),
            SearchableField(
                name="content", type=SearchFieldDataType.String, analyzer_name="en.microsoft"
            ),
            SimpleField(
                name="category", type=SearchFieldDataType.String, filterable=True, facetable=True
            ),
            SimpleField(name="source", type=SearchFieldDataType.String, filterable=True),
            SearchableField(
                name="tags",
                collection=True,
                type=SearchFieldDataType.String,
                filterable=True,
                facetable=True,
            ),
        ],
    )
