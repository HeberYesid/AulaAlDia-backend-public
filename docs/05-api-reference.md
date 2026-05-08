# 5. API Reference

Base URL: `/api/v1/`

> **Documentación interactiva completa**: `/api/docs/` (Swagger UI powered by drf-spectacular)

---

## Autenticación (`/api/v1/auth/`)

### Registro y Login

| Método | Endpoint | Permiso | Descripción |
|--------|----------|---------|-------------|
| `POST` | `/register/` | Público | Registro de estudiante (requiere consentimiento legal) |
| `POST` | `/register-teacher/` | Público | Registro de profesor (requiere código de invitación) |
| `POST` | `/register-tutor/` | Público | Registro de acudiente (requiere código de invitación) |
| `POST` | `/login/` | Público | Login con email + password → JWT tokens |
| `POST` | `/logout/` | Autenticado | Invalidar sesión |
| `POST` | `/google-login/` | Público | Login con Google ID token |
| `POST` | `/complete-google-registration/` | Autenticado | Completar registro post-Google |
| `POST` | `/token/refresh/` | Público | Refrescar access token |

### Verificación de Email

| Método | Endpoint | Permiso | Descripción |
|--------|----------|---------|-------------|
| `POST` | `/verify-code/` | Público | Verificar código de 6 dígitos |
| `POST` | `/resend-code/` | Público | Reenviar código de verificación |

### Password

| Método | Endpoint | Permiso | Descripción |
|--------|----------|---------|-------------|
| `POST` | `/forgot-password/` | Público | Solicitar reset de contraseña |
| `POST` | `/reset-password/` | Público | Resetear con código |
| `POST` | `/change-password/` | Autenticado | Cambiar contraseña (requiere current_password) |

### Perfil y Usuario

| Método | Endpoint | Permiso | Descripción |
|--------|----------|---------|-------------|
| `GET` | `/me/` | Autenticado | Datos del usuario actual + tenant |
| `GET/PATCH` | `/profile/` | Autenticado | Ver/editar perfil |
| `GET` | `/check-user-exists/` | Público | Verificar si un email ya está registrado |

### Invitaciones

| Método | Endpoint | Permiso | Descripción |
|--------|----------|---------|-------------|
| `GET` | `/teacher-invitations/<code>/` | Público | Consultar invitación de profesor |
| `GET` | `/tutor-invitations/<code>/` | Público | Consultar invitación de acudiente |
| `GET/POST` | `/student-tutor-invitation/` | Student | Ver/solicitar invitación de acudiente |

### Multi-Tenancy

| Método | Endpoint | Permiso | Descripción |
|--------|----------|---------|-------------|
| `POST` | `/tenants/create/` | Autenticado | Provisionar nueva institución |
| `GET` | `/my-tenants/` | Autenticado | Listar instituciones del usuario |
| `POST` | `/select-tenant/` | Autenticado | Cambiar institución activa |

### Administración de Tenant

| Método | Endpoint | Permiso | Descripción |
|--------|----------|---------|-------------|
| `GET/PATCH` | `/tenants/<uuid>/commercial/` | GlobalAdmin | Config. comercial (plan, cuotas) |
| `GET` | `/tenants/<uuid>/commercial-audits/` | GlobalAdmin | Auditoría de cambios comerciales |
| `GET/PATCH` | `/tenants/<uuid>/branding/` | Admin | Config. de branding (logo, colores) |
| `GET` | `/tenant-operation-audits/` | Admin | Log de operaciones del tenant |
| `GET/POST` | `/tenant-users/` | Admin | Listar/crear usuarios del tenant |
| `GET/PATCH/DELETE` | `/tenant-users/<id>/` | Admin | Detalle/editar/eliminar usuario |
| `GET/POST` | `/tenant-support-tickets/` | Admin | Tickets de soporte |

### Soporte Global

| Método | Endpoint | Permiso | Descripción |
|--------|----------|---------|-------------|
| `POST` | `/support-access/session/` | GlobalAdmin | Activar/extender/revocar sesión de soporte |

