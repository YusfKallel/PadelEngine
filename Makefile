.PHONY: help dev build up down logs shell db-migrate db-generate test lint

help:
	@echo "PadelEngine — Available Commands"
	@echo "================================"
	@echo "  make dev          Start development environment"
	@echo "  make build        Build all Docker images"
	@echo "  make up           Start all services"
	@echo "  make down         Stop all services"
	@echo "  make logs         Tail all service logs"
	@echo "  make shell        Open shell in API container"
	@echo "  make db-migrate   Run database migrations"
	@echo "  make db-generate  Generate Prisma client"
	@echo "  make test         Run tests"
	@echo "  make lint         Run linter"
	@echo "  make setup        Initial project setup"
	@echo "  make download-models  Download CV model weights"
	@echo "  make worker-cv    Start CV Celery worker"
	@echo "  make worker-io    Start IO Celery worker"
	@echo "  make flower       Start Celery Flower UI"
	@echo "  make redis        Start Redis only"
	@echo "  make rabbitmq     Start RabbitMQ only"

setup:
	@echo "Setting up PadelEngine..."
	cp .env.example .env
	@echo "⚠️  Please edit .env and update all CHANGE_ME values before continuing"
	@echo "Setup complete!"

download-models:
	@echo "Downloading CV models..."
	cd backend && python scripts/download_models.py

build:
	docker compose build

up:
	docker compose up -d

dev:
	docker compose up -d postgres redis rabbitmq minio
	@echo "⏳ Waiting for services to be healthy..."
	@sleep 5
	cd backend && uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

down:
	docker compose down

down-volumes:
	docker compose down -v

logs:
	docker compose logs -f

logs-api:
	docker compose logs -f api

logs-worker:
	docker compose logs -f worker-cv worker-io

shell:
	docker compose exec api /bin/bash

db-generate:
	cd backend && python -m prisma generate

db-migrate:
	cd backend && python -m prisma migrate deploy

db-push:
	cd backend && python -m prisma db push

db-shell:
	docker compose exec postgres psql -U padelengine -d padelengine

redis-shell:
	docker compose exec redis redis-cli -a $$REDIS_PASSWORD

redis:
	docker compose up -d redis

rabbitmq:
	docker compose up -d rabbitmq

test:
	cd backend && python -m pytest tests/ -v --cov=app --cov-report=term-missing

lint:
	cd backend && ruff check app/ && mypy app/ --ignore-missing-imports

format:
	cd backend && black app/ && ruff --fix app/

worker-cv:
	cd backend && celery -A app.workers.celery_app:celery_app worker \
		--loglevel=info --queues=cv_pipeline --concurrency=1 --pool=solo

worker-io:
	cd backend && celery -A app.workers.celery_app:celery_app worker \
		--loglevel=info --queues=io_tasks --concurrency=4

flower:
	cd backend && celery -A app.workers.celery_app:celery_app flower --port=5555

generate-secret:
	@python3 -c "import secrets; print(secrets.token_urlsafe(48))"
