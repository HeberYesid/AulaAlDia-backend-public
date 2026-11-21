# AulaAlDia Backend

Repositorio backend (Django 5.2 LTS + DRF) extraído desde el monorepo principal. El código operativo de backend vive aquí; el directorio `AulaAlDia/` conserva documentación y referencias históricas.

## Inicio rápido

Requisitos: Python 3.13 o superior y `uv`. Ejecuta los comandos desde la raíz de este componente. La configuración local usa SQLite por defecto; no necesitas un servidor MySQL para esta ruta.

```powershell
uv sync
# Solo si todavía no existe .env:
Copy-Item .env.example .env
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

Cuando necesites cobertura, ejecuta:

```powershell
uv run pytest --cov=. --cov-report=html --cov-report=term-missing --cov-fail-under=75
```

## Contribucion y GitHub Flow

Este repositorio usa GitHub Flow adaptado con rama base `main`.

- Flujo, convenciones y checklist: `CONTRIBUTING.md`
- Plantilla de PR: `.github/PULL_REQUEST_TEMPLATE.md`
- Plantillas de issues: `.github/ISSUE_TEMPLATE/`