### Público

| Método | Endpoint | Permiso | Descripción |
|--------|----------|---------|-------------|
| `POST` | `/contact/` | Público | Enviar mensaje de contacto |
| `POST` | `/waitlist/` | Público | Unirse a la waitlist |

---

## Dominio Académico (`/api/v1/courses/`)

### Configuración Institucional

| Método | Endpoint | Permiso | Descripción |
|--------|----------|---------|-------------|
| `GET/PUT` | `/academic-settings/` | Admin | Config. académica (escala de notas, esquema) |
| `GET` | `/active-school-year-status/` | Autenticado | Estado del año escolar activo |

### Años Escolares (ViewSet)

| Acción | Endpoint | Permiso |
|--------|----------|---------|
| `LIST` | `/school-years/` | Admin |
| `CREATE` | `/school-years/` | Admin |
| `RETRIEVE` | `/school-years/<id>/` | Admin |
| `UPDATE` | `/school-years/<id>/` | Admin |
| `DELETE` | `/school-years/<id>/` | Admin |

### Periodos Académicos (ViewSet)

| Acción | Endpoint | Permiso |
|--------|----------|---------|
| `LIST` | `/academic-periods/` | Admin, Teacher |
| `CREATE` | `/academic-periods/` | Admin |
| `RETRIEVE` | `/academic-periods/<id>/` | Admin, Teacher |
| `UPDATE/CLOSE` | `/academic-periods/<id>/` | Admin |

### Malla Curricular (ViewSets)

| Recurso | Endpoint base | Permisos |
|---------|---------------|----------|
| Grados | `/grade-levels/` | Admin (CRUD), Teacher (read) |
| Secciones | `/course-sections/` | Admin (CRUD) |
| Cursos | `/courses/` | Admin (CRUD), Teacher (read) |
| Mallas | `/curriculums/` | Admin (CRUD) |
| Materias de malla | `/curriculum-subjects/` | Admin (CRUD) |
| Materias de curso | `/course-subjects/` | Admin (CRUD), Teacher (read) |

### Materias Legacy (ViewSet)

| Acción | Endpoint | Permiso |
|--------|----------|---------|
| `LIST` | `/subjects/` | Teacher, Admin |
| `CREATE` | `/subjects/` | Teacher, Admin |
| `RETRIEVE` | `/subjects/<id>/` | Teacher, Admin, Student, Tutor (scoped) |
| `UPDATE` | `/subjects/<id>/` | Owner Teacher, Admin |
| `DELETE` | `/subjects/<id>/` | Owner Teacher, Admin |
| `POST` | `/subjects/<id>/enrollments/` | Teacher, Admin |
| `POST` | `/subjects/<id>/upload-enrollments-csv/` | Teacher, Admin |
| `POST` | `/subjects/<id>/upload-results-csv/` | Teacher, Admin |

### Ejercicios y Resultados (ViewSets)

| Recurso | Endpoint | Permisos |
|---------|----------|----------|
| Ejercicios | `/exercises/` | Teacher (CRUD), Student (read) |
| Resultados | `/results/` | Teacher (create/update score), Student (submit/read) |
| Resultados por matrícula | `/enrollments/<id>/results/` | Teacher, Student |

### Dashboard y Matrículas del Estudiante

| Método | Endpoint | Permiso | Descripción |
|--------|----------|---------|-------------|
| `GET` | `/student-dashboard/` | Student, Tutor | Dashboard con resumen de materias, notas, eventos |
| `GET` | `/my-enrollments/` | Student, Tutor | Matrículas del estudiante con stats |

### Boletines

