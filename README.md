# AulaAlDia · Backend

[English](README.en.md)

API de gestión académica para instituciones educativas. Cada institución administra sus cursos, matrículas, horarios y calificaciones. Docentes, estudiantes, tutores y administradores acceden a funciones distintas según su rol.

**Stack:** Python 3.13 · Django 5.2 LTS · Django REST Framework · PostgreSQL · pytest

[Caso de estudio](https://github.com/HeberYesid/HeberYesid/blob/main/casos/aula-al-dia.md) · [Frontend en React](https://github.com/HeberYesid/AulaAlDia-frontend) · [Documentación técnica](docs/README.md)

## Demo y estado del despliegue

Recorrido de React y Django con datos ficticios en SQLite local. Muestra el panel docente, las materias y los mensajes. Para la grabación, las materias ficticias también se asignaron al curso 10-A en la malla curricular.

[Ver video (WebM)](https://github.com/HeberYesid/AulaAlDia-frontend/blob/main/docs/demo/walkthrough.webm) · [Ver capturas](https://github.com/HeberYesid/AulaAlDia-frontend#demo-local-grabada) · [Ejecutar la demo](#probar-con-datos-de-demostración)

El 31 de diciembre de 2026, la URL de Render que usa Vercel devolvió HTTP 503 en /health/ y /api/docs/ con la pantalla de arranque de Render. El panel de Render requiere iniciar sesión para revisar el servicio y sus registros. El [Blueprint del repositorio](render.yaml) apunta a un subdirectorio de la estructura anterior y declara el origen antiguo de Vercel. La demo local sirve para probar la aplicación mientras se revisa el despliegue.

## Arquitectura

```mermaid
flowchart LR
    UI["Frontend React / Cliente API"] --> API["Django REST Framework"]
    API --> Scope["Autenticación, permisos y contexto de institución"]
    Scope --> Domain["Cursos, matrículas, horarios y calificaciones"]
    Domain --> DB["ORM de Django → SQLite local o PostgreSQL"]
    API --> Audit["Middleware de auditoría"]
    Audit --> DB
```

La base compartida simplifica las migraciones. El aislamiento depende de resolver la institución activa y filtrar las consultas en el servidor. El [ADR de aislamiento](docs/adr/0001-multi-tenancy-por-fk.md) explica el costo de esta decisión.

## Qué mirar en el código

| Decisión | Dónde verla |
| --- | --- |
| **Separar los datos por institución.** La API resuelve la institución activa y filtra las consultas del dominio académico antes de devolver datos. | [Contexto de institución](accounts/tenant_context.py) · [Pruebas de aislamiento](courses/tests/test_tenant_isolation.py) |
| **Aplicar permisos por rol.** En el registro de jornada docente, el docente consulta su propio historial y administración puede revisar el de su institución. Repetir el registro de entrada conserva la jornada abierta. | [Vista de jornadas](courses/views/teacher_attendance.py) · [Pruebas de la API](courses/tests/test_teacher_attendance.py) |
| **Dejar rastro de las operaciones.** La auditoría guarda el actor, la institución y el tipo de operación, con los campos sensibles redactados. | [Diseño de auditoría](docs/08-auditing.md) · [Pruebas de auditoría](accounts/tests/test_tenant_operation_audit.py) |

Consulta las [decisiones de arquitectura](docs/adr/README.md) para ver cómo se eligieron estos enfoques.

## Ejecutar en local

Instala Python 3.13 y `uv`. La configuración local usa SQLite por defecto.

```text
git clone https://github.com/HeberYesid/AulaAlDia-backend-public.git
cd AulaAlDia-backend-public
uv sync --locked
uv run python manage.py migrate
uv run python manage.py runserver
```

Abre [Swagger UI](http://127.0.0.1:8000/api/docs/) para explorar la API o [el endpoint de salud](http://127.0.0.1:8000/health/) para comprobar que responde.

### Probar con datos de demostración

Usa una base SQLite local y desechable con la depuración activa. Define `DJANGO_ENV=local` en la terminal. En PowerShell usa `$env:DJANGO_ENV = "local"`. En Bash o Zsh usa `export DJANGO_ENV=local`.

```text
uv run python manage.py seed_demo
uv run python manage.py changepassword profesor@demo.com
```

El comando crea una institución con usuarios, materias y matrículas ficticias. Define una contraseña única cuando se te pida. Cada ejecución de `seed_demo` vuelve a deshabilitar las contraseñas de demostración. En Swagger, inicia sesión con `POST /api/v1/auth/login/` y usa el token `access` en **Authorize** para probar las rutas protegidas.

## Verificar el proyecto

```text
uv run ruff check .
uv run python manage.py check
uv run pytest
```

[Backend CI](https://github.com/HeberYesid/AulaAlDia-backend-public/actions/workflows/ci.yml) define lint, auditoría de dependencias, verificación de ajustes de producción, migraciones y una cobertura mínima del 75 %. También comprueba migraciones y aislamiento de instituciones en PostgreSQL. El [workflow manual de navegador](https://github.com/HeberYesid/AulaAlDia-backend-public/actions/workflows/aula-e2e.yml) combina una revisión fija del frontend con Django y PostgreSQL desechables. GitHub Actions está desactivado en la copia pública del backend. Para reproducir las pruebas, sigue la guía local.

Consulta la [guía de pruebas](docs/09-testing.md) para ejecutar grupos específicos y generar cobertura. El [flujo de contribución](CONTRIBUTING.md) documenta las convenciones del repositorio.

## Licencia y seguridad

Esta copia pública para portafolio tiene un historial reescrito para retirar datos privados. La reescritura cambió los identificadores de los commits y retiró las firmas originales de la copia. Usa la versión actual para las pruebas locales.

Todos los derechos reservados. Consulta el [aviso de derechos](LICENSE). El historial incluye `wait-for-it.sh`, distribuido bajo su [licencia MIT](LICENSE-wait-for-it). Usa el [formulario privado de GitHub](https://github.com/HeberYesid/AulaAlDia-backend-public/security/advisories/new) para reportar vulnerabilidades.
