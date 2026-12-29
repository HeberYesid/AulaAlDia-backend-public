# AulaAlDia Backend

Backend de AulaAlDia con Django 5.2 LTS y Django REST Framework.

Esta copia conserva el historial del backend con datos privados retirados.
Los identificadores de los commits cambiaron y las firmas originales no se conservan.
Usa la versión actual para las pruebas locales.

**Todos los derechos reservados.** Consulta el [aviso de derechos](LICENSE).
El historial incluye `wait-for-it.sh`, distribuido bajo su [licencia MIT](LICENSE-wait-for-it).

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

## Datos de demostración

Usa una base SQLite local y desechable con `DJANGO_ENV=local` y depuración activa.
Ejecuta `uv run python manage.py seed_demo`. Cada ejecución deshabilita las
contraseñas de las cuentas de demostración. Para iniciar sesión, asigna una
contraseña única con `uv run python manage.py changepassword <usuario>`.
El comando cancela todos los cambios si una cuenta pertenece a otra institución.

Si usaste una versión anterior en un entorno compartido, revisa esas cuentas,
desactívalas y revoca sus sesiones. Actualizar el código no modifica cuentas existentes.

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
