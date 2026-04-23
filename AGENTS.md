# Repository Guidelines

## How to Use This Guide

- Use this guide for all work inside `AulaAlDia-Backend/`.
- Keep tenant-aware and DRF-specific behavior aligned with the existing codebase.

## Tech Stack

- Python 3.13.
- Django 5.1 and Django REST Framework.
- `uv` for dependency management and command execution.
- `pytest` for automated testing.
- `ruff` for linting and fast code checks.

## Project Structure

- `accounts/` handles authentication, tenant resolution, permissions, and user utilities.
- `config/` contains project settings, URL routing, middleware, pagination, and exception handling.
- `courses/` contains the academic domain views, helpers, and shared scoping logic.
- `messaging/` provides messaging APIs and related domain logic.
- `notifications/` provides notification APIs and related domain logic.
- `scripts/` contains helper scripts for maintenance and automation.
- `manage.py` is the Django entry point.
- `conftest.py` and `pytest.ini` define shared test configuration.

## QA Checklist

- Run `uv run ruff check .` before sending backend changes.
- Run `uv run python manage.py check` to catch Django configuration issues.
- Run `uv run pytest` for the touched area or the full suite when needed.
- Verify tenant-aware queries still scope data correctly.
- Verify permission checks and validation errors still behave as expected.
- Add or update tests for the behavior you changed.
- Review the diff for accidental changes outside the intended app or helper.

## Naming Conventions

- Use `snake_case` for modules, files, functions, variables, and helper methods.
- Use `PascalCase` for classes, serializers, view classes, and test case classes.
- Use `UPPER_SNAKE_CASE` for constants and settings-like values.
- Keep Django app names lowercase and domain-oriented.
- Name tests with a `test_*.py` pattern and prefer descriptive behavior-based test names.
- Keep view, serializer, and model names aligned with the domain they represent.

## Useful Skills

| Skill | Use when |
| --- | --- |
| `django-expert` | Models, views, serializers, APIs, auth, ORM, migrations |
| `django-patterns` | DRF architecture, caching, middleware, production patterns |
| `django-tdd` | Tests, fixtures, factories, API coverage |
| `django-verification` | Linting, checks, test and release validation |
| `django-security` | Auth, permissions, CSRF, injection, secure defaults |

## Build, lint, and test commands

```powershell
cd AulaAlDia-Backend
uv sync
uv run ruff check .
uv run python manage.py check
uv run pytest
```

## Single Test Examples

```powershell
cd AulaAlDia-Backend
uv run pytest accounts/tests/test_api.py
uv run pytest accounts/tests/test_api.py::TestLogin::test_login_success
```

## High-Level Architecture

- `config/urls.py` mounts the API entry points.
- `accounts/` handles authentication, tenant resolution, permissions, and user utilities.
- `courses/` contains the academic domain views, helpers, and shared scoping logic.
- `notifications/` and `messaging/` provide the notification and messaging APIs.
- `config/` holds settings, pagination, and exception handling.

## Key Codebase Conventions

- Always resolve tenant context through `accounts/tenant_context.py`.
- Keep querysets scoped through shared helpers in `courses/views/helpers.py`.
- Reuse permission classes and validators instead of duplicating checks in views.
- Use `uv run` for checks, tests, and management commands.
- Prefer small, focused changes and add or update tests near the behavior you touch.
- Avoid introducing new dependencies unless they solve a real backend need.

## CRITICAL RULES - NON-NEGOTIABLE

- Never bypass tenant resolution, permission checks, or queryset scoping helpers.
- Never ship a backend change without the smallest relevant validation step.
- Prefer focused edits that stay inside the owning Django app or shared helper.
- Do not introduce a new dependency unless the existing stack cannot solve the problem.
- Keep commands, tests, and examples aligned with `uv run` and the current project layout.

## Auto-invoke Skills

| Action | Skill |
| --- | --- |
| Creating or modifying models, views, serializers, or APIs | `django-expert` |
| Implementing DRF patterns, filters, permissions, or architecture changes | `django-patterns` |
| Writing or updating backend tests | `django-tdd` |
| Running verification before merge | `django-verification` |
| Working on auth, permissions, or security-sensitive logic | `django-security` |
