.PHONY: install test build run observability load-test m1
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
