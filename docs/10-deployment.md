# 10. Despliegue

## Entornos

| Entorno | Variable | Settings | BD | Cache | Storage |
|---------|----------|----------|----|----|---------|
| **Local** | `DJANGO_ENV=local` | `config/settings/local.py` | SQLite | LocMem | Filesystem |
| **Producción** | `DJANGO_ENV=production` | `config/settings/production.py` | PostgreSQL | Redis | Cloudflare R2 |

---

## Variables de Entorno (Producción)

### Requeridas

| Variable | Ejemplo | Descripción |
|----------|---------|-------------|
| `DJANGO_SECRET_KEY` | `super-secret-key-...` | Clave secreta de Django (mín. 50 chars) |
| `DJANGO_ENV` | `production` | Activa settings de producción |
| `DJANGO_ALLOWED_HOSTS` | `aulaaldia.com,api.aulaaldia.com` | Hosts permitidos |
| `DATABASE_URL` | `postgresql://user:pass@host/db` | URL de PostgreSQL |
| `CORS_ALLOWED_ORIGINS` | `https://aulaaldia.com` | Orígenes CORS |
| `FRONTEND_URL` | `https://aulaaldia.com` | Para links en emails |

### Object Storage (R2/S3)

| Variable | Descripción |
|----------|-------------|
| `USE_R2` | `True` para activar R2 |
| `AWS_ACCESS_KEY_ID` | API key de R2/S3 |
| `AWS_SECRET_ACCESS_KEY` | Secret de R2/S3 |
| `AWS_STORAGE_BUCKET_NAME` | Nombre del bucket |
| `AWS_S3_ENDPOINT_URL` | Endpoint de Cloudflare R2 |

### Email

| Variable | Descripción |
|----------|-------------|
| `EMAIL_PROVIDER_ORDER` | Orden de failover (ej. `brevo,resend,mailersend,mailtrap,django`) |
| `BREVO_API_KEY` | API key de Brevo |
| `RESEND_API_KEY` | API key de Resend |
| `MAILERSEND_API_KEY` | API key de MailerSend |
| `MAILTRAP_API_TOKEN` | Token de Mailtrap |

### Cache

| Variable | Descripción |
|----------|-------------|
| `REDIS_URL` | URL de Redis (ej. `redis://host:6379/0`) |

### Seguridad (producción)

| Variable | Default (prod) | Descripción |
|----------|---------------|-------------|
| `SECURE_SSL_REDIRECT` | `True` | Forzar HTTPS |
| `CSP_ALLOW_UNSAFE_INLINE_SCRIPTS` | `False` | Inline scripts en CSP |

---

## Archivos de Deploy

### `Procfile` (Railway / Heroku)

```
web: gunicorn config.wsgi --config gunicorn.conf.py
```

### `gunicorn.conf.py`

Configuración de Gunicorn con workers, timeouts, y logging. Verifica el archivo para ajustar workers según el plan de hosting.

### `build.sh`

Script de build que ejecuta:
1. `uv sync` — Instalar dependencias
2. `python manage.py collectstatic --noinput` — Recopilar archivos estáticos
3. `python manage.py migrate` — Aplicar migraciones

### `start.sh`

Script de arranque que ejecuta Gunicorn con la configuración definida.

### `render.yaml`

Configuración declarativa para deploy en Render:
- Tipo: Web Service
- Build: `build.sh`
- Start: `start.sh`
- Health check path: `/health/`

---

## Pipeline de Deploy

```mermaid
graph LR
    A["Push a main"] --> B["CI/CD"]
    B --> C["build.sh"]
    C --> D["uv sync"]
    D --> E["collectstatic"]
    E --> F["migrate"]
    F --> G["gunicorn start"]
    
    subgraph "Checks pre-deploy"
        H["ruff check ."]
        I["python manage.py check"]
        J["pytest"]
    end
    
    A --> H --> I --> J --> C
```

### Checklist Pre-Deploy

```powershell
# 1. Lint
uv run ruff check .

# 2. Django checks
uv run python manage.py check --deploy

# 3. Tests
uv run pytest

# 4. Migraciones pendientes
uv run python manage.py showmigrations --list | findstr "\[ \]"
```

---

## Arquitectura de Producción

```mermaid
graph TB
    subgraph "Internet"
        CLIENT["Browser / Mobile"]
    end
    
    subgraph "CDN / Reverse Proxy"
        CDN["Railway / Render<br/>(HTTPS termination)"]
    end
    
    subgraph "Application"
        GUN["Gunicorn<br/>(N workers)"]
        WN["WhiteNoise<br/>(static files)"]
    end
    
    subgraph "Data"
        PG[(PostgreSQL)]
        REDIS[(Redis)]
        R2["Cloudflare R2<br/>(media)"]
    end
    
    subgraph "Email"
        E1["Brevo"]
        E2["Resend"]
        E3["MailerSend"]
        E4["Mailtrap"]
    end
    
    CLIENT --> CDN --> GUN
    GUN --> WN
    GUN --> PG
    GUN --> REDIS
    GUN --> R2
    GUN --> E1 & E2 & E3 & E4
```

---

## Static Files

En producción, los archivos estáticos son servidos por **WhiteNoise** directamente desde Gunicorn (sin necesidad de Nginx):

```python
MIDDLEWARE = [
    # ...
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # ...
]
```

`collectstatic` recopila archivos de todas las apps en `STATIC_ROOT = BASE_DIR / "staticfiles"`.

---

## Health Check

```
GET /health/ → 200 "OK"
```

Usado por plataformas de hosting para verificar que la app está corriendo. No requiere autenticación.

---

## Bases de Datos

### PostgreSQL (Producción)

Configurado vía `DATABASE_URL` usando `dj-database-url`:

```python
DATABASES = {
    "default": dj_database_url.config(default=os.getenv("DATABASE_URL"))
}
```

### SQLite (Desarrollo)

Fallback local cuando no hay `DATABASE_URL`:

```python
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}
```

### MySQL (Opcional)

Soporte vía `pymysql` (extra dependency):

```python
# .env
USE_MYSQL=True
```

---

## Troubleshooting Común

| Problema | Solución |
|----------|---------|
| `ImproperlyConfigured: DJANGO_SECRET_KEY` | Definir `DJANGO_SECRET_KEY` en `.env` |
| Static files 404 | Correr `collectstatic` |
| Migrations out of sync | `python manage.py migrate` |
| CORS errors | Verificar `CORS_ALLOWED_ORIGINS` |
| Email no llega | Verificar API keys de proveedores y `EMAIL_PROVIDER_ORDER` |
| Rate limiting en tests | Se desactiva automáticamente en pytest |
| R2 upload falla | Verificar `AWS_*` credentials y `USE_R2=True` |
