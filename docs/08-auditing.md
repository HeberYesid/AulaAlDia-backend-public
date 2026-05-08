# 8. Auditoría y Observabilidad

## Visión General

AulaAlDía implementa un sistema de auditoría multicapa que registra **toda operación mutante** (POST, PUT, PATCH, DELETE) con contexto completo de tenant, usuario, IP y payload sanitizado.

```mermaid
graph TB
    subgraph "Request Pipeline"
        REQ["Request HTTP"] --> MW1["CorsMiddleware"]
        MW1 --> MW2["SecurityMiddleware"]
        MW2 --> MW3["CSPMiddleware"]
        MW3 --> MW4["AuthenticationMiddleware"]
        MW4 --> MW5["TenantOperationAuditMiddleware"]
        MW5 --> MW6["ApiRequestObservabilityMiddleware"]
        MW6 --> VIEW["View DRF"]
        VIEW --> RES["Response"]
    end

    MW5 -->|"Operaciones mutantes"| AUD["TenantOperationAudit<br/>(tabla de BD)"]
    MW6 -->|"Todas las requests /api/"| LOG["aulaaldia.api<br/>(structured log)"]
```

---

## Modelos de Auditoría

### `TenantOperationAudit` — Auditoría Principal

Registra cada operación mutante exitosa (2xx/3xx) con contexto completo.

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `actor` | FK → User | Quién ejecutó la operación |
| `actor_email` | Email | Email del actor (denormalizado) |
| `tenant` | FK → Tenant | En qué institución ocurrió |
| `category` | Choice | `ACADEMIC`, `USER_MANAGEMENT`, `ACCESS`, `CONFIGURATION`, `MESSAGING`, `OTHER` |
| `action` | CharField | Ej: `SUBJECT_CREATED`, `ENROLLMENT_UPDATED`, `TENANT_SWITCH` |
| `summary` | CharField | Resumen humano: "Creó materia", "Actualizó una matrícula" |
| `method` | CharField | `POST`, `PUT`, `PATCH`, `DELETE` |
| `path` | CharField | URL del request |
| `view_name` | CharField | Nombre de la vista DRF |
| `target_type` | CharField | Tipo de recurso: `subject`, `exercise`, `user`, etc. |
| `target_id` | CharField | ID del recurso afectado |
| `status_code` | Integer | HTTP status code |
| `metadata` | JSONField | Payload sanitizado + query params + route kwargs |
| `ip_address` | GenericIPAddress | IP del cliente |
| `user_agent` | TextField | User-Agent del navegador |
| `created_at` | DateTime | Timestamp |

**Indexes optimizados:**
- `(tenant, created_at)` — listado cronológico por institución
- `(category, created_at)` — filtro por categoría
- `(action, created_at)` — búsqueda por tipo de acción

### `TenantAccessAudit` — Login/Logout

| Campo | Descripción |
|-------|-------------|
| `user` | Quién inició/cerró sesión |
| `tenant` | En qué institución |
| `action` | `LOGIN` o `LOGOUT` |
| `ip_address` | IP del cliente |
| `user_agent` | Navegador |
| `created_at` | Cuándo |

### `GlobalSupportAccessAudit` — Soporte Global

| Campo | Descripción |
|-------|-------------|
| `user` | Admin global |
| `action` | `ACTIVATE`, `EXTEND`, `REVOKE` |
| `reason` | Motivo del acceso |
| `previous_expires_at` / `new_expires_at` | Cambio de expiración |
| `ip_address` / `user_agent` | Contexto de red |

### `TenantCommercialAudit` — Cambios Comerciales

| Campo | Descripción |
|-------|-------------|
| `actor` | Quién hizo el cambio |
| `tenant` | Tenant afectado |
| `reason` | Motivo del cambio |
| `previous_data` / `new_data` | JSON con el before/after del plan y cuotas |

---

## Middleware de Auditoría

### `TenantOperationAuditMiddleware`

