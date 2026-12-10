.PHONY: install test build run observability load-test m1 m2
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
