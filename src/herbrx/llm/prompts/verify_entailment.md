---
version: 1.0
name: verify_entailment
---
Check whether each factual claim in the draft explanation is supported by the provided graded findings and evidence snippets.

Return ONLY valid JSON matching this schema:
{
  "claims": [
    {
      "claim": "<claim text>",
      "status": "supported|unsupported",
      "reason": "<brief justification>"
    }
  ]
}
