# Paper Review Scoring Rubric

Score the paper as a reading priority from 0 to 100 on each dimension. Do not optimize scores to produce a desired ranking.

## Dimensions

### Relevance, 30%

- 90-100: Directly answers the configured research question or changes how it can be studied.
- 70-89: Strongly related method, system, or result with clear transfer value.
- 40-69: Adjacent work with partial relevance.
- 0-39: Keyword overlap without substantive alignment.

### Evidence, 20%

Check claim-to-evidence alignment, controls, baselines, convergence, uncertainty, ablations, sensitivity, and external validation.

- 90-100: Multiple appropriate tests support the central claims and important failure modes are examined.
- 70-89: Solid evidence with limited but non-fatal gaps.
- 40-69: Plausible evidence with important missing comparisons or controls.
- 0-39: Central claims are weakly supported or cannot be checked.

### Novelty, 15%

Name the closest prior work and state the concrete delta. Semantic distance alone is not novelty.

- 90-100: New capability, principle, or result that materially changes the frontier.
- 70-89: Clear methodological or empirical advance over strong recent baselines.
- 40-69: Useful recombination, extension, or new application.
- 0-39: Mostly reproduces or repackages known work without a clear delta.

### Potential Impact, 15%

Judge the depth and breadth of what becomes possible, the bottleneck removed, transferability, and adoption cost. Do not equate breadth with importance.

### Reproducibility, 10%

Check code, data, model weights, input files, parameter completeness, environment versions, license, and whether key figures or values can be reconstructed.

### Author Prior, 5%

Use the packet's capped prior as a weak signal. New or unresolved authors should receive a neutral score near 50, not zero. Never increase content scores because an author is famous.

### Early Signal, 5%

For papers under seven days old, default near 50 unless there is concrete, non-promotional evidence such as independent use, review, or citation. Social attention is noisy and gameable.

## Confidence

- `high`: Full text was read, central evidence was inspected, and nearby work was compared.
- `medium`: Full text was read but some evidence or comparison remains uncertain.
- `low`: Abstract-only review, extraction failure, inaccessible evidence, or unresolved domain uncertainty.

## DFT and OFDFT Checks

When applicable, inspect:

- comparison with KS-DFT, QMC, experiment, or appropriate reference data;
- basis, grid, pseudopotential, k-point, and self-consistency convergence;
- energy, density, force, potential, and response behavior rather than one favorable metric;
- exact constraints, variational behavior, scaling, stability, and size consistency;
- transfer across chemical environments and out-of-distribution systems;
- distinction between fitting accuracy and physically meaningful generalization;
- availability of training data, structures, inputs, and implementation details.

Do not penalize a rigorous negative result merely because it reports a limitation.