```python
# accounts/middleware.py
class TenantOperationAuditMiddleware:
    def __call__(self, request):
        response = self.get_response(request)
        record_tenant_operation(request, response)  # Post-response
        return response
```

**¿Qué registra?**
- Solo métodos mutantes: `POST`, `PUT`, `PATCH`, `DELETE`
- Solo paths que empiezan con `/api/v1/` o `/api/`
- Solo respuestas exitosas (200 ≤ status < 400)
- Excluye: token refresh y consulta de auditorías

**Sanitización de payload:**
- Contraseñas, tokens, códigos de invitación → `[redacted]`
- Strings largos (>500 chars) → truncados con `...[truncated]`
- Nesting máximo: 4 niveles de profundidad
- Files: solo nombre y tamaño (no contenido)

### `ApiRequestObservabilityMiddleware`

Registra **todas** las requests a `/api/` con métricas de rendimiento:

```python
# Log structurado
api_logger.log(
    level,
    "%s %s -> %s (%dms)",
    request.method, request.path, status_code, elapsed_ms,
    extra={
        "event": "api_request" | "api_request_slow" | "api_request_error",
        "latency_ms": elapsed_ms,
        "user_id": user_id,
        "user_role": user_role,
        "user_tenant_id": user_tenant_id,
        "header_tenant_id": header_tenant_id,
    }
)
```

**Configuración:**

| Variable | Default | Descripción |
|----------|---------|-------------|
| `API_REQUEST_LOGGING_ENABLED` | `True` | Activar/desactivar logging |
| `API_SLOW_REQUEST_THRESHOLD_MS` | `800` | Umbral de request lenta (ms) |
| `API_LOG_LEVEL` | `INFO` | Nivel del logger `aulaaldia.api` |

---

## Pipeline de Resolución de Audit Tenant

```mermaid
flowchart TD
    A["record_tenant_operation()"] --> B{"Header<br/>X-Tenant-ID?"}
    B -->|Sí| C["resolve_request_tenant()"]
    C --> D{"Tenant<br/>encontrado?"}
    D -->|Sí| Z["✅ Usar tenant"]
    D -->|No| E
    B -->|No| E{"Route kwarg<br/>tenant_id?"}
    E -->|Sí| F["Buscar por public_id"]
    F --> G{"Activo?"}
    G -->|Sí| Z
    G -->|No| H
    E -->|No| H{"Payload<br/>tenant_id?"}
    H -->|Sí| F
    H -->|No| I["resolve_active_tenant()"]
    I --> J{"Tenant<br/>resuelto?"}
    J -->|Sí| Z
    J -->|No| K["❌ No registrar"]
```

---

## Logging Estructurado

### Loggers configurados

| Logger | Handler | Nivel | Propósito |
|--------|---------|-------|-----------|
| `django` | `console` | `LOG_LEVEL` | Logs generales de Django |
| `aulaaldia.audit` | `audit_console` | `AUDIT_LOG_LEVEL` | Audit trail |
| `aulaaldia.api` | `audit_console` | `API_LOG_LEVEL` | Request observability |

### Formato de log

```
# standard (django)
2026-05-08 12:00:00 INFO django.request Request finished

# verbose (audit + api)
2026-05-08 12:00:00 INFO aulaaldia.api event=api_request POST /api/v1/courses/subjects/ -> 201 (45ms)
```

---

## Consultando Auditorías

### Desde la API

```bash
# Auditorías de operaciones del tenant actual
GET /api/v1/auth/tenant-operation-audits/
# Filtrable por: category, action, actor_email, date range

# Auditorías comerciales de un tenant específico
GET /api/v1/auth/tenants/<uuid>/commercial-audits/
```

### Desde Django Admin

Todos los modelos de auditoría están registrados en Django Admin con filtros y búsqueda:

- `/admin/accounts/tenantoperationaudit/`
- `/admin/accounts/tenantaccessaudit/`
- `/admin/accounts/globalsupportaccessaudit/`
- `/admin/accounts/tenantcommercialaudit/`
