"""
mcp_server.py — FDA Drug Safety Intelligence Agent
====================================================
HTTP/SSE MCP server — designed for Cloud Run from day one.
Exposes five FDA tools Claude can call mid-conversation.
Listens on PORT env var (default 8080) for GCP compatibility.
"""

import asyncio
import os
import sys
import json

import uvicorn
from fastapi import FastAPI, Request
from mcp.server import Server
from mcp.server.sse import SseServerTransport
from mcp import types

from fda_client import (
    get_drug_safety_profile,
    get_recent_adverse_events,
    compare_drugs,
    detect_safety_signal,
    get_patient_drug_risk
)

# ─────────────────────────────────────────────
# MCP SERVER
# ─────────────────────────────────────────────
mcp = Server("fda-drug-safety")


@mcp.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="get_drug_safety_profile",
            description=(
                "Get complete safety profile for a drug from live FDA FAERS data. "
                "Returns total adverse event reports, serious report count, "
                "serious ratio, and top 10 most reported reactions. "
                "Use when asked about a drug's safety, side effects, or adverse events."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "drug_name": {
                        "type": "string",
                        "description": "Brand or generic drug name e.g. ozempic, semaglutide, aspirin"
                    }
                },
                "required": ["drug_name"]
            }
        ),
        types.Tool(
            name="get_recent_adverse_events",
            description=(
                "Get the most recent individual adverse event reports for a drug "
                "from live FDA FAERS data. Returns structured reports with patient "
                "demographics, reactions, and suspect drugs. "
                "Use when asked about recent reports or specific cases."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "drug_name": {
                        "type": "string",
                        "description": "Brand or generic drug name"
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Number of reports to return, default 5 max 10",
                        "default": 5
                    }
                },
                "required": ["drug_name"]
            }
        ),
        types.Tool(
            name="compare_drugs",
            description=(
                "Compare safety profiles of two drugs side by side using live FDA data. "
                "Shows total reports, serious reports, shared reactions, and reactions "
                "unique to each drug. "
                "Use when asked to compare two drugs or find differences in safety profiles."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "drug_a": {
                        "type": "string",
                        "description": "First drug name"
                    },
                    "drug_b": {
                        "type": "string",
                        "description": "Second drug name"
                    }
                },
                "required": ["drug_a", "drug_b"]
            }
        ),
        types.Tool(
            name="detect_safety_signal",
            description=(
                "Check if a specific reaction is being reported at concerning "
                "frequency for a drug using live FDA data. Signal detected when "
                "report count exceeds threshold. "
                "Use when asked about safety signals, concerning reactions, or "
                "whether a specific side effect is significant."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "drug_name": {
                        "type": "string",
                        "description": "Drug name to check"
                    },
                    "reaction": {
                        "type": "string",
                        "description": "Reaction term to check e.g. nausea, cardiac arrest"
                    },
                    "threshold": {
                        "type": "integer",
                        "description": "Minimum report count to flag as signal, default 100",
                        "default": 100
                    }
                },
                "required": ["drug_name", "reaction"]
            }
        ),
        types.Tool(
            name="get_patient_drug_risk",
            description=(
                "Assess personalized drug risk for a specific patient by combining "
                "their clinical profile from FHIR R4 (conditions, medications, "
                "allergies) with live FDA adverse event data. "
                "Returns risk level (LOW/MODERATE/HIGH), flagged condition-reaction "
                "overlaps, and reasoning grounded in both data sources. "
                "Use when asked about a specific patient's risk for a drug, "
                "whether a drug is appropriate given a patient's conditions, "
                "or for personalized drug safety assessment."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "patient_id": {
                        "type": "string",
                        "description": "FHIR patient ID e.g. 137202485"
                    },
                    "drug_name": {
                        "type": "string",
                        "description": "Drug name to assess risk for e.g. ozempic, ibuprofen"
                    }
                },
                "required": ["patient_id", "drug_name"]
            }
        )
    ]


