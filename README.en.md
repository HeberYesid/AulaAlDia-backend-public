# AulaAlDia · Backend

Django REST API for a school portal. Teachers, students, guardians and administrators use role-specific features for courses, enrollment, timetables and grades. The backend resolves the active institution and scopes academic data before returning it.

[Español and architecture diagram](README.md#arquitectura) · [React frontend](https://github.com/HeberYesid/AulaAlDia-frontend) · [Technical docs (Spanish)](docs/README.md)

## Demo and deployment status

This React and Django walkthrough uses synthetic data in local SQLite. It shows the teacher dashboard, subjects and messages. For the recording, the sample subjects were also assigned to class 10-A in the curriculum.

[Watch the video (WebM)](https://github.com/HeberYesid/AulaAlDia-frontend/blob/main/docs/demo/walkthrough.webm) · [View screenshots](https://github.com/HeberYesid/AulaAlDia-frontend/blob/main/README.en.md#recorded-local-demo) · [Run the demo](#run-a-local-demo)

On December 31, 2026, the Render URL used by Vercel returned HTTP 503 on /health/ and /api/docs/ with Render's startup screen. Reviewing the service and its logs requires a Render login. The [repository Blueprint](render.yaml) points to a subdirectory from an earlier repository layout and lists the old Vercel origin. Use the local demo to try the app while the hosted deployment is being investigated.

## What to review

| Design decision | Code and evidence |
| --- | --- |
| Share a database and scope records by institution. This keeps migrations centralized and makes server-side query scoping essential. | [Tenant context](accounts/tenant_context.py) · [Isolation tests](courses/tests/test_tenant_isolation.py) · [Architecture decision](docs/adr/0001-multi-tenancy-por-fk.md) |
| Apply role permissions to teacher attendance. Teachers can review their own history, and administrators can review their institution. Repeated clock-in keeps the existing open record. | [Attendance view](courses/views/teacher_attendance.py) · [API tests](courses/tests/test_teacher_attendance.py) |
| Record changes with the actor, institution and operation. The audit middleware redacts sensitive fields. | [Audit design](docs/08-auditing.md) · [Audit tests](accounts/tests/test_tenant_operation_audit.py) |

## Run a local demo

Use Python 3.13 and uv. From a clone of this repository, start Django with the default local SQLite settings.

```bash
uv sync --locked
uv run python manage.py migrate
uv run python manage.py runserver
```

Open [health](http://127.0.0.1:8000/health/) or [Swagger UI](http://127.0.0.1:8000/api/docs/). For authenticated routes, use a disposable local SQLite database with debug enabled. Set `DJANGO_ENV=local` (`$env:DJANGO_ENV = "local"` in PowerShell or `export DJANGO_ENV=local` in Bash) and run the following in a second terminal.

```bash
uv run python manage.py seed_demo
uv run python manage.py changepassword profesor@demo.com
```

Set your own demo password, then call `POST /api/v1/auth/login/` in Swagger. Use the returned `access` token in **Authorize**. Seeding again disables the demo passwords, so set the password again afterward.

## Tests and CI

```bash
uv run ruff check .
uv run python manage.py check
uv run pytest
```

[Backend CI](https://github.com/HeberYesid/AulaAlDia-backend-public/actions/workflows/ci.yml) defines lint, dependency audit, production settings checks, migrations, pytest with a 75% coverage floor, and PostgreSQL migration and isolation checks. The [manual browser workflow](https://github.com/HeberYesid/AulaAlDia-backend-public/actions/workflows/aula-e2e.yml) pairs a pinned frontend revision with a disposable Django and PostgreSQL setup. GitHub Actions is disabled in the public backend repository. Use the local guide to reproduce the tests. See the [testing guide](docs/09-testing.md) for targeted commands.

## Scope

This public portfolio copy has a rewritten history to remove private data. Commit IDs and original signatures changed. SQLite is for local exploration. Use the [PostgreSQL guide](docs/ci-postgresql.md) to rehearse migrations and tenant isolation on PostgreSQL. See the [rights notice](LICENSE) for terms.
