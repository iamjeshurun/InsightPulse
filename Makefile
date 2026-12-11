.PHONY: install test build run observability load-test m1 m2 m3 m4 restore-drill corrupt-backup-drill
install:
	python -m pip install -e '.[test]'
	cd frontend && npm ci
test:
	python -m unittest discover -s tests -v
	cd frontend && npm test
build:
	cd frontend && npm run build
run: build
	insightpulse-api
observability:
	docker compose --profile observability up --build
load-test:
	python scripts/load_test.py --requests 100 --concurrency 10

# Gate M1: committed and retrained baseline inside the archive-rebuild band; writes reports/env.json
# and reports/m1-baseline.json. Needs the local (Git-ignored) split in artifacts/benchmarks/cfpb-2019-01.
m1:
	python -m insightpulse_monitoring.baseline_check

# Gate M2 on the frozen split (local only): baseline vs itself must pass; a candidate retrained with
# every fraud_security label flipped to other must be blocked. Reports land in reports/.
DAMAGED = artifacts/candidates/aspect-fraud-flipped.joblib
m2:
	python -m gate damage --flip fraud_security --to other --out $(DAMAGED)
	python -m gate evaluate --baseline models/cfpb-aspect.joblib --candidate models/cfpb-aspect.joblib --out reports/m2-self.json --expect pass
	python -m gate evaluate --baseline models/cfpb-aspect.joblib --candidate $(DAMAGED) --out reports/m2-fraud-flipped.json --expect block

# Gate M3: rebuild a recorded release's report from releases/$(RELEASE).json; inputs must hash the
# same and the report must match except for created_at.
RELEASE ?= r001
m3:
	python -m gate rerun --release releases/$(RELEASE).json

# Day 5: back up a seeded deployment (SQLite online backup, models, config), destroy it, restore into a
# clean container and volume, verify correction IDs, queue state and predictions. Needs Docker.
restore-drill:
	python scripts/restore_drill.py

# Gate M4 on development data: select a trap candidate on validation, then score it on the frozen
# split with a macro-F1-only gate and the cost gate. Writes reports/trap_candidate.md (+ .json).
m4:
	python -m insightpulse_monitoring.trap

# Cloud slot 3: the newest backup is corrupt; recovery refuses it by manifest, restores the newest
# verified backup into a clean container, verifies state and reports what was lost. Needs Docker.
corrupt-backup-drill:
	python scripts/corrupt_backup_drill.py
