# 0001: Multi-Tenancy mediante Foreign Key (Shared DB)

- **Estado:** Aceptada
- **Fecha:** 2026-05-08

## Contexto y Problema

AulaAlDía es un SaaS B2B educativo donde múltiples colegios (tenants) usan la plataforma. Necesitamos una forma de aislar los datos de cada institución para evitar filtraciones (que el colegio A vea las notas del colegio B). 

Las opciones clásicas para SaaS en Django son:
1. **Database-per-tenant:** Una base de datos física por colegio.
2. **Schema-per-tenant:** Una base de datos, pero un esquema distinto por colegio (usando `django-tenant-schemas`).
3. **Shared Database, Shared Schema:** Todos los datos en las mismas tablas, separados por una Foreign Key a `Tenant`.

## Decisión

Elegimos **Shared Database, Shared Schema (FK por Tenant)**.

En cada request, el frontend envía un header `X-Tenant-ID`. El backend resuelve este tenant en `accounts/tenant_context.py` y luego todas las vistas de DRF obligatoriamente filtran sus querysets (`QuerySet.filter(tenant=resolved_tenant)`).

## Consecuencias

- ✅ **Positivo:** Infraestructura extremadamente barata y simple de escalar. No hay que crear BDs ni esquemas nuevos al registrar un colegio.
- ✅ **Positivo:** Las migraciones de Django se corren una sola vez y aplican a todos los tenants.
- ✅ **Positivo:** Permite tener un rol de `GlobalAdmin` que puede acceder a cualquier colegio fácilmente cambiando el contexto de su query.
- ❌ **Negativo:** Riesgo de "data leak" si a un desarrollador se le olvida aplicar el filtro `.filter(tenant=tenant)` en una consulta nueva.
- ⚠️ **Mitigación:** Esto se mitiga exigiendo strict code reviews y usando helpers de vistas base en `courses/views/helpers.py` que siempre retornan el queryset pre-filtrado.
