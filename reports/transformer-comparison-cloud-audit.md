# CFPB comparison audit

| Evaluation | Train / validation / test | Linear macro-F1 | BERT-tiny | DeBERTa-small 64 | DeBERTa-small 256 weighted |
| --- | --- | ---: | ---: | ---: | ---: |
| Original run, September 7, 2026 (historical report) | 6,491 / 789 / 843 | 0.6419 | 0.561 | 0.549 | 0.564 |
| October 7 rebuild (recorded result) | 6,488 / 792 / 843 | 0.641586922337 | Unavailable | Unavailable | Unavailable |

Sources are [the original experiment report](../docs/benchmark-results.md), [the October split manifest](../gate/baseline_split.json) and [the recorded October recheck](../STATUS.md). The October test JSONL is committed and has SHA-256 `84815bbb5966f6302f8beca87c6c762d1461a1f397209e3b323c3200dcf0759a` in the manifest. Equal test sizes do not identify the same split.

The report supports the historical claim. A fresh same-split four-way comparison is blocked. The repository records that the original API snapshot and split are unavailable. The public archive can produce a replacement, but cannot establish that its narratives, labels and split membership match the original inputs. The three original checkpoints and aligned prediction vectors are also absent from the documented repository inputs. Recover the original dated split or a frozen source snapshot and the three checkpoints (or aligned predictions for each split) before claiming replication. New training on an archive rebuild would be a new experiment with a different provenance. This branch contains report text only.
