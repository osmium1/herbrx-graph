// Mechanistic PK induction via nuclear receptor:
// Botanical/Food -CONTAINS-> Phytochemical -ACTIVATES-> NR -UPREGULATES-> Protein <-SUBSTRATE_OF- Drug
MATCH (src {entity_id: $source_entity_id})-[c:CONTAINS]->(phy:Phytochemical)-[act:ACTIVATES]->(nr:Protein)-[up:UPREGULATES]->(prot:Protein)<-[sub:SUBSTRATE_OF]-(d:Drug {drug_id: $drug_id})
WHERE src:Botanical OR src:Food
RETURN
  src.entity_id AS source_entity_id,
  src.name AS source_name,
  phy.inchikey AS phytochemical_inchikey,
  phy.name AS phytochemical_name,
  nr.uniprot_id AS nr_uniprot_id,
  nr.symbol AS nr_symbol,
  prot.uniprot_id AS protein_uniprot_id,
  prot.symbol AS protein_symbol,
  d.drug_id AS drug_id,
  d.name AS drug_name,
  act.mechanism AS mechanism,
  act.ec50_um AS ec50_um,
  sub.role AS substrate_role,
  sub.fm AS fm,
  [c.evidence_id, act.evidence_id, up.evidence_id, sub.evidence_id] AS evidence_ids,
  [c.evidence_level, act.evidence_level, up.evidence_level, sub.evidence_level] AS evidence_levels
