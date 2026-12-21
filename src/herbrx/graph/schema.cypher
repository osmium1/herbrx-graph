// Uniqueness constraints and lookup indexes for the HerbRx mechanistic knowledge graph (Neo4j 5+)

// --- Uniqueness Constraints ---

CREATE CONSTRAINT drug_id_unique IF NOT EXISTS
FOR (n:Drug) REQUIRE n.drug_id IS UNIQUE;

CREATE CONSTRAINT drug_class_id_unique IF NOT EXISTS
FOR (n:DrugClass) REQUIRE n.class_id IS UNIQUE;

CREATE CONSTRAINT botanical_id_unique IF NOT EXISTS
FOR (n:Botanical) REQUIRE n.botanical_id IS UNIQUE;

CREATE CONSTRAINT food_id_unique IF NOT EXISTS
FOR (n:Food) REQUIRE n.food_id IS UNIQUE;

CREATE CONSTRAINT supplement_id_unique IF NOT EXISTS
FOR (n:Supplement) REQUIRE n.supplement_id IS UNIQUE;

CREATE CONSTRAINT phytochemical_inchikey_unique IF NOT EXISTS
FOR (n:Phytochemical) REQUIRE n.inchikey IS UNIQUE;

CREATE CONSTRAINT protein_uniprot_id_unique IF NOT EXISTS
FOR (n:Protein) REQUIRE n.uniprot_id IS UNIQUE;

CREATE CONSTRAINT clinical_effect_id_unique IF NOT EXISTS
FOR (n:ClinicalEffect) REQUIRE n.effect_id IS UNIQUE;

CREATE CONSTRAINT evidence_id_unique IF NOT EXISTS
FOR (n:Evidence) REQUIRE n.evidence_id IS UNIQUE;

CREATE CONSTRAINT product_dsld_id_unique IF NOT EXISTS
FOR (n:Product) REQUIRE n.dsld_id IS UNIQUE;

// --- Name & Synonym Indexes ---

CREATE INDEX drug_name_idx IF NOT EXISTS
FOR (n:Drug) ON (n.name);

CREATE INDEX drug_synonyms_idx IF NOT EXISTS
FOR (n:Drug) ON (n.synonyms);

CREATE INDEX drug_class_name_idx IF NOT EXISTS
FOR (n:DrugClass) ON (n.name);

CREATE INDEX botanical_name_idx IF NOT EXISTS
FOR (n:Botanical) ON (n.name);

CREATE INDEX botanical_common_name_idx IF NOT EXISTS
FOR (n:Botanical) ON (n.common_name);

CREATE INDEX botanical_synonyms_idx IF NOT EXISTS
FOR (n:Botanical) ON (n.synonyms);

CREATE INDEX food_name_idx IF NOT EXISTS
FOR (n:Food) ON (n.name);

CREATE INDEX food_common_name_idx IF NOT EXISTS
FOR (n:Food) ON (n.common_name);

CREATE INDEX food_synonyms_idx IF NOT EXISTS
FOR (n:Food) ON (n.synonyms);

CREATE INDEX supplement_name_idx IF NOT EXISTS
FOR (n:Supplement) ON (n.name);

CREATE INDEX phytochemical_name_idx IF NOT EXISTS
FOR (n:Phytochemical) ON (n.name);

CREATE INDEX protein_symbol_idx IF NOT EXISTS
FOR (n:Protein) ON (n.symbol);

CREATE INDEX protein_hgnc_idx IF NOT EXISTS
FOR (n:Protein) ON (n.hgnc_symbol);

CREATE INDEX clinical_effect_name_idx IF NOT EXISTS
FOR (n:ClinicalEffect) ON (n.name);

CREATE INDEX product_name_idx IF NOT EXISTS
FOR (n:Product) ON (n.name);
