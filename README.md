# FDA Drug Safety Intelligence Agent

An MCP server that answers drug safety questions using live FDA 
adverse event data and FHIR R4 patient profiles — no manual 
database queries needed.

## What it does

Ask Claude Desktop natural language questions about drug safety:

- "What are the top adverse events reported for Ozempic?"
- "Compare the safety profiles of Ozempic and Wegovy"
- "Is there a safety signal for impaired gastric emptying in Ozempic?"
- "Show me recent adverse event reports for aspirin"
- "Assess Ozempic risk for FHIR patient 137202485"

Claude calls your MCP tools, fetches real FDA + FHIR data, 
and answers grounded in live data — not training memory.

## Architecture
Claude Desktop (MCP Client)
↓ stdio (local) / HTTP SSE (cloud)
MCP Server (mcp_server.py)
↓
Five MCP Tools
↓ ↓
openFDA Live API FHIR R4 Public Server
(population data) (patient clinical data)
↓ ↓
Groq/Llama LLM-as-Judge Evaluator
↓
Scored, verified response
## Five MCP Tools

| Tool | Data Source | What it does |
|------|-------------|-------------|
| `get_drug_safety_profile` | openFDA FAERS | Total reports, serious ratio, top 10 reactions |
| `get_recent_adverse_events` | openFDA FAERS | Most recent individual reports with patient data |
| `compare_drugs` | openFDA FAERS | Side-by-side safety profile comparison |
| `detect_safety_signal` | openFDA FAERS | Flags reactions above reporting threshold |
| `get_patient_drug_risk` | FHIR R4 + openFDA | Personalized risk assessment for specific patient |

## FHIR Integration

The `get_patient_drug_risk` tool combines two live data sources:

**FHIR R4 (patient level)** — fetches in parallel using asyncio.gather:
- `Patient` — demographics (age, sex)
- `Condition` — active diagnoses
- `MedicationRequest` — current medications
- `AllergyIntolerance` — known allergies

**openFDA FAERS (population level)** — drug adverse event profile

Cross-references patient conditions against FDA safety signals
using condition-reaction mapping grounded in clinical pharmacology.

Example — patient 137202485 has:
- Type 2 diabetes
- Essential hypertension
- Ischemic heart disease
- Atrial fibrillation
- Chest pain

Ask: "Assess Ozempic risk for patient 137202485"
Result: MODERATE risk — flags blood glucose monitoring,
cardiovascular parameter tracking, and baseline EKG
recommendation given AFib history.

## Tech Stack

- **MCP 1.28.1** — Model Context Protocol for tool exposure
- **FastAPI + uvicorn** — HTTP server for Cloud Run deployment
- **openFDA REST API** — live FDA FAERS adverse event data
- **FHIR R4 (HAPI public server)** — synthetic patient clinical data
- **Groq (Llama 3.3 70B)** — LLM-as-Judge evaluator
- **Docker (linux/amd64)** — containerization
- **GCP Cloud Run** — serverless deployment (always-free tier)

## LLM-as-Judge Evaluation

After Claude answers using your tools, Groq independently scores:

- **Accuracy** (40%) — do numbers match FDA data exactly?
- **Completeness** (30%) — did it answer the full question?
- **Attribution** (20%) — did it credit FDA/FAERS correctly?
- **Hallucination** (10%) — did it invent any drug facts?

Using two different models (Claude + Groq/Llama) gives genuinely
independent evaluation — same model judging itself creates bias.

Test result on Ozempic query:
- Accuracy: 100%
- Hallucination: None detected
- Completeness: 60% (partial list)
- Overall: 88% — Passed

## Key Technical Decisions

**Why URL string building instead of httpx params dict?**
httpx URL-encodes `+` as `%2B` which corrupts FDA's `+AND+` query
syntax. Building URL strings manually bypasses this encoding,
matching what the browser sends exactly. Silent failure — returned
zero results with no error message.

**Why drugcharacterization filtering?**
FAERS reports list drugs as either primary suspect (code 1) or
concomitant/incidental (code 2). Filtering to code 1 only isolates
reports where the drug was actually suspected — without this, you
get noise from drugs that happened to be taken alongside the
suspect drug.

**Why asyncio.gather for FHIR calls?**
The FHIR patient risk tool makes 4 API calls (Patient, Condition,
MedicationRequest, AllergyIntolerance) plus 1 FDA call — 5 total.
Running them sequentially would take 5x longer. asyncio.gather
runs FHIR and FDA calls in parallel, cutting latency significantly.

**Why dual stdio/HTTP transport?**
Claude Desktop requires stdio (spawns subprocess via config).
Cloud Run requires HTTP (listens on PORT). One codebase handles
both via `MCP_MODE` environment variable — no separate codebases.

**Why Groq for evaluation instead of Claude?**
Using the same model to judge its own outputs creates confirmation
bias. Groq runs Llama 3.3 70B — a different model from a different
company with different training data — giving genuinely independent
scoring.

## Honest Limitations

- FAERS is voluntary reporting — no denominator, can't calculate
  incidence rates
- Report counts are biased by media attention
- Signal detection uses count-based thresholds, not statistical
  PRR/ROR methods used in real pharmacovigilance systems
- FHIR data uses HAPI public test server with synthetic patients —
  not real patient data
- Not a substitute for a trained pharmacovigilance analyst or
  prescribing clinician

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

## Docker

```bash
# Build for linux/amd64
docker buildx build --platform linux/amd64 \
  -t gcr.io/your-project/fda-agent --push .

# Run locally
docker run --rm -p 8080:8080 \
  -e MCP_MODE=http \
  -e FDA_API_KEY=your_key \
  -e GROQ_API_KEY=your_key \
  fda-agent
```

## Bugs Fixed During Development

| Bug | Cause | Fix |
|-----|-------|-----|
| Serious reports showing 0 | httpx encodes `+AND+` as `%2B` | Build URL strings manually |
| MCP 2.0.0 incompatibility | Docker pulled latest MCP | Pin `mcp==1.28.1` |
| Cloud Run startup failure | stdio incompatible with HTTP | Dual mode via `MCP_MODE` |
| Zero FHIR results | Some test patients have no conditions | Search Condition endpoint first to find patients with data |

## Data Sources

- [openFDA](https://open.fda.gov/) — public FDA data, updated quarterly
- [HAPI FHIR](https://hapi.fhir.org/) — public FHIR R4 test server,
  synthetic patients, no PHI
