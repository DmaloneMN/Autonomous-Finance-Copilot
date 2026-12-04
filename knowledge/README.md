# Finance knowledge base

The markdown files in this folder are loaded into the Azure AI Search index
`finance-knowledge`, together with `samples/datasets/vendor_master.csv` and
`samples/datasets/finance_transactions.csv`. The agents retrieve the most relevant
passages for each question and ground their answers in them.

**The policies here are fictional samples.** Replace them with your organisation's real
policies before relying on the agents' answers.

## Format

- One file per policy or procedure.
- Optional first line `<!-- category: policy -->` or `<!-- category: procedure -->`
  (default `policy`).
- A `# Title` heading, then one `## Section` per topic. Each section becomes one search
  document, so keep sections focused (a few short paragraphs or a list).

This README is skipped by the loader.

## Reload after editing

```bash
python -m src.knowledge.loader --endpoint https://<search-service>.search.windows.net
```

Add `--dry-run` to list the documents without contacting Azure.
