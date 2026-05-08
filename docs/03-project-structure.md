# 3. Estructura del Proyecto

## Mapa de Carpetas

```
AulaAlDia-Backend/
├── accounts/                  # App: Auth, Tenants, Usuarios
│   ├── views/                 # Vistas organizadas por dominio
│   │   ├── __init__.py        #   Re-exports de todas las vistas
│   │   ├── auth.py            #   Login, Register, Google OAuth, Token refresh
│   │   ├── invitations.py     #   Invitaciones de profesor y acudiente
│   │   ├── profile.py         #   Perfil, cambio de contraseña
│   │   ├── support.py         #   Sesión de soporte global admin
│   │   ├── tenant.py          #   Provisión, branding, comercial, auditorías
│   │   ├── tenant_users.py    #   CRUD de usuarios dentro del tenant
│   │   └── helpers.py         #   Funciones utilitarias de vistas
│   ├── management/            # Comandos custom de Django
│   ├── templates/             # Templates de email (verificación, reset, etc.)
│   ├── tests/                 # Tests de la app accounts
│   ├── migrations/            # Migraciones de BD
│   ├── admin.py               # Configuración de Django Admin
│   ├── audit.py               # Sistema de auditoría de operaciones
│   ├── email_delivery.py      # Envío de emails con failover multi-proveedor
│   ├── jwt_utils.py           # Helpers para JWT (include tenant en tokens)
│   ├── middleware.py          # TenantOperationAudit + ApiRequestObservability
│   ├── models.py              # User, Tenant, Invitations, Audits, ContactMessage
│   ├── permissions.py         # IsAdmin, IsTeacher, IsStudent, IsGlobalAdmin
│   ├── ratelimit.py           # Rate limiting por endpoint
│   ├── serializers.py         # Serializers de auth, registro, tenants
│   ├── signals.py             # Señales post-save
│   ├── tenant_backup.py       # Backup de datos por tenant
│   ├── tenant_context.py      # Resolución de tenant activo
│   ├── urls.py                # Rutas /api/v1/auth/
│   ├── utils.py               # Utilidades (get_client_ip, validaciones)
│   └── validators.py          # Validadores de contraseña
│
├── courses/                   # App: Dominio Académico (core)
│   ├── views/                 # Vistas organizadas por feature
│   │   ├── __init__.py        #   Re-exports
│   │   ├── academic.py        #   Periodos, School Years, Bulletins, Settings
│   │   ├── calendar_events.py #   Eventos de calendario
│   │   ├── dashboard.py       #   Dashboard del estudiante
│   │   ├── exercises.py       #   Ejercicios, resultados, CSV uploads
│   │   ├── helpers.py         #   Querysets scoped por tenant/role
│   │   ├── schedules.py       #   Franjas horarias
│   │   ├── subjects.py        #   Materias, inscripciones, notas
│   │   ├── teacher_attendance.py  # Check-in/out docente
│   │   ├── teacher_evaluations.py # Evaluaciones docentes
│   │   └── tracking.py        #   Observaciones, faltas, anuncios
│   ├── tests/                 # Tests del dominio académico
│   ├── migrations/            # Migraciones
│   ├── admin.py               # Admin panel para modelos académicos
│   ├── ai_service.py          # Integración con Gemini AI
│   ├── models.py              # ~30 modelos del dominio académico
│   ├── models_curriculum.py   # GradeLevel, Course, Curriculum, CourseSubject
│   ├── news_utils.py          # Utilidades para noticias/anuncios
│   ├── permissions.py         # IsTeacherOrAdmin, IsOwnerTeacherOrAdmin
│   ├── serializers.py         # Serializers del dominio académico
│   ├── serializers_curriculum.py  # Serializers de malla curricular
│   ├── services.py            # Lógica de negocio (bulletins, grades)
│   ├── services_attendance.py # Lógica de asistencia docente
│   ├── services_bulletins_official.py  # Generación de boletines PDF
│   ├── services_schedules.py  # Lógica de horarios
│   ├── signals.py             # Señales (notificaciones automáticas)
│   ├── subject_identity.py    # Normalización de nombres de materias
│   ├── urls.py                # Rutas /api/v1/courses/
│   ├── validators.py          # Validadores de materias y notas
│   ├── views_curriculum.py    # ViewSets de malla curricular
│   └── conftest.py            # Fixtures específicos de courses
│
├── messaging/                 # App: Chat/Mensajería
│   ├── tests/                 # Tests
│   ├── migrations/            # Migraciones
│   ├── admin.py               # Admin panel
│   ├── models.py              # Conversation, Message
│   ├── serializers.py         # Serializers
│   ├── signals.py             # Señales (notificación de nuevo mensaje)
│   ├── urls.py                # Rutas /api/v1/messaging/
│   └── views.py               # ConversationViewSet, MessageViewSet
│
├── notifications/             # App: Notificaciones centrales
│   ├── tests/                 # Tests
│   ├── migrations/            # Migraciones
│   ├── admin.py               # Admin panel
│   ├── models.py              # Notification (tipo ENROLLMENT, RESULTS, etc.)
│   ├── serializers.py         # Serializers
│   ├── urls.py                # Rutas /api/v1/notifs/
│   └── views.py               # NotificationViewSet
│
├── config/                    # Configuración del proyecto Django
│   ├── settings/
│   │   ├── __init__.py        # Selecciona local.py o production.py
│   │   ├── base.py            # Settings compartidos
│   │   ├── local.py           # Configuración de desarrollo
│   │   └── production.py      # Configuración de producción
│   ├── tests/                 # Tests de configuración
│   ├── exceptions.py          # Handler global de excepciones DRF
│   ├── pagination.py          # CompatLimitOffsetPagination
│   ├── urls.py                # URL root (mount de todas las apps)
│   ├── wsgi.py                # Entry point WSGI
│   └── asgi.py                # Entry point ASGI
│
├── scripts/                   # Scripts de mantenimiento
├── conftest.py                # Fixtures globales de pytest
├── pytest.ini                 # Configuración de pytest
├── pyproject.toml             # Dependencias y configuración de proyecto
├── manage.py                  # Entry point de Django
├── gunicorn.conf.py           # Configuración de Gunicorn
├── Procfile                   # Para Railway/Heroku
├── render.yaml                # Para Render
├── build.sh                   # Build script de producción
└── start.sh                   # Script de arranque en producción
```

