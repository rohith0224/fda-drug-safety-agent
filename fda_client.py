"""
fda_client.py
=============
Pure FDA API wrapper — no MCP, no agent, no AI.
Just clean Python functions that call openFDA and return typed data.
Build and test this completely before touching anything else.
"""

import httpx
import os
from dataclasses import dataclass
from typing import Optional
from dotenv import load_dotenv
import asyncio

load_dotenv()

FDA_API_KEY = os.getenv("FDA_API_KEY")
BASE_URL = "https://api.fda.gov/drug/event.json"


# ─────────────────────────────────────────────
# STRUCTURED OUTPUT TYPES
# ─────────────────────────────────────────────

@dataclass
class ReactionCount:
    reaction: str
    count: int


@dataclass
class DrugSafetyProfile:
    drug_name: str
    total_reports: int
    serious_reports: int
    top_reactions: list[ReactionCount]
    serious_ratio: float
    data_source: str = "FDA FAERS (live)"


@dataclass
class AdverseEventReport:
    report_id: str
    receive_date: str
    serious: bool
    patient_age: Optional[str]
    patient_sex: Optional[str]
    reactions: list[str]
    suspect_drugs: list[str]


@dataclass
class DrugComparisonReport:
    drug_a: str
    drug_b: str
    drug_a_profile: DrugSafetyProfile
    drug_b_profile: DrugSafetyProfile
    shared_reactions: list[str]
    unique_to_a: list[str]
    unique_to_b: list[str]


@dataclass
class SafetySignal:
    drug_name: str
    reaction: str
    count: int
    signal_detected: bool
    reason: str
@dataclass
class PatientProfile:
    patient_id: str
    birth_date: Optional[str]
    sex: Optional[str]
    conditions: list[str]
    current_medications: list[str]
    allergies: list[str]


@dataclass
class PatientDrugRisk:
    patient_id: str
    drug_name: str
    patient_profile: PatientProfile
    drug_safety_profile: DrugSafetyProfile
    flagged_risks: list[str]
    risk_level: str
    reasoning: str
    data_sources: list[str]

# ─────────────────────────────────────────────
# API HELPER
# ─────────────────────────────────────────────

async def _call_fda(params: dict) -> dict:
    """
    Calls FDA API by building URL directly — bypasses httpx param
    encoding which corrupts the +AND+ syntax FDA requires.
    """
    api_key = FDA_API_KEY
    
    # Build URL parts manually
    parts = []
    for key, val in params.items():
        parts.append(f"{key}={val}")
    parts.append(f"api_key={api_key}")
    
    url = f"{BASE_URL}?{'&'.join(parts)}"

    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            response = await client.get(url)

            if response.status_code == 404:
                return {"error": "no_results", "message": "No reports found"}

            if response.status_code == 429:
                return {"error": "rate_limit", "message": "FDA API rate limit hit"}

            response.raise_for_status()
            return response.json()

        except httpx.TimeoutException:
            return {"error": "timeout", "message": "FDA API timed out"}
        except Exception as e:
            return {"error": "unknown", "message": str(e)}
# ─────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────

def _sex_label(code: str) -> str:
    return {"0": "Unknown", "1": "Male", "2": "Female"}.get(code, "Unknown")


def _format_date(date_str: str) -> str:
    if len(date_str) == 8:
        return f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}"
    return date_str


# ─────────────────────────────────────────────
# CORE FUNCTIONS
# ─────────────────────────────────────────────

async def get_drug_safety_profile(drug_name: str) -> DrugSafetyProfile:
    """
    Get complete safety profile for a drug.
    Pulls total reports, serious report count, and top 10 reactions.
    """
    search = f'patient.drug.medicinalproduct:"{drug_name.upper()}"'

    # Total reports
    total_data = await _call_fda({"search": search, "limit": 1})
    if "error" in total_data:
        return DrugSafetyProfile(
            drug_name=drug_name,
            total_reports=0,
            serious_reports=0,
            top_reactions=[],
            serious_ratio=0.0
        )

    total = total_data.get("meta", {}).get("results", {}).get("total", 0)

    # Serious reports — build raw search string to avoid encoding issues
    serious_data = await _call_fda({
        "search": f'patient.drug.medicinalproduct:"{drug_name.upper()}"+AND+serious:1',
        "limit": 1
    })
    serious = serious_data.get("meta", {}).get("results", {}).get("total", 0)
    # Top reactions
    reactions_data = await _call_fda({
        "search": search,
        "count": "patient.reaction.reactionmeddrapt.exact",
        "limit": 10
    })

    top_reactions = []
    if "results" in reactions_data:
        top_reactions = [
            ReactionCount(reaction=r["term"], count=r["count"])
            for r in reactions_data["results"]
        ]

    serious_ratio = round(serious / total, 3) if total > 0 else 0.0

    return DrugSafetyProfile(
        drug_name=drug_name.upper(),
        total_reports=total,
        serious_reports=serious,
        top_reactions=top_reactions,
        serious_ratio=serious_ratio
    )


