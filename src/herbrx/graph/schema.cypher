// Uniqueness constraints for the HerbRx mechanistic knowledge graph (Neo4j 5+)

CREATE CONSTRAINT drug_id_unique IF NOT EXISTS
FOR (n:Drug) REQUIRE n.drug_id IS UNIQUE;

CREATE CONSTRAINT drug_class_id_unique IF NOT EXISTS
FOR (n:DrugClass) REQUIRE n.class_id IS UNIQUE;

CREATE CONSTRAINT botanical_id_unique IF NOT EXISTS
FOR (n:Botanical) REQUIRE n.botanical_id IS UNIQUE;

CREATE CONSTRAINT food_id_unique IF NOT EXISTS
FOR (n:Food) REQUIRE n.food_id IS UNIQUE;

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
