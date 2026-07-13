# Structured Review Schema

Create UTF-8 JSON with exactly one object. The validator computes `scores.overall`; any supplied overall value is ignored.

```json
{
  "arxiv_id": "2607.01234",
  "review_mode": "full_text",
  "confidence": "medium",
  "verdict": "read",
  "paper_type": "method",
  "scores": {
    "relevance": 88,
    "evidence": 76,
    "novelty": 72,
    "impact": 75,
    "reproducibility": 82,
    "author_prior": 50,
    "early_signal": 50
  },
  "contribution": "One concise statement of the concrete contribution.",
  "evidence_summary": "What was tested and how strongly it supports the central claims.",
  "novelty_comparison": "Closest prior work and the specific difference, or an explicit uncertainty statement.",
  "recommendation_reasons": [
    "A concrete reason to read the paper",
    "A second evidence-based reason"
  ],
  "concerns": [
    "A concrete limitation, missing comparison, or uncertainty"
  ],
  "summary": "A compact technical summary suitable for later on-demand display."
}
```

Allowed values:

- `review_mode`: `full_text`, `abstract_only`
- `confidence`: `low`, `medium`, `high`
- `verdict`: `must-read`, `read`, `monitor`, `skip`
- each dimension score: numeric value from 0 through 100

Use concise factual strings. Recommendation reasons and concerns must each contain at least one item. Do not include Markdown fences in the JSON file.
