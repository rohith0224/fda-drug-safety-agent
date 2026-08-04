# FDA Drug Safety Intelligence Agent

A production-grade AI agent that answers drug safety questions using 
live FDA adverse event data (FAERS) — no manual database queries needed.

## What it does

Ask Claude Desktop natural language questions about drug safety:

- "What are the top adverse events reported for Ozempic?"
- "Compare the safety profiles of Ozempic and Wegovy"
- "Is there a safety signal for impaired gastric emptying in Ozempic?"
- "Show me recent adverse event reports for aspirin"

Claude calls your MCP tools, fetches real FDA data, and answers 
grounded in live FAERS reports — not training memory.

## Architecture
Claude Desktop (MCP Client)
↓ stdio (local) / HTTP SSE (cloud)
MCP Server (mcp_server.py)
↓
Four FDA Tools
↓
openFDA Live API (57,000+ real adverse event reports)
↓
Groq/Llama LLM-as-Judge Evaluator
↓
Scored, verified response

## Tech Stack

- **MCP 1.28.1** — Model Context Protocol for tool exposure
- **FastAPI + uvicorn** — HTTP server for Cloud Run deployment
- **openFDA REST API** — live FDA FAERS adverse event data
- **Groq (Llama 3.3 70B)** — LLM-as-Judge evaluator
- **Docker (linux/amd64)** — containerization
- **GCP Cloud Run** — serverless deployment (always-free tier)

## Four MCP Tools

| Tool | What it does |
|------|-------------|
| `get_drug_safety_profile` | Total reports, serious ratio, top 10 reactions |
| `get_recent_adverse_events` | Most recent individual reports with patient data |
| `compare_drugs` | Side-by-side safety profile comparison |
| `detect_safety_signal` | Flags reactions above reporting threshold |

## LLM-as-Judge Evaluation

After Claude answers using your tools, Groq independently scores:

- **Accuracy** (40%) — do numbers match FDA data exactly?
- **Completeness** (30%) — did it answer the full question?
- **Attribution** (20%) — did it credit FDA/FAERS correctly?
- **Hallucination** (10%) — did it invent any drug facts?

Using two different models (Claude + Groq/Llama) gives genuinely 
independent evaluation — same model judging itself creates bias.

## Key Technical Decisions

**Why URL string building instead of httpx params dict?**
httpx URL-encodes `+` as `%2B` which corrupts FDA's `+AND+` query 
syntax. Building URL strings manually bypasses this encoding, matching 
what the browser sends exactly.

**Why drugcharacterization filtering?**
FAERS reports list drugs as either primary suspect (code 1) or 
concomitant/incidental (code 2). Filtering to code 1 only isolates 
reports where the drug was actually suspected — without this, you get 
noise from drugs that happened to be taken alongside the suspect drug.

**Why dual stdio/HTTP transport?**
Claude Desktop requires stdio (spawns subprocess via config). 
Cloud Run requires HTTP (listens on PORT). One codebase handles both 
via `MCP_MODE` environment variable — no separate codebases to maintain.

**Why Groq for evaluation instead of Claude?**
Using the same model to judge its own outputs creates confirmation bias. 
Groq runs Llama 3.3 70B — a different model from a different company 
with different training data — giving genuinely independent scoring.

## Production Deployment

Live on GCP Cloud Run:

https://fda-agent-584772224020.us-central1.run.app/health


Scales to zero when idle — zero cost when not in use.

## Local Setup

```bash
# Clone
git clone https://github.com/rohith0224/fda-drug-safety-agent.git
cd fda-drug-safety-agent

# Environment
conda create -n fda_agent python=3.11 -y
conda activate fda_agent
pip install -r requirements.txt

# API keys
cp .env.example .env
# Add your FDA_API_KEY and GROQ_API_KEY

# Run locally (stdio mode for Claude Desktop)
python mcp_server.py

# Run in HTTP mode
MCP_MODE=http python mcp_server.py
```

## Claude Desktop Config

```json
{
  "mcpServers": {
    "fda-drug-safety": {
      "command": "/opt/anaconda3/envs/fda_agent/bin/python",
      "args": ["/absolute/path/to/fda_agent/mcp_server.py"],
      "cwd": "/absolute/path/to/fda_agent",
      "env": {
        "MCP_MODE": "stdio",
        "FDA_API_KEY": "your_key",
        "GROQ_API_KEY": "your_key"
      }
    }
  }
}
```

## Bugs Fixed During Development

| Bug | Cause | Fix |
|-----|-------|-----|
| Serious reports showing 0 | httpx encodes `+AND+` as `%2B` | Build URL strings manually |
| MCP 2.0.0 incompatibility | Docker pulled latest MCP breaking changes | Pin `mcp==1.28.1` in requirements |
| Cloud Run startup failure | stdio transport incompatible with HTTP | Dual mode via `MCP_MODE` env var |

## Honest Limitations

- FAERS is voluntary reporting — no denominator, can't calculate incidence rates
- Report counts are biased by media attention (high Ozempic coverage = high reports)
- Signal detection uses count-based thresholds, not statistical PRR/ROR methods
- Not a substitute for a trained pharmacovigilance analyst

## Data Source

All data from [openFDA](https://open.fda.gov/) — public FDA data, 
updated quarterly, no PII, legally clean for personal projects.