async def get_recent_adverse_events(
    drug_name: str,
    limit: int = 5
) -> list[AdverseEventReport]:
    """
    Get most recent adverse event reports for a drug.
    """
    data = await _call_fda({
        "search": f'patient.drug.medicinalproduct:"{drug_name.upper()}"',
        "limit": limit,
        "sort": "receivedate:desc"
    })

    if "error" in data or "results" not in data:
        return []

    reports = []
    for r in data["results"]:
        patient = r.get("patient", {})

        reactions = [
            rxn.get("reactionmeddrapt", "Unknown")
            for rxn in patient.get("reaction", [])
        ]

        suspect_drugs = [
            drug.get("medicinalproduct", "Unknown")
            for drug in patient.get("drug", [])
            if drug.get("drugcharacterization") == "1"
        ]

        reports.append(AdverseEventReport(
            report_id=r.get("safetyreportid", "Unknown"),
            receive_date=_format_date(r.get("receivedate", "")),
            serious=r.get("serious") == "1",
            patient_age=patient.get("patientonsetage"),
            patient_sex=_sex_label(patient.get("patientsex", "0")),
            reactions=reactions,
            suspect_drugs=suspect_drugs
        ))

    return reports


async def compare_drugs(
    drug_a: str,
    drug_b: str
) -> DrugComparisonReport:
    """
    Compare safety profiles of two drugs.
    """
    profile_a = await get_drug_safety_profile(drug_a)
    profile_b = await get_drug_safety_profile(drug_b)

    reactions_a = {r.reaction for r in profile_a.top_reactions}
    reactions_b = {r.reaction for r in profile_b.top_reactions}

    return DrugComparisonReport(
        drug_a=drug_a.upper(),
        drug_b=drug_b.upper(),
        drug_a_profile=profile_a,
        drug_b_profile=profile_b,
        shared_reactions=sorted(reactions_a & reactions_b),
        unique_to_a=sorted(reactions_a - reactions_b),
        unique_to_b=sorted(reactions_b - reactions_a)
    )


async def detect_safety_signal(
    drug_name: str,
    reaction: str,
    threshold: int = 100
) -> SafetySignal:
    """
    Check if a reaction is being reported at concerning frequency.
    Simplified pharmacovigilance signal detection.
    """
    data = await _call_fda({
        "search": (
            f'patient.drug.medicinalproduct:"{drug_name.upper()}"'
            f'+AND+patient.reaction.reactionmeddrapt:"{reaction.upper()}"'
        ),
        "limit": 1
    })

    count = data.get("meta", {}).get("results", {}).get("total", 0)
    signal = count >= threshold

    return SafetySignal(
        drug_name=drug_name.upper(),
        reaction=reaction,
        count=count,
        signal_detected=signal,
        reason=(
            f"{count:,} reports found — exceeds threshold of {threshold}"
            if signal else
            f"{count:,} reports found — below threshold of {threshold}"
        )
    )
async def get_patient_profile(patient_id: str) -> PatientProfile:
    """
    Fetches patient clinical data from HAPI FHIR R4 public server.
    Pulls demographics, conditions, medications, and allergies.
    Uses synthetic patient data — no real PHI involved.
    """
    FHIR_BASE = "https://hapi.fhir.org/baseR4"
    headers = {"Accept": "application/fhir+json"}

    async with httpx.AsyncClient(timeout=30.0) as client:

        # Demographics
        patient_resp = await client.get(
            f"{FHIR_BASE}/Patient/{patient_id}",
            headers=headers
        )
        patient_data = patient_resp.json()
        birth_date = patient_data.get("birthDate", "Unknown")
        sex = patient_data.get("gender", "Unknown")

        # Conditions
        conditions_resp = await client.get(
            f"{FHIR_BASE}/Condition",
            params={"patient": patient_id, "_count": 50},
            headers=headers
        )
        conditions_data = conditions_resp.json()
        seen_conditions = set()
        conditions = []
        for entry in conditions_data.get("entry", []):
            resource = entry.get("resource", {})
            code = resource.get("code", {})
            text = code.get("text", "")
            if not text:
                codings = code.get("coding", [])
                text = codings[0].get("display", "") if codings else ""
            if text and text not in seen_conditions:
                seen_conditions.add(text)
                conditions.append(text)

        # Medications
        meds_resp = await client.get(
            f"{FHIR_BASE}/MedicationRequest",
            params={"patient": patient_id, "_count": 50},
            headers=headers
        )
        meds_data = meds_resp.json()
        seen_meds = set()
        medications = []
        for entry in meds_data.get("entry", []):
            resource = entry.get("resource", {})
            med = resource.get("medicationCodeableConcept", {})
            text = med.get("text", "")
            if not text:
                codings = med.get("coding", [])
                text = codings[0].get("display", "") if codings else ""
            if text and text not in seen_meds:
                seen_meds.add(text)
                medications.append(text)

        # Allergies
        allergies_resp = await client.get(
            f"{FHIR_BASE}/AllergyIntolerance",
            params={"patient": patient_id, "_count": 50},
            headers=headers
        )
        allergies_data = allergies_resp.json()
        allergies = []
        for entry in allergies_data.get("entry", []):
            resource = entry.get("resource", {})
            code = resource.get("code", {})
            text = code.get("text", "")
            if not text:
                codings = code.get("coding", [])
                text = codings[0].get("display", "") if codings else ""
            if text:
                allergies.append(text)

        return PatientProfile(
            patient_id=patient_id,
            birth_date=birth_date,
            sex=sex,
            conditions=conditions,
            current_medications=medications,
            allergies=allergies
        )


