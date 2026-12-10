# Frozen held-out test split (CFPB aspect)

`cfpb-2019-01-test.jsonl` holds the 843 test rows of the `cfpb-2019-01` split, rebuilt on 2026-10-07 and frozen as the recorded baseline on 2026-12-10 (see `gate/baseline_split.json`). It is committed byte-for-byte so that CI can run the release gate on real data. Its sha256 (`84815bbb…0759a`) and sorted test-ID digest must match the record; the gate refuses it otherwise. The train and validation splits are not committed.

- **Source:** consumer complaint narratives from the U.S. Consumer Financial Protection Bureau (CFPB) Consumer Complaint Database, complaints received January 2019, built with `insightpulse-prepare-benchmark cfpb` (see `docs/datasets.md`).
- **License:** CFPB publishes the database as public domain (CC0). Attribution: Consumer Financial Protection Bureau, Consumer Complaint Database.
- **Privacy:** CFPB scrubs narratives before publication (shown as `XX`/`XXXX`). The pipeline additionally replaces customer IDs, phone numbers and e-mail addresses with `[CUSTOMER_ID]`, `[PHONE]` and `[EMAIL]`.
- **Limitations:** complaints are unverified and give one side of a dispute. The `aspect` labels are deterministic groupings of the consumer-selected product and issue fields, not human adjudications.
