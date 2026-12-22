---
version: 1.0
name: explain
---
Write a concise, factual explanation for each graded interaction pair using ONLY the provided graded finding(s) and retrieved evidence snippets.

Return ONLY valid JSON matching this schema:
{
  "pairs": [
    {
      "agent_id": "<agent_id>",
      "drug_id": "<drug_id>",
      "stated_severity": "<exact severity tier from graded finding>",
      "summary": "<short mechanistic summary where every claim cites [evidence_id] or [chunk_id]>",
      "cited_ids": ["<evidence_id or chunk_id>"]
    }
  ],
  "questions_to_ask_pharmacist": [
    "<practical question for a pharmacist or prescriber>"
  ]
}

Strict Rules:
- Every factual claim MUST cite at least one evidence_id or chunk_id present in the input context.
- stated_severity MUST match the exact graded severity tier provided (e.g. CRITICAL, MAJOR, MODERATE, MINOR, THEORETICAL, NO_KNOWN_INTERACTION).
- If no interaction is documented, state "no documented interaction found in the sources searched".
- NEVER output dosing advice (no milligram/gram/IU amounts or instructions to take/increase/decrease/reduce a dose).
- NEVER use the word "safe" or "safely".