async def get_patient_drug_risk(
    patient_id: str,
    drug_name: str
) -> PatientDrugRisk:
    """
    Cross-references patient FHIR clinical profile with FDA adverse
    event data to assess personalized drug risk.

    Combines two data sources:
    - FHIR R4 (patient conditions, medications, allergies)
    - openFDA FAERS (population-level adverse event signals)

    This is what clinical decision support tools actually do —
    population safety data contextualized for individual patients.
    """

    # Fetch FHIR and FDA data in parallel — faster than sequential
    patient_profile, drug_profile = await asyncio.gather(
        get_patient_profile(patient_id),
        get_drug_safety_profile(drug_name)
    )

    # Condition → concerning FDA reaction mapping
    # Based on known clinical drug-disease interactions
    CONDITION_REACTION_MAP = {
        "diabetes": [
            "BLOOD GLUCOSE INCREASED",
            "HYPOGLYCAEMIA",
            "DIABETIC KETOACIDOSIS"
        ],
        "hypertension": [
            "BLOOD PRESSURE INCREASED",
            "HYPERTENSION",
            "HYPERTENSIVE CRISIS"
        ],
        "heart": [
            "CARDIAC FAILURE",
            "MYOCARDIAL INFARCTION",
            "ATRIAL FIBRILLATION",
            "CARDIAC ARREST"
        ],
        "atrial fibrillation": [
            "ATRIAL FIBRILLATION",
            "CARDIAC FAILURE",
            "TACHYCARDIA"
        ],
        "ischemic": [
            "MYOCARDIAL INFARCTION",
            "CARDIAC FAILURE",
            "CARDIAC ARREST"
        ],
        "chest pain": [
            "MYOCARDIAL INFARCTION",
            "CARDIAC FAILURE",
            "ANGINA PECTORIS"
        ],
        "asthma": [
            "DYSPNOEA",
            "BRONCHOSPASM",
            "WHEEZING"
        ],
        "kidney": [
            "RENAL FAILURE",
            "CREATININE INCREASED"
        ],
        "liver": [
            "HEPATIC FAILURE",
            "ALANINE AMINOTRANSFERASE INCREASED"
        ],
        "gastric": [
            "GASTROINTESTINAL HAEMORRHAGE",
            "PEPTIC ULCER",
            "IMPAIRED GASTRIC EMPTYING"
        ]
    }

    top_reaction_names = {
        r.reaction.upper()
        for r in drug_profile.top_reactions
    }

    flagged_risks = []
    for condition in patient_profile.conditions:
        condition_lower = condition.lower()
        for keyword, reactions in CONDITION_REACTION_MAP.items():
            if keyword in condition_lower:
                matching = [
                    r for r in reactions
                    if r in top_reaction_names
                ]
                if matching:
                    flagged_risks.append(
                        f"{condition} + {drug_name.upper()}: "
                        f"monitor for {', '.join(matching)}"
                    )

    # Deduplicate flags
    flagged_risks = list(dict.fromkeys(flagged_risks))

    # Risk level
    if len(flagged_risks) >= 3:
        risk_level = "HIGH"
    elif len(flagged_risks) >= 1:
        risk_level = "MODERATE"
    else:
        risk_level = "LOW"

    reasoning = (
        f"Patient {patient_id} has {len(patient_profile.conditions)} "
        f"active conditions and {len(patient_profile.current_medications)} "
        f"current medications. Cross-referencing against "
        f"{drug_name.upper()} FDA adverse event profile "
        f"({drug_profile.total_reports:,} total reports) identified "
        f"{len(flagged_risks)} condition-reaction overlap(s)."
    )

    return PatientDrugRisk(
        patient_id=patient_id,
        drug_name=drug_name.upper(),
        patient_profile=patient_profile,
        drug_safety_profile=drug_profile,
        flagged_risks=flagged_risks,
        risk_level=risk_level,
        reasoning=reasoning,
        data_sources=["FHIR R4 (HAPI public server)", "FDA FAERS (live)"]
    )