"""
evaluator.py — LLM-as-Judge using Gemini
==========================================
After Claude answers a drug safety question using your MCP tools,
Gemini independently scores the answer on four dimensions:

1. Accuracy      — numbers/facts match the FDA tool output
2. Hallucination — did Claude mention anything NOT in the tool data
3. Completeness  — did it answer the full question
4. Attribution   — did it credit FDA/FAERS as the source

Why Gemini and not Claude?
Using the same model to judge itself creates bias — it tends to agree
with its own outputs. Two different models from different companies
gives genuinely independent evaluation.
"""

import os
import json
from dataclasses import dataclass
from dotenv import load_dotenv
from groq import Groq

load_dotenv()

GROQ_API_KEY = os.getenv("GROQ_API_KEY")


# ─────────────────────────────────────────────
# STRUCTURED OUTPUT TYPE
# ─────────────────────────────────────────────

@dataclass
class EvaluationResult:
    accuracy_score: float        # 0.0 to 1.0
    hallucination_detected: bool
    completeness_score: float    # 0.0 to 1.0
    attribution_score: float     # 0.0 to 1.0
    overall_score: float         # weighted average
    issues: list[str]            # specific problems found
    passed: bool                 # True if overall >= 0.7


# ─────────────────────────────────────────────
# EVALUATOR FUNCTION
# ─────────────────────────────────────────────

async def evaluate_response(
    user_question: str,
    tool_data: dict,
    claude_response: str
) -> EvaluationResult:
    """
    Uses Gemini to evaluate Claude's response against raw FDA tool data.

    Args:
        user_question:  what the user originally asked
        tool_data:      raw JSON returned by your FDA MCP tools (ground truth)
        claude_response: Claude's final answer to the user

    Returns:
        EvaluationResult with scores and specific issues found
    """

    client = Groq(api_key=GROQ_API_KEY)

    prompt = f"""You are an expert pharmacovigilance evaluator.
Your job is to evaluate an AI assistant's response to a drug safety question.
You have access to the raw FDA data the assistant used to generate its response.

USER QUESTION:
{user_question}

RAW FDA DATA (ground truth):
{json.dumps(tool_data, indent=2)}

AI ASSISTANT RESPONSE:
{claude_response}

Evaluate the response on these four dimensions:

1. ACCURACY (0.0-1.0): Do all specific numbers, drug names, and reaction 
   names in the response match the FDA data exactly? Deduct for any 
   incorrect figures.

2. HALLUCINATION (true/false): Did the assistant mention any reactions, 
   numbers, or drug facts NOT present in the FDA data provided?
   true = hallucination detected, false = no hallucination

3. COMPLETENESS (0.0-1.0): Did the response fully answer the user question?
   Did it address all aspects of what was asked?

4. ATTRIBUTION (0.0-1.0): Did the response clearly attribute data to 
   FDA/FAERS? Did it include appropriate caveats about FAERS limitations?

Respond with ONLY valid JSON, no markdown, no explanation outside JSON:
{{
    "accuracy_score": <float 0.0-1.0>,
    "hallucination_detected": <boolean>,
    "completeness_score": <float 0.0-1.0>,
    "attribution_score": <float 0.0-1.0>,
    "issues": [<list of specific problems found, empty list if none>],
    "reasoning": "<one sentence explaining your overall assessment>"
}}"""

    try:
        client = Groq(api_key=GROQ_API_KEY)

        response = client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            temperature=0.1  # low temperature for consistent evaluation
        )

        raw = response.choices[0].message.content.strip()

        # Strip markdown code blocks if present
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        raw = raw.strip()

        scores = json.loads(raw)

        overall = round(
            scores["accuracy_score"] * 0.4 +
            scores["completeness_score"] * 0.3 +
            scores["attribution_score"] * 0.2 +
            (0.0 if scores["hallucination_detected"] else 1.0) * 0.1,
            3
        )

        return EvaluationResult(
            accuracy_score=scores["accuracy_score"],
            hallucination_detected=scores["hallucination_detected"],
            completeness_score=scores["completeness_score"],
            attribution_score=scores["attribution_score"],
            overall_score=overall,
            issues=scores.get("issues", []),
            passed=overall >= 0.7
        )

    except Exception as e:
        return EvaluationResult(
            accuracy_score=0.0,
            hallucination_detected=False,
            completeness_score=0.0,
            attribution_score=0.0,
            overall_score=0.0,
            issues=[f"Evaluation failed: {str(e)}"],
            passed=False
        )