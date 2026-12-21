// Mechanistic PK inhibition path: Botanical/Food -CONTAINS-> Phytochemical -INHIBITS-> Protein <-SUBSTRATE_OF- Drug
MATCH (src {entity_id: $source_entity_id})-[c:CONTAINS]->(phy:Phytochemical)-[inh:INHIBITS]->(prot:Protein)<-[sub:SUBSTRATE_OF]-(d:Drug {drug_id: $drug_id})
WHERE src:Botanical OR src:Food
RETURN
  src.entity_id AS source_entity_id,
  src.name AS source_name,
  phy.inchikey AS phytochemical_inchikey,
  phy.name AS phytochemical_name,
  prot.uniprot_id AS protein_uniprot_id,
  prot.symbol AS protein_symbol,
  d.drug_id AS drug_id,
  d.name AS drug_name,
  inh.mechanism AS mechanism,
  inh.value_um AS value_um,
  inh.assay_count AS assay_count,
  sub.role AS substrate_role,
  sub.fm AS fm,
  [c.evidence_id, inh.evidence_id, sub.evidence_id] AS evidence_ids,
  [c.evidence_level, inh.evidence_level, sub.evidence_level] AS evidence_levels
