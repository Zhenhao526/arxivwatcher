---
name: arxiv-paper-radar
description: Collect, triage, read, compare, score, and report recent arXiv papers from configured research fields. Use when the user asks for a daily paper radar, recent literature in a domain, a top-N reading list, full-text paper assessment, novelty or evidence evaluation, an arXiv report, or the arXiv Watcher dashboard.
---

# arXiv Paper Radar

Use the bundled deterministic collector for retrieval and storage. Apply research judgment only after the candidate set exists.

## Entry Point

Run all commands through `scripts/radar.py`. It resolves the plugin root on every device.

```bash
python3 <skill-dir>/scripts/radar.py --help
```

## Daily Or Search Workflow

1. Resolve the requested field config, window, and final `top_n`. Default to `config.dft.toml`, 24 hours, and 10 papers only when the user did not specify them.
2. Collect a review pool of `max(20, 2 * top_n)`, capped at 30:

```bash
python3 <skill-dir>/scripts/radar.py collect \
  --config <plugin-root>/config.dft.toml \
  --since-hours 24 \
  --top-n 20
```

3. Read the generated candidate JSON. Treat `metadata_priority_score` as triage only; it is not an Agent review.
4. Triage every candidate from title and abstract. Prepare full-text packets for at least `top_n` strong candidates and more when the boundary is close:

```bash
python3 <skill-dir>/scripts/radar.py packet <arxiv-id> \
  --config <plugin-root>/config.dft.toml \
  --since-hours 24
```

5. Read each packet in manageable chunks. Evaluate claims against methods, experiments, baselines, limitations, and the closest prior work. Search for cited or nearby papers when novelty cannot be judged from the packet alone.
6. Read [scoring-rubric.md](references/scoring-rubric.md) before scoring. Never infer quality from author reputation alone.
7. Create one JSON draft per reviewed paper following [review-schema.md](references/review-schema.md). Use `abstract_only` and lower confidence if full-text extraction fails.
8. Validate and store each review:

```bash
python3 <skill-dir>/scripts/radar.py record-review <arxiv-id> \
  --config <plugin-root>/config.dft.toml \
  --input <review-draft.json>
```

9. Finalize the ranked report from the same candidate JSON:

```bash
python3 <skill-dir>/scripts/radar.py finalize \
  --candidates <candidate-set.json> \
  --top-n 10
```

10. Return the basic information, reading priority, recommendation reasons, concerns, and confidence. Keep the detailed summary available on demand unless the user asks for it immediately.

## Single-Paper Review

Run `packet`, read the full-text packet, create and validate a review JSON, then explain the result. Do not run a broad collection unless the user asked for field context.

## Dashboard

Start the visual dashboard when the user asks to open or use it:

```bash
python3 <plugin-root>/dashboard_server.py --host 127.0.0.1 --port 8765
```

Use another free port if 8765 is occupied. Keep the server running and report the local URL.

## Integrity Rules

- Separate retrieval, metadata triage, and Agent review in every explanation.
- Do not call an unreviewed paper important; label it `awaiting review`.
- Do not use raw author citation sums as a ranking score. The collector caps author prior at 5%.
- Ground evidence and novelty claims in the paper or named comparison papers.
- State extraction failures, missing baselines, and uncertain author identity.
- Preserve negative findings and credible incremental work; novelty is not the only source of value.
- Respect `hidden` feedback and use `saved` or `read` feedback as preference evidence, not proof of scientific quality.
