# PostgreSQL e integración real (P2)

El job `PostgreSQL migrations and institution isolation` usa PostgreSQL 17 en un servicio desechable. Verifica el motor y la base conectados, aplica todas las migraciones en una base vacía y ejecuta pruebas de sesión y aislamiento. Las pruebas de cobertura del job original se mantienen. En una segunda base vacía (`aula_ci_upgrade`) reproduce el estado de migraciones publicado en `fc1794512c16e4457748dd561378d852ecec5402`, siembra dos instituciones y comprueba que la actualización conserva las filas y su pertenencia. La versión mayor y el SHA desplegado en producción aún deben confirmarse; la segunda prueba es un ensayo, no evidencia de compatibilidad con la instalación de producción.

## Preparar datos para el navegador

Usar PostgreSQL desechable, publicado solo en loopback, con un rol `aula_ci` y una base vacía `aula_ci_e2e_<identificador>`. En el backend, definir `DJANGO_SETTINGS_MODULE=config.settings.ci`, `CI_POSTGRES_DB`, `CI_POSTGRES_PORT`, `CI_POSTGRES_PASSWORD` y `CI_DJANGO_SECRET_KEY` (al menos 32 caracteres). Definir también `AULA_E2E_PASSWORD` con un valor efímero (al menos 20 caracteres) y `AULA_E2E_MANIFEST` con una ruta absoluta nueva fuera de ambos repositorios.

```powershell
uv sync --locked
uv run python manage.py migrate --noinput
uv run python manage.py migrate --check
uv run python manage.py shell -c "exec(open('scripts/seed_ci_e2e.py', encoding='utf-8').read())"
uv run python manage.py runserver 127.0.0.1:8010 --noreload
```

El manifiesto contiene únicamente los IDs, nombres y correos sintéticos; la contraseña no se escribe allí. No reutilizar servidores o bases ajenas. Al finalizar, detener el backend y eliminar únicamente la base y el manifiesto de esa ejecución.

## Ejecutar P2b en GitHub

El workflow manual `AulaAlDía E2E` se ejecuta en este repositorio privado, una vez que el archivo esté en la rama por defecto. Descarga de forma anónima el frontend público al SHA revisado en `FRONTEND_SHA`; para actualizarlo, revisar primero la revisión nueva. No enviar tokens ni código del backend al repositorio público. El workflow registra ambos SHA, crea datos sintéticos y no publica artefactos. No se dispara desde PRs, no despliega y no es un check obligatorio del frontend.
