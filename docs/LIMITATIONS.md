# Limitations

*Stub — to be expanded as ingestion, grading, and evaluation are implemented.*

- **Educational Research Prototype**: HerbRx is not a medical device and does not provide medical advice, diagnosis, or treatment recommendations.
- **v1 Scope**: Coverage is intentionally limited to the entities in `configs/scope.yaml` (~60 botanicals/foods, ~150 drugs, and core ADME enzymes/transporters/nuclear receptors).
- **Evidence Gaps**: Absence of a graph edge or literature hit does not imply safety or lack of interaction.
- **Phytochemical Variability**: Botanical and supplement compositions vary by cultivar, preparation, extraction method, and manufacturer.
- **Gold Labels**: Gold labels are LLM-assisted from PubMed/MSK lookups and are indicative, not clinical-grade; unclear pairs were dropped, so the set skews to well-documented interactions.
