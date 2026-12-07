# Autonomous Finance Copilot

## Enterprise Multi\-Agent Finance Platform for Microsoft Fabric and Azure AI Foundry

Autonomous Finance Copilot is an enterprise\-grade AI platform that combines Microsoft Fabric, Azure AI Foundry, Azure OpenAI, Azure AI Search, and Delta Lake architecture to automate financial analysis, forecasting, anomaly detection, and executive reporting.

Built using a Foundry\-first multi\-agent architecture, the platform enables finance organizations to transform raw operational data into executive\-ready insights through autonomous agent collaboration and governed data products.

---

## Business Challenge

Finance teams spend significant time collecting, reconciling, analyzing, and summarizing data before meaningful decisions can be made.

Common challenges include:

- Budget vs. actual variance analysis
- Financial forecasting and planning
- Vendor spend optimization
- Cost anomaly detection
- Executive reporting
- Manual month\-end review processes
- Data silos across ERP, procurement, and finance systems

Autonomous Finance Copilot addresses these challenges through a scalable AI and data platform architecture built on Microsoft technologies.

---

## Solution Overview

The platform combines:

### Data Platform

- Microsoft Fabric Lakehouse
- Delta Lake storage
- Bronze / Silver / Gold Medallion Architecture
- Data Engineering Pipelines
- Semantic Models
- Enterprise Data Products

### AI Platform

- Azure AI Foundry Agent Service
- Azure OpenAI
- Azure AI Search
- Retrieval\-Augmented Generation (RAG)
- Agent Evaluation Framework

### Application Platform

- FastAPI
- REST APIs
- Docker Containers
- Enterprise Integration Services

### Finance Intelligence Layer

- Variance Analysis
- Budget Monitoring
- Forecasting
- Vendor Optimization
- Anomaly Detection
- Executive Summaries

---

## Reference Architecture

┌───────────────────────────────────────────┐

│            Source Systems                 │

├───────────────────────────────────────────┤

│ ERP │ AP │ AR │ Procurement │ CSV │ APIs │

└───────────────────────────────────────────┘

                    │

                    ▼

         ┌──────────────────┐

         │ Bronze Layer      │

         │ Raw Delta Tables  │

         └──────────────────┘

                    │

                    ▼

         ┌──────────────────┐

         │ Silver Layer      │

         │ Cleansed Data     │

         └──────────────────┘

                    │

                    ▼

         ┌──────────────────┐

         │ Gold Layer        │

         │ Business Metrics  │

         └──────────────────┘

                    │

                    ▼

      ┌──────────────────────────┐

      │ Finance Data Products     │

      └──────────────────────────┘

                    │

                    ▼

      ┌──────────────────────────┐

      │ Azure AI Search / RAG     │

      └──────────────────────────┘

                    │

                    ▼

      ┌──────────────────────────┐

      │ Foundry Agent Service     │

      └──────────────────────────┘

                    │

                    ▼

┌───────────────────────────────────────────┐

│         Finance Multi\-Agent System        │

├───────────────────────────────────────────┤

│ Orchestrator Agent                        │

│ Variance Analysis Agent                   │

│ Forecast Agent                            │

│ Budget Agent                              │

│ Vendor Analysis Agent                     │

│ Anomaly Detection Agent                   │

│ Executive Summary Agent                   │

└───────────────────────────────────────────┘

                    │

                    ▼

      Executive Finance Insights

---

## Multi\-Agent Architecture

### Orchestrator Agent

Coordinates workflow execution, routes requests, manages agent collaboration, and consolidates responses.

### Variance Analysis Agent

Identifies budget versus actual deviations and provides explanations for material differences.

### Budget Agent

Evaluates budget utilization and spending trends across business units.

### Forecast Agent

Generates financial forecasts using historical and operational data.

### Vendor Analysis Agent

Detects vendor concentration risks, spending patterns, and optimization opportunities.

### Anomaly Detection Agent

Identifies abnormal financial events, unusual spending activity, and emerging risks.

### Executive Summary Agent

Transforms analytical outputs into CFO\-ready business narratives and recommendations.

---

## End\-to\-End Finance Workflow

### Example Scenario

Monthly Financial Review

#### Input Sources

- General Ledger
- Budget Files
- Vendor Spend Data
- Procurement Systems
- ERP Transactions

#### Processing

1. Data ingested into Bronze layer
2. Data standardized in Silver layer
3. Business KPIs generated in Gold layer
4. Azure AI Search indexes finance knowledge
5. Finance agents execute analysis
6. Executive Summary Agent produces final report

#### Output

- Variance explanations
- Forecast predictions
- Vendor optimization recommendations
- Risk alerts
- Executive summary report

