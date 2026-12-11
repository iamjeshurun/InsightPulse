# InsightPulse

InsightPulse is an end-to-end **voice-of-customer intelligence platform**: it
takes raw customer feedback — reviews, surveys, support tickets, complaint
narratives — and turns it into structured, reviewable signal that a product or
support team can act on. It is built as a portfolio project to show the full
applied-ML lifecycle, from a reproducible dataset to a monitored service.

**Live demo:** https://iamjeshurun.github.io/InsightPulse/ (loads instantly with a precomputed example; the live model wakes in the background)
**API:** https://insightpulse-xlc2.onrender.com/docs. It runs on Render's free tier, so the first request after about 15 idle minutes takes up to a minute while it wakes, and stored analyses reset on redeploy. Submitted text is stored but not listed back through the API.

## Project evolution

InsightPulse began as a **Flask application** that analyzed user-submitted text
using **BERT through IBM Watson’s embeddable NLP library**.

I later redesigned it as a customer-feedback analysis platform, expanding the
scope to include sentiment and aspect analysis, reproducible model evaluation,
batch processing, and human review. The current implementation uses **FastAPI,
React, and SQLite**, with Docker-based deployment on **Render**.

The original Flask/Watson application was the first iteration. This repository
documents the current implementation; references to Flask, Watson NLP, and BERT
in earlier project descriptions refer to that original version.

## The problem

"Is this review positive or negative?" is not a useful question on its own. A
team drowning in feedback needs to know:

- **How does the customer feel?** (sentiment)
- **What are they talking about?** (aspect — billing, account access, fraud, fees, …)
- **How urgent is it?** (triage)
- **Which predictions should a human check?** (a low-confidence review queue)
- **Is the model still trustworthy?** (drift and calibration monitoring)

InsightPulse answers those questions behind one API and one dashboard, and it
keeps the human in the loop: every prediction can be corrected, and corrections
accumulate into an evaluation set.

## Architecture

```text
             ┌──────────────┐     ┌───────────────────────────┐
feedback ──▶ │ data pipeline│ ──▶ │ benchmarks (JSONL splits) │
             │ validate ·   │     └──────────────┬────────────┘
             │ redact PII · │                    │
             │ dedupe ·     │        ┌───────────▼───────────┐
             │ split        │        │ modeling              │
             └──────────────┘        │ TF-IDF baseline  ──┐  │
                                     │ DeBERTa fine-tune ─┴▶ evaluation
                                     └───────────┬───────────┘   · macro-F1
                                                 │               · calibration
                    ┌────────────────────────────▼──┐            · error slices
   React dashboard ▶│ FastAPI  /api/v1              │            · latency
   · worked example │  analyze · batch · jobs       │
   · term evidence  │  analytics · feedback         │──▶ SQLite (analyses,
   · live analysis  │  /health /ready /metrics      │        jobs, corrections)
   · corrections    └───────────────┬───────────────┘
                                    │
              Prometheus ◀── /metrics ──▶ drift & continuous-eval jobs
                    │
                 Grafana                 GitHub Actions: tests · build · image
```

Five layers, each independently runnable, connected by stable contracts:

| Layer | What it does | Docs |
| --- | --- | --- |
| 1 · Data | schema validation, PII redaction, dedupe, deterministic splits, dataset cards | [part 1](docs/part-1-data-foundation.md) |
| 2 · Modeling | classical baseline + optional transformer, one evaluation contract | [part 2](docs/part-2-modeling.md) · [datasets](docs/datasets.md) |
| 3 · API | versioned FastAPI: real-time & batch inference, jobs, analytics, feedback | [part 3](docs/part-3-inference-platform.md) |
| 4 · Dashboard | React page: a worked example with term evidence, model disagreements, live analysis with corrections | [part 4](docs/part-4-dashboard.md) |
| 5 · Operations | Docker, CI, Prometheus/Grafana, drift, continuous evaluation, runbook | [part 5](docs/part-5-operations.md) · [architecture](docs/architecture.md) |

## Measured results

Every number below is a held-out **test-set** measurement from a command in
this repo — not a target. Reproduce them with [docs/datasets.md](docs/datasets.md)
then [docs/benchmark-results.md](docs/benchmark-results.md).

| Task | Dataset (license) | Train / test | Model | Accuracy | Macro-F1 |
| --- | --- | ---: | --- | ---: | ---: |
| Sentiment | DynaSent v1.1 R2 (CC BY 4.0) | 13,065 / 720 | TF-IDF + logistic regression | 0.585 | **0.583** |
| Aspect (8-class) | CFPB complaints, Jan 2019 (CC0) | 6,491 / 843 | TF-IDF + logistic regression | 0.722 | **0.642** |
| Aspect (8-class) | same splits | 6,491 / 843 | DeBERTa-v3-small, fine-tuned | 0.684 | 0.564 — *rejected* |
| Support intent (27-class) | Bitext v11 (CDLA-Sharing 1.0) | 19,040 / 2,397 | TF-IDF + logistic regression | 0.988 | 0.987 |

**Reading these honestly:**

- The **sentiment** baseline is a deliberate classical lower bound. DynaSent R2
  is adversarially hard; the bag-of-words model fails on negation, sarcasm, and
  implicit sentiment (e.g. it calls *"I would never not recommend this place"*
  negative).
