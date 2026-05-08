# 7. Multi-Tenancy

## Modelo de Aislamiento

AulaAlDía usa un modelo de **multi-tenancy por FK compartida**: todos los tenants comparten las mismas tablas de base de datos, pero cada registro tiene una FK a `Tenant`. El aislamiento se garantiza a nivel de aplicación filtrando querysets por tenant.

```mermaid
graph TB
    subgraph "Base de Datos (compartida)"
        T1["Tenant: Colegio ABC"]
        T2["Tenant: Instituto XYZ"]
        
        S1["Subject A (tenant=ABC)"]
        S2["Subject B (tenant=ABC)"]
        S3["Subject C (tenant=XYZ)"]
        
        T1 --- S1 & S2
        T2 --- S3
    end
    
    subgraph "API Layer"
        R1["Request + X-Tenant-ID: abc-uuid"]
        QS["QuerySet.filter(tenant=ABC)"]
    end
    
    R1 --> QS --> S1 & S2
    QS -.->|"NUNCA"| S3
```

### Principio clave

> **Cada query al dominio académico DEBE estar scoped por tenant.** No hay operación que cruce datos entre instituciones, excepto admin global con sesión de soporte activa.

---

## Resolución de Tenant

La resolución de tenant ocurre en `accounts/tenant_context.py` y sigue esta jerarquía de prioridad:

### `resolve_active_tenant(request, user)`

```mermaid
flowchart TD
    A["Inicio"] --> B{"Header X-Tenant-ID<br/>presente?"}
    
    B -->|Sí| C["resolve_request_tenant()"]
    C --> D{"Tenant encontrado<br/>y activo?"}
    D -->|Sí| E{"Coincide con<br/>user.tenant?"}
    E -->|Sí| F["✅ Retornar tenant"]
    E -->|No| G{"User es global_admin<br/>con soporte activo?"}
    G -->|Sí| F
    G -->|No| H["❌ None"]
    D -->|No| H
    
    B -->|No| I{"user.tenant<br/>está activo?"}
    I -->|Sí| F2["✅ Retornar user.tenant"]
    I -->|No| J{"user.active_tenant<br/>está activo?"}
    J -->|Sí| K{"User es global_admin<br/>con soporte activo?"}
    K -->|Sí| L["✅ Retornar active_tenant"]
    K -->|No| H
    J -->|No| H
```

### Fuentes de Tenant ID

1. **Header `X-Tenant-ID`**: UUID público del tenant, enviado por el frontend
2. **`user.tenant`**: Institución principal del usuario (FK directa)
3. **`user.active_tenant`**: Institución activa seleccionada (para global admins)
4. **Query param `tenant_id`**: Alternativa al header (para URLs de debug)

### Estados válidos de Tenant

Solo los tenants con status `ACTIVE` o `TRIAL` son considerados válidos:

```python
ACTIVE_TENANT_STATUSES = {Tenant.Status.ACTIVE, Tenant.Status.TRIAL}
```

Un tenant con status `SUSPENDED` bloquea el acceso a todos sus usuarios.

---

## Cuotas y Límites por Plan

Cada tenant tiene cuotas configurables según su plan:

| Cuota | Plan SCHOOL | Plan ENTERPRISE |
|-------|-------------|-----------------|
| `max_subjects` | 80 | Sin límite |
| `max_students` | 2,000 | Sin límite |
| `max_teachers` | 120 | Sin límite |
| `max_members` | 2,300 | Sin límite |

### Verificación de cuotas

```python
tenant.is_subject_limit_reached()   # → bool
tenant.is_student_limit_reached()   # → bool
tenant.is_teacher_limit_reached()   # → bool
tenant.is_member_limit_reached()    # → bool
```

Estos métodos se invocan antes de operaciones de creación. Si se alcanza el límite, la API retorna un error de validación.

---

## Provisión de Tenant

Un usuario autenticado puede crear su propia institución vía `POST /api/v1/auth/tenants/create/`:

```mermaid
sequenceDiagram
    participant U as Usuario
    participant API as Backend
    participant DB as PostgreSQL

    U->>API: POST /tenants/create/<br/>{name, slug, ...}
    API->>API: Validar datos
    API->>DB: Tenant.objects.create(owner=user, status=TRIAL)
    API->>DB: user.tenant = tenant, user.role = ADMIN
    API->>DB: AcademicSettings.objects.create(tenant=tenant)
    API->>DB: Crear preguntas de evaluación por defecto
    API-->>U: 201 {tenant, tokens}
```

---

## Cambio de Tenant

### Para usuarios regulares

Un usuario solo puede operar dentro de su propio tenant (`user.tenant`). No puede cambiar a otro tenant.

### Para Admin Global (soporte)

Un admin global puede acceder temporalmente a cualquier tenant:

```mermaid
sequenceDiagram
    participant GA as Global Admin
    participant API as Backend

    GA->>API: POST /support-access/session/<br/>{action: "activate", reason: "Soporte técnico"}
    API->>API: Validar is_global_admin
    API->>API: Establecer support_access_expires_at (max 120 min)
    API-->>GA: 200 {expires_at}
    
    Note over GA: Ahora puede enviar X-Tenant-ID<br/>de cualquier tenant
    
    GA->>API: POST /select-tenant/<br/>{tenant_id: uuid-de-otro-tenant}
    API->>API: Verificar soporte activo
    API->>API: user.active_tenant = otro_tenant
    API-->>GA: 200 {tenant, tokens}
```

**Restricciones de seguridad:**
- La sesión de soporte tiene duración máxima configurable (`SUPPORT_ACCESS_MAX_MINUTES`, default: 120 min)
- Cada activación/extensión/revocación queda registrada en `GlobalSupportAccessAudit`
- Al expirar, el admin global pierde acceso automáticamente

---

## Tenant Scoping en Queries

### Patrón en Views

Las vistas usan helpers en `courses/views/helpers.py` para resolver el tenant y filtrar querysets:

```python
# Ejemplo simplificado
def get_queryset(self):
    tenant = resolve_active_tenant(self.request, self.request.user)
    if tenant is None:
        return Subject.objects.none()
    return Subject.objects.filter(tenant=tenant)
```

### Patrón en Models

Los modelos que reciben FK a tenant auto-resuelven en `save()`:

```python
def save(self, *args, **kwargs):
    if self.tenant_id is None:
        if self.subject_id and self.subject.tenant_id:
            self.tenant = self.subject.tenant
    super().save(*args, **kwargs)
```

---

## Branding por Tenant

Cada tenant puede personalizar:

| Campo | Descripción |
|-------|-------------|
| `display_name` | Nombre de marca visible en la UI |
| `sidebar_logo_url` | Logo principal |
| `favicon_url` | Favicon del navegador |
| `primary_color` | Color primario (#RRGGBB) |
| `accent_color` | Color acento (#RRGGBB) |
| `timezone` | Timezone IANA para horarios |

Administrable via `PATCH /api/v1/auth/tenants/<uuid>/branding/` (requiere Admin).