---

## Technology Stack

| Layer | Technology |
| --- | --- |
| AI Agents | Azure AI Foundry Agent Service |
| LLMs | Azure OpenAI |
| Retrieval | Azure AI Search |
| Data Platform | Microsoft Fabric |
| Storage | OneLake |
| Data Architecture | Delta Lake |
| Processing | Spark |
| APIs | FastAPI |
| Containerization | Docker |
| Governance | Purview / Fabric Governance |
| Reporting | Power BI |

---

## Key Features

✅ Foundry\-First Multi\-Agent Architecture

✅ Microsoft Fabric Lakehouse Integration

✅ Delta Medallion Architecture

✅ Azure OpenAI Integration

✅ Azure AI Search RAG Capabilities

✅ Finance Domain Intelligence

✅ Agent Evaluation Framework

✅ Containerized Deployment

✅ Enterprise API Layer

✅ Extensible Agent Framework

---

## Target Personas

### CFO

Receive executive\-level financial insights and strategic recommendations.

### FP&A Teams

Automate forecasting, variance analysis, and planning processes.

### Procurement Organizations

Monitor vendor performance, spending trends, and sourcing opportunities.

### Finance Operations

Detect anomalies and improve operational efficiency.

### Data & AI Teams

Deploy a reusable enterprise architecture pattern for intelligent finance applications.

---

## Architecture

![Autonomous Finance Copilot architecture](docs/architecture.svg)

A signed-in user asks a question in the close review console. The orchestrator pulls the
relevant policies from Azure AI Search and the period's figures from the ADLS Gen2 lakehouse,
five specialist agents on Microsoft Foundry analyze them in parallel, and an executive agent
synthesizes their findings. A final check verifies every figure against the data and every
citation against the policies, and reports the token cost. The app reaches every service with
its managed identity, so there are no keys or connection strings.

---

## Getting Started

### Run locally

```bash
cp .env.example .env    # set FOUNDRY_PROJECT_ENDPOINT and FOUNDRY_AGENT_MODEL
make install            # install the app and dev tools
az login                # local sign-in for Microsoft Foundry
make run-dev            # API docs at http://localhost:8000/docs
```

Run `make lint` and `make test` before pushing; CI runs the same checks.

### Deploy to Azure

Every push to `main` runs CI, then builds the image in Azure Container Registry and deploys
to **dev** on Azure Container Apps. Staging and prod are deployed manually from the Actions tab,
and prod waits for approval. The app uses a
managed identity for Foundry, Key Vault and the registry, and GitHub Actions signs in to Azure
with OIDC, so no passwords are stored in GitHub.

One-time setup (resource groups, registry, Foundry project, GitHub environments and
variables) is covered step by step in **[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)**.

| Path | Purpose |
|---|---|
| `Dockerfile`, `docker-compose.yml` | Container image and local stack (API, Prometheus, Grafana) |
| `infra/bicep/main.bicep` | Azure resources for one environment |
| `infra/bicep/modules/` | Role assignments on the shared registry and Foundry resource |
| `docs/DEPLOYMENT.md` | Full setup and deploy guide, including Entra sign-in |
| `infra/bicep/parameters/` | Per-environment settings (`dev`, `staging`, `prod`) |
| `.github/workflows/ci.yml` | Lint, type-check, Bicep validation, tests |
| `.github/workflows/deploy.yml` | Build and deploy pipeline |
| `AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md` | Project guidance for AI coding assistants |
| `.github/skills/` | Assistant skills: `deploy-dev`, `debug-failed-deploy`, `add-finance-agent` |
| `.mcp.json` | MCP servers for assistants: Azure MCP Server and Microsoft Learn |

---

## Roadmap

### Current

- Multi\-agent orchestration framework
- Fabric integration scaffolding
- Azure AI Search integration
- FastAPI services
- Evaluation framework

### Next Release

- Semantic model integration
- Power BI embedded analytics
- Copilot Studio integration
- Agent memory and context management
- Real\-time financial monitoring
- Multi\-domain business intelligence agents

---

## Why This Project Matters

Autonomous Finance Copilot demonstrates how enterprise organizations can combine governed data platforms, AI agents, and business intelligence to create autonomous finance operations.

Rather than building another chatbot, this project showcases a practical enterprise architecture pattern that integrates Microsoft Fabric, Azure AI Foundry, Azure OpenAI, and Azure AI Search into a scalable business solution capable of supporting real\-world CFO, FP&A, procurement, and finance operations teams.

---

## Author

Enterprise Data & AI Architect

Specializing in Microsoft Fabric, Azure AI Foundry, Data Platforms, RAG Architectures, and Enterprise AI Solutions.