## Responsabilidad de cada App

```mermaid
graph TB
    subgraph "accounts — Identidad & Acceso"
        A1[User Model]
        A2[Tenant Model]
        A3[Auth: JWT + Google]
        A4[Invitaciones]
        A5[Auditoría de Accesos]
        A6[Email Delivery]
    end

    subgraph "courses — Dominio Académico"
        C1[SchoolYear & AcademicPeriod]
        C2[Subject & Enrollment]
        C3[Exercise & Results]
        C4[Observations & Absences]
        C5[Bulletins & Grades]
        C6[Calendar & Announcements]
        C7[Teacher Evaluations]
        C8[Teacher Attendance]
        C9[Schedules]
        C10[Curriculum & CourseSubject]
    end

    subgraph "messaging — Comunicación"
        M1[Conversations]
        M2[Messages]
    end

    subgraph "notifications — Alertas"
        N1[In-app Notifications]
    end

    subgraph "config — Infraestructura"
        CF1[Settings por entorno]
        CF2[Exception Handler]
        CF3[Pagination]
        CF4[URL routing]
    end

    A2 -->|scoping| C1 & C2 & C3 & C4 & C5 & C6 & M1 & N1
    A1 -->|FK| C2 & C3 & C4 & M2
    C3 -->|signals| N1
```

## Convenciones Clave

| Convención | Detalle |
|-----------|---------|
| **Tenant scoping** | Todos los querysets del dominio usan `filter(tenant=...)` |
| **Views modulares** | Views divididas por feature en `views/` con re-export en `__init__.py` |
| **Services layer** | Lógica compleja vive en `services*.py`, no en las vistas |
| **Signals** | Notificaciones automáticas via Django signals en `signals.py` |
| **Serializers** | Un archivo por app (excepto curriculum que tiene su propio) |
| **Permisos** | Clases DRF en `permissions.py` por app |
| **Naming** | `snake_case` para todo excepto clases (`PascalCase`) |
