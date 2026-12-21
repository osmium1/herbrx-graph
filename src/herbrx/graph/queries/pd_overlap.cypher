// Pharmacodynamic overlap via shared ClinicalEffect:
// Botanical/Food/Supplement -ASSOCIATED_WITH-> ClinicalEffect <-ASSOCIATED_WITH- Drug
MATCH (src {entity_id: $source_entity_id})-[r1:ASSOCIATED_WITH]->(eff:ClinicalEffect)<-[r2:ASSOCIATED_WITH]-(d:Drug {drug_id: $drug_id})
RETURN
  src.entity_id AS source_entity_id,
  src.name AS source_name,
  eff.effect_id AS effect_id,
  eff.name AS effect_name,
  d.drug_id AS drug_id,
  d.name AS drug_name,
  [r1.evidence_id, r2.evidence_id] AS evidence_ids,
  [r1.evidence_level, r2.evidence_level] AS evidence_levels
