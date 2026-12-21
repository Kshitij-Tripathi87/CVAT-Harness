# CVAT Harness

## Current product direction

Sentinel is being developed and qualified using public datasets before customer or enterprise data is introduced. A HIT-UAV benchmark was planned; the current branch contains no completed HIT-UAV run or experiment source.

- [Public-data, licensing and CVAT Cloud qualification plan](docs/public-data-and-cvat-cloud-plan.md)
- [Practical public-data training sequence](docs/public-data-first-training.md)
- [HIT-UAV results](reports/public-data/hit-uav/README.md)

The HIT-UAV report README records the outstanding qualification. Do not treat planned training or deterministic fixtures as real model performance. The separate historical thermal solar classification experiment and its limitations are documented in [the evidence report](docs/evidence/solar-12class.md).

Enterprise attributes and workflow mappings are deliberately deferred until human reviewers approve them. Public benchmark classes are not the company ontology. Synthetic fixtures are controller tests, not model accuracy evidence.

## Existing repository phases

- [Operator runbook](docs/runbook.md)
- [Phase 0 planning service](docs/phase-0.md)
- [Phase 1 CPU sample](docs/phase-1.md)
- [Phase 2 learned components](docs/learned-parts.md)

[Run the local CPU worker and replay the PandaSet review](docs/local-cpu-review.md)
