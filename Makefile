.PHONY: dev test lint build up down logs

dev:
	uvicorn backend.app.main:app --reload --host 0.0.0.0 --port 8088

test:
	pytest backend/tests
	cd frontend && npm test -- --run

lint:
	ruff check backend
	ruff format --check backend
	cd frontend && npm run typecheck

build:
	docker compose build

up:
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f app
