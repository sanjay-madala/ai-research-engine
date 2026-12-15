.PHONY: install db-up db-down verify verify-backend verify-web

install:
	cd backend && uv sync
	cd web && npm ci

db-up:
	docker compose up -d --wait db minio

db-down:
	docker compose down

verify: verify-backend verify-web

verify-backend:
	cd backend && uv run ruff check app tests && uv run mypy app && uv run pytest

verify-web:
	cd web && npm run typecheck && npm test -- --run && npm run build
