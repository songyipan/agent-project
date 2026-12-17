DS ?= all

.PHONY: docker-recreate build dev debug course course-push test-benchmark test-units test-integrations

docker-recreate:
	docker compose --env-file .env -f deploy/docker-compose.yml up -d --force-recreate

build:
	uv run langgraph build -t langgraph-python-agent:$(TAG)

dev:
	uv run langgraph dev --host 0.0.0.0 --port 80 --n-jobs-per-worker 10

debug:
	uv run langgraph dev --host 0.0.0.0 --port 80 --debug-port 5678 --n-jobs-per-worker 10

course:
	uv run python scripts/course.py

test-benchmark:
	BENCHMARK_DATASET="$(DS)" uv run pytest -q -s --tb=no tests/benchmark/test_benchmark.py

test-units:
	uv run pytest -q tests/unit

test-integrations:
	MINIO_INTEGRATION=1 DEPLOY_INTEGRATION=1 DEPLOY_SANDBOX_IMAGE=opensandbox-python-node:1.0 uv run pytest -q tests/integration

course-push:
	@[ -n "$(SHA)" ] || (echo "请提供提交 hash: make course-push SHA=<hash>" && exit 1)
	uv run python scripts/course-push.py $(SHA)
