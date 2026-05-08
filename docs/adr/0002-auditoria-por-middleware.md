# 0002: Sistema de auditoría centralizado en Middleware

- **Estado:** Aceptada
- **Fecha:** 2026-05-08

## Contexto y Problema

En un sistema académico, la trazabilidad es crítica. Si una nota es cambiada, una asistencia borrada o un usuario modificado, los administradores del colegio necesitan saber exactamente **quién** lo hizo, **cuándo** y **qué** datos mandó.

Podríamos usar señales (`post_save`) de Django, herramientas como `django-simple-history`, o meter logs manuales en cada vista. Sin embargo, las señales no siempre tienen acceso al request HTTP (IP, User-Agent, Tenant real) y `django-simple-history` duplica el tamaño de la base de datos rápidamente.

## Decisión

Elegimos implementar la auditoría a nivel de red mediante un **Custom Middleware** (`TenantOperationAuditMiddleware`).

Este middleware intercepta cualquier request HTTP de tipo mutante (`POST`, `PUT`, `PATCH`, `DELETE`) al path `/api/` que devuelva un status code 2xx. Captura el payload JSON, lo sanitiza (oculta contraseñas y recorta strings inmensos), extrae el tenant del request, la IP, el usuario autenticado, y guarda un registro en la tabla `TenantOperationAudit`.

## Consecuencias

- ✅ **Positivo:** Desacoplamiento total. Las vistas DRF no necesitan saber que están siendo auditadas; su código queda limpio.
- ✅ **Positivo:** Al interceptar a nivel HTTP, tenemos contexto rico asegurado: IP, User-Agent, y Query Params.
- ✅ **Positivo:** Permite a los administradores institucionales ver un log completo de acciones en su panel.
- ❌ **Negativo:** Penalización de rendimiento en operaciones de escritura. Cada request mutante requiere un `INSERT` extra a la BD.
- ❌ **Negativo:** Si una mutación ocurre fuera del ciclo HTTP (por ejemplo, en un script de Celery, o por shell interactiva), no quedará auditada por este middleware.
