# 2. Guía de Inicio Rápido

## Prerrequisitos

| Herramienta | Versión mínima | Instalación |
|-------------|---------------|-------------|
| Python | 3.13+ | [python.org](https://python.org) |
| uv | latest | `pip install uv` o `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| Git | 2.x | [git-scm.com](https://git-scm.com) |

> **Nota**: Redis y PostgreSQL son opcionales para desarrollo local. El proyecto usa SQLite y LocMem cache por defecto.

## 1. Clonar el repositorio

```bash
git clone <repo-url>
cd AulaAlDia-Backend
```

## 2. Instalar dependencias

```powershell
uv sync
```

Esto crea el entorno virtual `.venv/` e instala todas las dependencias (producción + dev).

## 3. Configurar variables de entorno

```powershell
# Copiar la plantilla
cp .env.example .env

# Editar .env con tus valores
# Al mínimo necesitás:
#   DJANGO_SECRET_KEY=cualquier-string-largo-secreto
#   DJANGO_DEBUG=True
```

### Variables clave

| Variable | Requerida | Default | Descripción |
|----------|-----------|---------|-------------|
| `DJANGO_SECRET_KEY` | ✅ | — | Clave secreta de Django |
| `DJANGO_DEBUG` | No | `True` | Modo debug |
| `DJANGO_ALLOWED_HOSTS` | No | `localhost,127.0.0.1` | Hosts permitidos |
| `DB_NAME` | No | `aulaaldia` | Nombre de la BD |
| `FRONTEND_URL` | No | `http://localhost:5173` | URL del frontend (para links en emails) |
| `CORS_ALLOWED_ORIGINS` | No | `http://localhost:5173` | Orígenes CORS |
| `RATELIMIT_ENABLE` | No | `True` | Activar rate limiting |

> Consultá `.env.example` para la lista completa de variables disponibles.

## 4. Aplicar migraciones

```powershell
uv run python manage.py migrate
```

## 5. Crear un superusuario

```powershell
uv run python manage.py createsuperuser
```

## 6. Correr el servidor de desarrollo

```powershell
uv run python manage.py runserver
```

El servidor arranca en `http://127.0.0.1:8000/`.

## 7. Verificar que funciona

| URL | Qué ves |
|-----|---------|
| `http://127.0.0.1:8000/` | JSON de bienvenida con endpoints disponibles |
| `http://127.0.0.1:8000/health/` | `OK` (health check) |
| `http://127.0.0.1:8000/api/docs/` | Swagger UI interactivo |
| `http://127.0.0.1:8000/admin/` | Panel de administración Django |

## Comandos del día a día

```powershell
# Lint
uv run ruff check .

# Validación de configuración Django
uv run python manage.py check

# Correr tests
uv run pytest

# Correr un archivo de tests específico
uv run pytest accounts/tests/test_api.py

# Correr un test específico
uv run pytest accounts/tests/test_api.py::TestLogin::test_login_success

# Generar reporte de cobertura
uv run pytest --cov
```

## Estructura de Entornos

```mermaid
graph LR
    A[".env"] --> B["config/settings/__init__.py"]
    B -->|DJANGO_ENV=local| C["config/settings/local.py"]
    B -->|DJANGO_ENV=production| D["config/settings/production.py"]
    C --> E["config/settings/base.py"]
    D --> E
```

- **`base.py`**: Configuración compartida (apps, middleware, JWT, logging, etc.)
- **`local.py`**: DEBUG=True, SQLite, CORS permisivo, email console
- **`production.py`**: PostgreSQL, HTTPS forzado, cookies seguras, S3/R2 storage
