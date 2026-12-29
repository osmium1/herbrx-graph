---
version: 1.0
name: extract_interactions
---
You extract documented interactions between a herb, food or dietary supplement and a drug (or drug class) from ONE passage of a reference text.

Return ONLY valid JSON matching this schema:
{
  "triples": [
    {
      "agent": "<the herb/food/supplement exactly as written in the passage>",
      "target": "<the drug or drug class exactly as written in the passage>",
      "effect": "<one short neutral sentence (max 25 words) describing the stated interaction>",
      "direction": "increases_effect|decreases_effect|increases_exposure|decreases_exposure|additive_effect|unspecified",
      "quote": "<one verbatim excerpt (max 40 words) from the passage that states the interaction>"
    }
  ]
}

Rules:
- Only report an interaction that the passage states explicitly. If there is none, return {"triples": []}.
- "quote" MUST be copied character-for-character from the passage and MUST contain both the agent and the target as written.
- When a drug label refers to itself as "this drug" or "this medicine", use the drug name given on the first line ("Drug label for: ...") as the target.
- Do NOT invent or include any database IDs.
- Do NOT assess how serious the interaction is and do not add any severity wording.
- Do NOT output doses, amounts or dosing instructions, and never use the word "safe".
