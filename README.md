# CVAT Harness

## Current product direction

Sentinel is being developed and qualified using public datasets before customer or enterprise data is introduced. Its first real-media experiment is the HIT-UAV thermal aerial detection benchmark, trained and evaluated in a clean Python 3.12 virtual environment.

- [Public-data, licensing and CVAT Cloud qualification plan](docs/public-data-and-cvat-cloud-plan.md)
- [Practical public-data training sequence](docs/public-data-first-training.md)
- [HIT-UAV experiment code and instructions](experiments/hit_uav/README.md)
- [HIT-UAV results](reports/public-data/hit-uav/README.md)

The HIT-UAV workflow downloads the official Zenodo v1.2.1 archive, verifies its checksum, consumes standard Pascal VOC \`normal_xml\`, preserves the published split, trains a scratch-initialized Torchvision detector, selects on validation metrics and evaluates the held-out test split. It stores only aggregate metrics/provenance in Git; raw data and weights remain outside the repository.

Enterprise attributes and workflow mappings are deliberately deferred until human reviewers approve them. Public benchmark classes are not the company ontology. Synthetic fixtures are controller tests, not model accuracy evidence.

## Existing repository phases

- [Operator runbook](docs/runbook.md)
- [Phase 0 planning service](docs/phase-0.md)
- [Phase 1 CPU sample](docs/phase-1.md)
- [Phase 2 learned components](docs/learned-parts.md)
