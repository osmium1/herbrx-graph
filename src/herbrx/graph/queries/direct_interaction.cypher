// Direct documented interaction edge:
// Botanical/Food/Supplement -INTERACTS_WITH-> Drug
MATCH (src {entity_id: $source_entity_id})-[r:INTERACTS_WITH]->(d:Drug {drug_id: $drug_id})
RETURN
  src.entity_id AS source_entity_id,
  src.name AS source_name,
  d.drug_id AS drug_id,
  d.name AS drug_name,
  r.severity_hint AS severity_hint,
  r.mechanism_summary AS mechanism_summary,
  r.source AS source,
  r.evidence_id AS evidence_id,
  r.evidence_level AS evidence_level
