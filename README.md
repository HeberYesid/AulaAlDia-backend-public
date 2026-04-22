# AulaAlDia Backend

Repositorio backend (Django + DRF) extraido desde el monorepo principal.

## Setup rapido

```powershell
uv sync
copy .env.example .env
uv run python manage.py migrate
uv run python manage.py runserver
```

API local: http://127.0.0.1:8000

## Quality gate

```powershell
uv run ruff check .
uv run python manage.py check
uv run pytest
```

## Contribucion y GitHub Flow

Este repositorio usa GitHub Flow adaptado con rama base `main`.

- Flujo, convenciones y checklist: `CONTRIBUTING.md`
- Plantilla de PR: `.github/PULL_REQUEST_TEMPLATE.md`
- Plantillas de issues: `.github/ISSUE_TEMPLATE/`