@mcp.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    try:
        if name == "get_drug_safety_profile":
            result = await get_drug_safety_profile(arguments["drug_name"])
            output = {
                "drug": result.drug_name,
                "total_reports": result.total_reports,
                "serious_reports": result.serious_reports,
                "serious_ratio": f"{result.serious_ratio:.1%}",
                "top_reactions": [
                    {"reaction": r.reaction, "count": r.count}
                    for r in result.top_reactions
                ],
                "data_source": result.data_source
            }

        elif name == "get_recent_adverse_events":
            limit = min(arguments.get("limit", 5), 10)
            results = await get_recent_adverse_events(
                arguments["drug_name"],
                limit=limit
            )
            output = {
                "drug": arguments["drug_name"].upper(),
                "reports": [
                    {
                        "report_id": r.report_id,
                        "date": r.receive_date,
                        "serious": r.serious,
                        "patient_age": r.patient_age,
                        "patient_sex": r.patient_sex,
                        "reactions": r.reactions[:5],
                        "suspect_drugs": r.suspect_drugs
                    }
                    for r in results
                ]
            }

        elif name == "compare_drugs":
            result = await compare_drugs(
                arguments["drug_a"],
                arguments["drug_b"]
            )
            output = {
                "drug_a": {
                    "name": result.drug_a,
                    "total_reports": result.drug_a_profile.total_reports,
                    "serious_reports": result.drug_a_profile.serious_reports,
                    "top_reactions": [
                        r.reaction for r in result.drug_a_profile.top_reactions
                    ]
                },
                "drug_b": {
                    "name": result.drug_b,
                    "total_reports": result.drug_b_profile.total_reports,
                    "serious_reports": result.drug_b_profile.serious_reports,
                    "top_reactions": [
                        r.reaction for r in result.drug_b_profile.top_reactions
                    ]
                },
                "shared_reactions": result.shared_reactions,
                "unique_to_a": result.unique_to_a,
                "unique_to_b": result.unique_to_b
            }

        elif name == "detect_safety_signal":
            result = await detect_safety_signal(
                arguments["drug_name"],
                arguments["reaction"],
                threshold=arguments.get("threshold", 100)
            )
            output = {
                "drug": result.drug_name,
                "reaction": result.reaction,
                "report_count": result.count,
                "signal_detected": result.signal_detected,
                "reason": result.reason
            }

        elif name == "get_patient_drug_risk":
            result = await get_patient_drug_risk(
                arguments["patient_id"],
                arguments["drug_name"]
            )
            output = {
                "patient_id": result.patient_id,
                "drug": result.drug_name,
                "risk_level": result.risk_level,
                "patient_conditions": result.patient_profile.conditions,
                "current_medications": result.patient_profile.current_medications,
                "allergies": result.patient_profile.allergies,
                "flagged_risks": result.flagged_risks,
                "reasoning": result.reasoning,
                "fda_total_reports": result.drug_safety_profile.total_reports,
                "fda_serious_ratio": f"{result.drug_safety_profile.serious_ratio:.1%}",
                "data_sources": result.data_sources
            }

        else:
            output = {"error": f"Unknown tool: {name}"}

        return [types.TextContent(
            type="text",
            text=json.dumps(output, indent=2)
        )]

    except Exception as e:
        return [types.TextContent(
            type="text",
            text=json.dumps({"error": str(e)})
        )]


# ─────────────────────────────────────────────
# FASTAPI + SSE TRANSPORT
# ─────────────────────────────────────────────
sse = SseServerTransport("/messages/")
app = FastAPI(title="FDA Drug Safety MCP Server")


@app.get("/sse")
async def sse_endpoint(request: Request):
    async with sse.connect_sse(
        request.scope,
        request.receive,
        request._send
    ) as streams:
        await mcp.run(
            streams[0],
            streams[1],
            mcp.create_initialization_options()
        )


@app.post("/messages/")
async def handle_messages(request: Request):
    await sse.handle_post_message(
        request.scope,
        request.receive,
        request._send
    )


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "service": "FDA Drug Safety MCP Server",
        "tools": [
            "get_drug_safety_profile",
            "get_recent_adverse_events",
            "compare_drugs",
            "detect_safety_signal",
            "get_patient_drug_risk"
        ]
    }


# ─────────────────────────────────────────────
# RUN
# ─────────────────────────────────────────────
if __name__ == "__main__":
    mode = os.getenv("MCP_MODE", "stdio")

    if mode == "http":
        port = int(os.getenv("PORT", 8080))
        sys.stderr.write(f"Starting in HTTP mode on port {port}\n")
        uvicorn.run(app, host="0.0.0.0", port=port)
    else:
        sys.stderr.write("Starting in stdio mode for Claude Desktop\n")
        from mcp.server.stdio import stdio_server

        async def run_stdio():
            async with stdio_server() as (read_stream, write_stream):
                await mcp.run(
                    read_stream,
                    write_stream,
                    mcp.create_initialization_options()
                )

        asyncio.run(run_stdio())