# 1. Visión General

## ¿Qué es AulaAlDía?

**AulaAlDía** es una plataforma SaaS de gestión académica que permite a instituciones educativas rastrear el progreso académico de sus estudiantes. Cada institución opera como un **tenant** aislado con sus propios usuarios, materias, periodos y configuración.

## Stack Tecnológico

| Capa | Tecnología | Versión |
|------|-----------|---------|
| Lenguaje | Python | 3.13 |
| Framework | Django | 5.2 |
| API | Django REST Framework | 3.15 |
| Auth | SimpleJWT + Google OAuth | — |
| Base de datos | PostgreSQL (prod) / SQLite (dev) | — |
| Cache | Redis (prod) / LocMem (dev) | — |
| Object Storage | Cloudflare R2 (S3-compatible) | — |
| Email | Brevo, Resend, MailerSend, Mailtrap (failover) | — |
| Servidor | Gunicorn + WhiteNoise | — |
| Gestión deps | uv | — |
| Linting | ruff | — |
| Testing | pytest + pytest-django | — |
| Documentación API | drf-spectacular (OpenAPI / Swagger) | — |

## Arquitectura de Alto Nivel

```mermaid
graph TB
    subgraph "Clientes"
        FE["Frontend React (SPA)"]
        MOBILE["Mobile (futuro)"]
    end

    subgraph "Backend Django"
        API["REST API<br/>DRF + SimpleJWT"]
        MW["Middleware<br/>CORS · CSP · Audit · Observability"]
        
        subgraph "Django Apps"
            ACC["accounts<br/>Auth · Tenants · Users"]
            CRS["courses<br/>Dominio Académico"]
            MSG["messaging<br/>Chat entre usuarios"]
            NTF["notifications<br/>Notificaciones in-app"]
        end
        
        CFG["config<br/>Settings · URLs · Pagination · Exceptions"]
    end

    subgraph "Infraestructura"
        DB[(PostgreSQL)]
        CACHE[(Redis)]
        R2["Cloudflare R2<br/>(media files)"]
        EMAIL["Email Providers<br/>Brevo · Resend · MailerSend"]
    end

    FE --> API
    MOBILE --> API
    API --> MW --> ACC & CRS & MSG & NTF
    ACC & CRS & MSG & NTF --> DB
    ACC --> CACHE
    CRS --> R2
    ACC --> EMAIL
    CFG -.-> API
```

## Roles del Sistema

| Rol | Código | Capacidades principales |
|-----|--------|------------------------|
| **Administrador** | `ADMIN` | Gestión total de la institución: periodos, cursos, materias, usuarios, configuración, auditoría |
| **Profesor** | `TEACHER` | CRUD de materias asignadas, ejercicios, calificaciones, observaciones, faltas, asistencia |
| **Estudiante** | `STUDENT` | Ver sus materias, notas, boletines, entregar ejercicios, evaluar profesores |
| **Acudiente** | `TUTOR` | Observador read-only del progreso académico de su estudiante asignado |
| **Admin Global** | `is_global_admin` | Soporte cross-tenant con sesión temporal de acceso |

## Flujo General de Datos

```mermaid
sequenceDiagram
    participant U as Usuario
    participant API as Django API
    participant TC as Tenant Context
    participant DB as PostgreSQL
    
    U->>API: Request + JWT + X-Tenant-ID
    API->>API: JWT Authentication
    API->>TC: resolve_active_tenant(request, user)
    TC->>DB: Tenant.objects.filter(public_id=...)
    TC-->>API: tenant (o None → 403)
    API->>DB: QuerySet.filter(tenant=tenant)
    DB-->>API: Datos scoped
    API-->>U: Response JSON
```

> **Principio fundamental**: Cada query al dominio académico está scoped por `tenant`. No hay operación que cruce datos entre instituciones (excepto admin global con soporte activo).
