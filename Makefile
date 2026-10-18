.PHONY: up build down hooks test f-test

up:
	docker compose up -d

build:
	docker compose up --build -d

down:
	docker compose down

logs:
	docker compose logs -f

lint:
	cd backend && uv run ruff check --fix . && uv run black .

hooks:
	git config core.hooksPath .githooks


test:
	cd backend && uv run pytest

f-test:
	docker compose exec frontend npm test
