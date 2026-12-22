---
version: 1.0
name: parse_input
---
Extract all medication, botanical, herb, food, and dietary supplement mentions from the user's text.

Return ONLY valid JSON matching this schema:
{
  "mentions": [
    {"mention": "<exact surface phrase>", "type": "drug|botanical|food|supplement"}
  ]
}

Rules:
- Do NOT invent or include any database IDs (no RxCUI, UniProt, InChIKey, or entity_id).
- Do NOT assess interaction severity or safety.
- Do NOT output dosing instructions.
