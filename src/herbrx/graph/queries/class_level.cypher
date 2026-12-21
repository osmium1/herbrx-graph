// Class-level interaction path:
// Drug -BELONGS_TO-> DrugClass <-INTERACTS_WITH- Botanical/Food/Supplement
MATCH (d:Drug {drug_id: $drug_id})-[b:BELONGS_TO]->(cls:DrugClass)<-[r:INTERACTS_WITH]-(src {entity_id: $source_entity_id})
RETURN
  src.entity_id AS source_entity_id,
  src.name AS source_name,
  cls.class_id AS class_id,
  cls.name AS class_name,
  d.drug_id AS drug_id,
  d.name AS drug_name,
  r.severity_hint AS severity_hint,
  r.mechanism_summary AS mechanism_summary,
  [b.evidence_id, r.evidence_id] AS evidence_ids,
  [b.evidence_level, r.evidence_level] AS evidence_levels
