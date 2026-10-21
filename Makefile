# Agnes AI Data Analyst — Development Makefile

LOCAL_DEV_COMPOSE := -f docker-compose.yml -f docker-compose.dev.yml -f docker-compose.local-dev.yml

# Prefer the project venv over whatever `python` happens to be on PATH — the
# generator targets below need the project's dependencies installed.
PYTHON := $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)

.PHONY: help test lint dev docker local-dev local-dev-down local-dev-logs local-dev-status update-openapi-snapshot update-chat-frames

help:
	@echo "Available targets:"
	@echo "  make test              Run test suite"
	@echo "  make dev               Start FastAPI dev server (native uvicorn)"
	@echo "  make docker            Build and start Docker Compose"
	@echo "  make local-dev         Start Agnes with LOCAL_DEV_MODE=1 (auth bypass + mocked Google groups, no .env needed)"
	@echo "  make local-dev-down    Stop and remove the local-dev stack"
	@echo "  make local-dev-logs    Tail logs from the local-dev stack"
	@echo "  make local-dev-status  Show container health + recent errors/warnings from the local-dev stack"
	@echo "  make lint              Refuse new ruff violations in the files changed against origin/main"

test:
	pytest tests/ -v --tb=short

dev:
	uvicorn app.main:app --reload

docker:
	docker compose up --build

local-dev:
	./scripts/run-local-dev.sh

# docker-compose.yml declares `env_file: .env` on several services; compose
# validates those paths even for profiled services that never start. Create
# the file on demand so down/logs work even if the user never ran local-dev.
.env:
	@touch $@

local-dev-down: .env
	docker compose $(LOCAL_DEV_COMPOSE) down

local-dev-logs: .env
	docker compose $(LOCAL_DEV_COMPOSE) logs -f

# Quick health snapshot: container status + any ERROR/WARNING/traceback in
# recent logs, without following (unlike local-dev-logs). "Could not load
# static instance.yaml" is expected noise when config/instance.yaml doesn't
# exist yet — see docs/local-development.md.
local-dev-status: .env
	@docker compose $(LOCAL_DEV_COMPOSE) ps
	@echo
	@echo "--- recent errors/warnings ---"
	@docker compose $(LOCAL_DEV_COMPOSE) logs --tail=200 2>&1 | grep -iE "error|warn|traceback" || echo "  (none)"

lint:
	@$(PYTHON) scripts/ci/ruff_ratchet.py

update-openapi-snapshot:
	@# The SPA's API types are generated FROM the snapshot and CI's web job
	@# asserts the committed copy is current, so refreshing one without the
	@# other lands on `main` already drifted — and the red then appears on the
	@# next unrelated PR, in the merge queue. This target updates both, which
	@# is why it refuses to start without the tool that does the second half:
	@# refreshing the snapshot and reporting success would leave exactly the
	@# drift the pairing exists to prevent.
	@command -v pnpm >/dev/null 2>&1 || { \
		echo "pnpm not found. It generates web/src/api/schema.d.ts from the snapshot; without it"; \
		echo "this target would refresh the snapshot alone and CI's web job would fail on the"; \
		echo "stale types. Install pnpm (corepack enable), or run the two steps by hand:"; \
		echo "  TESTING=1 $(PYTHON) scripts/generate_openapi.py > tests/snapshots/openapi.json"; \
		echo "  pnpm --dir web gen:api   # on a machine that has it, before committing"; \
		exit 1; \
	}
	@# Generate to a temp file first: the shell truncates a `>` target BEFORE
	@# running the command, so a generator that fails (a missing dep, an import
	@# error) left the committed snapshot empty — and the freshness test then
	@# reports the whole API as removed instead of the real problem.
	TESTING=1 $(PYTHON) scripts/generate_openapi.py > tests/snapshots/openapi.json.tmp
	mv tests/snapshots/openapi.json.tmp tests/snapshots/openapi.json
	pnpm --dir web install --frozen-lockfile --silent && pnpm --dir web gen:api
	@echo "Snapshot and SPA API types updated. Review diff and commit BOTH."

update-chat-frames:
	@command -v pnpm >/dev/null 2>&1 || { echo "pnpm not found: it generates web/src/api/chatFrames.d.ts from the snapshot. Install pnpm (corepack enable)."; exit 1; }
	$(PYTHON) scripts/generate_chat_frames_schema.py > tests/snapshots/chat_frames.json.tmp
	mv tests/snapshots/chat_frames.json.tmp tests/snapshots/chat_frames.json
	pnpm --dir web gen:frames