| Método | Endpoint | Permiso | Descripción |
|--------|----------|---------|-------------|
| `GET` | `/my-bulletins/` | Student, Tutor | Mis boletines |
| `GET` | `/my-bulletins/<id>/` | Student, Tutor | Detalle de boletín |
| `GET` | `/my-bulletins/<id>/official-pdf/` | Student, Tutor | Descargar PDF oficial |
| `GET` | `/admin-bulletins/` | Admin | Todos los boletines del tenant |
| `GET` | `/admin-bulletins/<id>/` | Admin | Detalle de boletín (admin) |
| `POST` | `/admin-bulletins/<id>/approve/` | Admin | Aprobar boletín |
| `POST` | `/admin-bulletins/<id>/issue/` | Admin | Emitir boletín |
| `POST/GET` | `/admin-bulletins/<id>/official-pdf/` | Admin | Generar/descargar PDF |

### Seguimiento (ViewSets)

| Recurso | Endpoint | Permisos |
|---------|----------|----------|
| Observaciones | `/observations/` | Teacher (CRUD), Student/Tutor (read) |
| Faltas | `/absences/` | Teacher (CRUD), Student/Tutor (read) |
| Anuncios | `/announcements/` | Admin/Teacher (CRUD), Student (read) |

### Calendario y Horarios

| Recurso | Endpoint | Permisos |
|---------|----------|----------|
| Eventos | `/calendar/` | Teacher/Admin (CRUD), Student (read) |
| Franjas | `/schedules/` | Admin (CRUD), Teacher/Student (read) |

### Evaluaciones Docentes

| Recurso | Endpoint | Permisos |
|---------|----------|----------|
| Evaluaciones | `/teacher-evaluations/` | Student (create), Teacher (read own), Admin (read all) |
| Preguntas | `/teacher-evaluation-questions/` | Admin (CRUD), Student (read) |

### Asistencia Docente

| Acción | Endpoint | Permiso |
|--------|----------|---------|
| `GET` | `/teacher-attendance/current/` | Teacher |
| `POST` | `/teacher-attendance/check-in/` | Teacher |
| `POST` | `/teacher-attendance/check-out/` | Teacher |
| `GET` | `/teacher-attendance/my-history/` | Teacher |
| `LIST/RETRIEVE` | `/teacher-attendance/` | Admin |

### Notificaciones (courses)

| Acción | Endpoint | Permiso |
|--------|----------|---------|
| `LIST` | `/notifications/` | Autenticado |
| `PATCH` | `/notifications/<id>/` | Owner |
| `POST` | `/notifications/mark-all-read/` | Owner |

---

## Mensajería (`/api/v1/messaging/`)

| Recurso | Endpoint | Permisos |
|---------|----------|----------|
| Conversaciones | `/conversations/` | Autenticado (CRUD) |
| Mensajes | `/messages/` | Autenticado |
| Búsqueda de usuarios | `/users/` | Autenticado |
| Lock conversación | `/conversations/<id>/lock/` | Admin |
| Unlock conversación | `/conversations/<id>/unlock/` | Admin |

---

## Notificaciones Centrales (`/api/v1/notifs/`)

| Recurso | Endpoint | Permisos |
|---------|----------|----------|
| Items | `/items/` | Autenticado (list, mark read) |

---

## Infraestructura

| Método | Endpoint | Permiso | Descripción |
|--------|----------|---------|-------------|
| `GET` | `/` | Público | JSON de bienvenida con endpoints |
| `GET` | `/health/` | Público | Health check (`OK`) |
| `GET` | `/api/schema/` | Público | OpenAPI schema JSON |
| `GET` | `/api/docs/` | Público | Swagger UI |
| — | `/admin/` | Staff | Django Admin panel |

---

## Paginación

Todos los endpoints de listado usan `CompatLimitOffsetPagination`:

```
GET /api/v1/courses/subjects/?limit=20&offset=0
```

**Headers de respuesta:**
- `X-Total-Count`: Total de registros
- `X-Limit`: Límite aplicado
- `X-Offset`: Offset actual
- `X-Next-Offset` / `X-Previous-Offset`: Offsets para navegación

**Opt-in a metadata en el body:**
```
GET /api/v1/courses/subjects/?include_pagination_meta=1
```

Retorna `{ count, limit, offset, next, previous, results: [...] }` en lugar de un array plano.