- The **aspect** task uses real consumer complaint language; labels are
  deterministic groupings of the consumer-selected CFPB `issue`/`sub-issue`
  fields (traceable weak supervision, not model-generated). The linear model
  beat three fine-tuned transformers **on the original split; fresh rerun pending checkpoints**.
  September test macro-F1 was **0.6419** for TF-IDF + logistic regression,
  versus **0.561** for BERT-tiny, **0.549** for DeBERTa-v3-small (64 tokens),
  and **0.564** for class-weighted DeBERTa-v3-small (256 tokens).
  [Baseline](https://github.com/iamjeshurun/InsightPulse/blob/9960a5ffb9d4432aa0535e0fc91823015b02bd11/docs/benchmark-results.md#L5-L10) ·
  [Transformer results](https://github.com/iamjeshurun/InsightPulse/blob/9960a5ffb9d4432aa0535e0fc91823015b02bd11/docs/benchmark-results.md#L42-L55) ·
  [October reproduction and missing inputs](reports/transformer-comparison-cloud-audit.md).
- The **27-class intent** score is high because Bitext is hybrid-synthetic and
  train/test come from the same generator. The split is grouped by de-templated
  request key so no instruction leaks across it (this fixed ~10% leakage and
  moved F1 only 0.991 → 0.987) — evidence the *pipeline* scales to many classes,
  **not** evidence of production accuracy on organic tickets.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e '.[test]'
python -m unittest discover -s tests -v          # backend tests

# API + dashboard — serves the bundled sentiment + aspect models;
# intent + urgency fall back to a transparent lexicon (GET /health shows which)
( cd frontend && npm ci && npm run build )
INSIGHTPULSE_SENTIMENT_MODEL_PATH=models/dynasent-sentiment.joblib \
INSIGHTPULSE_ASPECT_MODEL_PATH=models/cfpb-aspect.joblib \
insightpulse-api                                  # http://localhost:8000  ·  /docs

# or the whole thing in Docker (env defaults already point at models/)
docker compose up --build
docker compose --profile observability up --build # + Prometheus :9090 / Grafana :3000
```

Rebuild the models from scratch, or train new ones:

```bash
# 1. build a benchmark from CFPB's narratives archive (downloads and caches the
#    archive export at build time; nothing raw is committed)
insightpulse-fetch-cfpb --output data/raw/cfpb/complaints-2019-01.jsonl \
  --date-min 2019-01-01 --date-max 2019-02-01 --limit 20000
insightpulse-prepare-benchmark cfpb --input data/raw/cfpb/complaints-2019-01.jsonl \
  --output-dir artifacts/benchmarks/cfpb

# 2. train + evaluate the classical baseline
insightpulse-baseline --data-dir artifacts/benchmarks/cfpb \
  --output-dir artifacts/models/cfpb-aspect --tasks aspect

# 3. point the API at it
export INSIGHTPULSE_ASPECT_MODEL_PATH=artifacts/models/cfpb-aspect/baseline.joblib
insightpulse-api
```

`GET /health` reports exactly which tasks are served by a trained model and
which fall back to the transparent lexicon.

**CFPB narratives end on 2026-08-14.** CFPB stopped publishing complaint
narratives in its live database and API on that date and moved every previously
published narrative to a [FOIA narratives archive](https://www.consumerfinance.gov/foia-requests/foia-electronic-reading-room/cfpb-consumer-complaint-database-narratives-archive/).
`insightpulse-fetch-cfpb` reads that archive, so historical slices still
rebuild, but no newer narratives exist and requests past the cutoff fail with
an explanation. Ongoing evaluation on fresh CFPB narratives is not possible.

The dashboard's example is a case study on archived January 1–4, 2024
complaints; see [docs/case-study-2024.md](docs/case-study-2024.md) for the
evaluation, including why it is not a held-out test.

## Input contract

CSV or JSONL. Required: `id`, `text` (3–10,000 chars), `source`
(`review` / `survey` / `support_ticket`), `product`, `created_at` (ISO-8601).
Optional labels: `sentiment`, `intent`, `urgency`, `aspect`. See
[docs/annotation_guidelines.md](docs/annotation_guidelines.md).

## Privacy & responsible use

- Regex redaction covers emails, phones, IPv4, card-like numbers, and common
  account identifiers. It is defense-in-depth, **not** a guarantee — production
  data still needs access control and human review.
- CFPB narratives are unverified allegations and one side of a dispute; they
  must not be used to rank companies or assert that events occurred, and the
  corpus is too negative to train general sentiment.
- Predictions are decision *support*. Nothing here should drive automated
  credit, employment, legal, or safety decisions.

## Known limitations

See each `docs/part-*.md` for the full list. The largest: the three benchmarks
are different domains; aspect-level *sentiment* (a sentiment per aspect) is not
yet implemented; SQLite, in-process jobs, and the in-memory rate limiter suit a
single instance, not scale; there is no authentication.

## License

Code and docs: MIT (see [LICENSE](LICENSE)). Dataset licenses are the datasets'
own — see [docs/datasets.md](docs/datasets.md).
