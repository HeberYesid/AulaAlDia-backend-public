# 4. Modelos de Datos

## Diagrama Entidad-Relación Completo

```mermaid
erDiagram
    Tenant ||--o{ User : "users"
    Tenant ||--o{ SchoolYear : "school_years"
    Tenant ||--o{ AcademicPeriod : "academic_periods"
    Tenant ||--|| AcademicSettings : "academic_settings"
    Tenant ||--o{ GradeLevel : "grade_levels"
    Tenant ||--o{ CourseSection : "course_sections"
    Tenant ||--o{ Course : "courses"
    Tenant ||--o{ Curriculum : "curriculums"
    Tenant ||--o{ CurriculumSubject : "curriculum_subjects"
    Tenant ||--o{ CourseSubject : "course_subjects"
    Tenant ||--o{ Subject : "subjects"
    Tenant ||--o{ Enrollment : "enrollments"
    Tenant ||--o{ Exercise : "exercises"
    Tenant ||--o{ StudentExerciseResult : "results"
    Tenant ||--o{ Observation : "observations"
    Tenant ||--o{ Absence : "absences"
    Tenant ||--o{ Bulletin : "bulletins"
    Tenant ||--o{ BulletinEntry : "bulletin_entries"
    Tenant ||--o{ CalendarEvent : "calendar_events"
    Tenant ||--o{ Announcement : "announcements"
    Tenant ||--o{ Notification : "notifications"
    Tenant ||--o{ ScheduleSlot : "schedule_slots"
    Tenant ||--o{ TeacherAttendanceShift : "attendance_shifts"
    Tenant ||--o{ TeacherEvaluation : "evaluations"
    Tenant ||--o{ TeacherEvaluationQuestion : "eval_questions"
    Tenant ||--o{ Conversation : "conversations"
    Tenant ||--o{ TeacherInvitationCode : "teacher_invitations"
    Tenant ||--o{ TutorInvitationCode : "tutor_invitations"
    Tenant ||--o{ StudentFinancialHold : "financial_holds"
    Tenant ||--o{ SupportTicket : "support_tickets"
    
    User ||--o{ Enrollment : "enrollments (student)"
    User ||--o{ Subject : "subjects (teacher)"
    User ||--o{ Observation : "observations_made"
    User ||--o{ Observation : "observations_received"
    User }o--o| User : "tutor → students"
    
    GradeLevel ||--o{ Course : "courses"
    CourseSection ||--o{ Course : "courses"
    Course ||--o{ CourseSubject : "course_subjects"
    Curriculum ||--o{ CurriculumSubject : "subjects"
    CurriculumSubject ||--o{ CourseSubject : "course_subjects"
    CourseSubject ||--o{ Enrollment : "enrollments"
    
    Subject ||--o{ Enrollment : "enrollments"
    Subject ||--o{ Exercise : "exercises"
    
    Enrollment ||--o{ StudentExerciseResult : "results"
    Enrollment ||--o{ Absence : "absences"
    Enrollment ||--o{ BulletinEntry : "bulletin_entries"
    Enrollment ||--o{ TeacherEvaluation : "teacher_evaluations"
    
    Exercise ||--o{ StudentExerciseResult : "results"
    
    AcademicPeriod ||--o{ Exercise : "exercises"
    AcademicPeriod ||--o{ Bulletin : "bulletins"
    AcademicPeriod ||--o{ ScheduleSlot : "schedule_slots"
    
    Bulletin ||--o{ BulletinEntry : "entries"
    
    TeacherEvaluation ||--o{ TeacherEvaluationExtraResponse : "extra_responses"
    TeacherEvaluationQuestion ||--o{ TeacherEvaluationExtraResponse : "responses"
    
    Conversation ||--o{ Message : "messages"
    Conversation }o--o{ User : "participants"
```

---

## Grupo: Identidad y Acceso (`accounts`)

### `User`

Modelo de usuario personalizado que extiende `AbstractUser`.

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `email` | EmailField (unique) | Email del usuario, usado como identificador |
| `role` | CharField (choices) | `ADMIN`, `TEACHER`, `STUDENT`, `TUTOR` |
| `is_email_verified` | Boolean | Si el email fue verificado con código |
| `session_timeout` | Integer | Minutos de inactividad antes de auto-logout (5-120) |
| `last_login_ip` | GenericIPAddress | IP del último login |
| `tutor` | FK → User (self) | Acudiente asignado (solo si role=STUDENT) |
| `tenant` | FK → Tenant | Institución a la que pertenece |
| `active_tenant` | FK → Tenant | Institución activa seleccionada |
| `is_global_admin` | Boolean | Admin global multi-institución |
| `support_access_expires_at` | DateTime | Expiración de sesión de soporte global |
| `legal_consent_*` | Varios | Tracking de consentimiento legal (versión, IP, fecha, user-agent) |

### `Tenant`

Institución/organización dentro del modelo SaaS.

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `public_id` | UUID | Identificador público (usado en headers y URLs) |
| `name` | CharField | Nombre legal de la institución |
| `display_name` | CharField | Nombre de marca visible en la UI |
| `slug` | SlugField (unique) | Slug URL-safe |
| `sidebar_logo_url` | URLField | Logo del sidebar |
| `favicon_url` | URLField | Favicon |
| `primary_color` | CharField | Color primario HEX (#RRGGBB) |
| `accent_color` | CharField | Color acento HEX |
| `timezone` | CharField | Timezone IANA (default: `America/Bogota`) |
| `status` | CharField | `ACTIVE`, `TRIAL`, `SUSPENDED` |
| `plan` | CharField | `SCHOOL`, `ENTERPRISE` |
| `max_subjects` / `max_students` / `max_teachers` / `max_members` | Integer | Cuotas por plan |
| `owner` | FK → User | Dueño de la institución |
| `trial_ends_at` | DateTime | Fin del periodo de prueba |

### `EmailVerificationCode`

Códigos de 6 dígitos para verificación de email y reset de contraseña.

| Campo | Tipo |
|-------|------|
| `user` | FK → User |
| `code` | CharField(6) |
| `code_type` | `EMAIL_VERIFICATION` \| `PASSWORD_RESET` |
| `expires_at` | DateTime |
| `is_used` | Boolean |

### `TeacherInvitationCode` / `TutorInvitationCode`

Códigos de invitación generados por admin para registro de profesores y acudientes.

| Campo | Tipo |
|-------|------|
| `email` | EmailField |
| `code` | CharField(12) (unique) |
| `tenant` | FK → Tenant |
| `expires_at` | DateTime |
| `used` / `used_at` / `used_by` | Tracking de uso |
| `student` | FK → User (solo TutorInvitation) |

### `ContactMessage`

Mensajes del formulario público de contacto.

### `WaitlistEntry`

Registros de interesados en la landing page.

### `SupportTicket`

Tickets de soporte creados por admins institucionales. Estados: `OPEN` → `IN_REVIEW` → `RESOLVED`.

### Modelos de Auditoría

| Modelo | Propósito |
|--------|----------|
| `TenantAccessAudit` | Login/Logout por tenant |
| `GlobalSupportAccessAudit` | Activación/extensión/revocación de acceso global |
| `TenantCommercialAudit` | Cambios de plan y cuotas |
| `TenantOperationAudit` | Registro detallado de toda operación mutante |

---

## Grupo: Dominio Académico (`courses`)

### Jerarquía Curricular

```mermaid
graph TD
    GL["GradeLevel<br/>(Grado: 6°, 7°, 8°)"]
    CS["CourseSection<br/>(Sección: A, B, C)"]
    C["Course<br/>(Curso operativo: 6°A, 7°B)"]
    CU["Curriculum<br/>(Malla: Plan 2026)"]
    CUSUB["CurriculumSubject<br/>(Materia en malla: Matemáticas)"]
    COSUB["CourseSubject<br/>(Materia instanciada: Mate 6°A)"]
    
    GL --> C
    CS --> C
    CU --> CUSUB
    CUSUB --> COSUB
    C --> COSUB
```

| Modelo | Descripción |
|--------|-------------|
| `GradeLevel` | Grado base (ej. 6°, 7°). Ordenable por `order`. |
| `CourseSection` | Sección opcional (ej. A, B). |
| `Course` | Curso operativo = GradeLevel + Section + SchoolYear. |
| `Curriculum` | Malla curricular reutilizable. Scope: `TENANT_DEFAULT`, `GRADE`, o `COURSE`. |
| `CurriculumSubject` | Materia definida dentro de una malla. |
| `CourseSubject` | Instancia de materia aplicada a un curso específico con teacher asignado. |

### Año Escolar y Periodos

| Modelo | Descripción |
|--------|-------------|
| `SchoolYear` | Año escolar con fechas de inicio/fin y matrícula. Solo 1 activo por tenant. |
| `AcademicPeriod` | Periodo dentro del año (trimestre, semestre, ciclo). Solo 1 abierto por tenant. Incluye `grading_deadline` y `is_closed`. |
| `AcademicSettings` | Configuración 1:1 por tenant: esquema de periodos, escala de notas (min, max, aprobación). |

### Materias y Matrículas

| Modelo | Descripción |
|--------|-------------|
| `Subject` | Materia (legacy) con código auto-generado `MAT-XXXXX`. Vinculada a un `Course` y un `teacher`. |
| `Enrollment` | Inscripción de un estudiante en una materia/course_subject. Puede tener `manual_final_grade`. |

### Ejercicios y Calificaciones

| Modelo | Descripción |
|--------|-------------|
| `Exercise` | Tarea/ejercicio con deadline, descripción y archivo adjunto. Vinculado a `AcademicPeriod`. |
| `StudentExerciseResult` | Resultado de un estudiante en un ejercicio: `score` (0-5), `submission_file`, `submission_text`, `comment` del profesor. |

### Seguimiento Estudiantil

| Modelo | Descripción |
|--------|-------------|
| `Observation` | Observación del profesor sobre un estudiante. Categorías: `MISBEHAVIOR`, `TARDINESS`, `ABSENCE`, `POSITIVE`, `OTHER`. |
| `Absence` | Falta de un estudiante en una materia. Puede ser `justified`. |

### Boletines

| Modelo | Descripción |
|--------|-------------|
| `Bulletin` | Snapshot congelado de notas por periodo. Estados: `DRAFT` → `APPROVED` → `ISSUED`. Incluye PDF oficial. |
| `BulletinEntry` | Línea del boletín: nota congelada, promedio, conteos, resumen de observaciones, faltas. |

### Calendario y Comunicación

| Modelo | Descripción |
|--------|-------------|
| `CalendarEvent` | Evento (examen, clase, otro) con target_scope: `ALL`, `ROLES`, `COURSES`. |
| `Announcement` | Anuncio general con target_scope configurable. |
| `Notification` (courses) | Notificación in-app por tipo: enrollment, result, exercise, observation, absence. |

### Evaluaciones Docentes

| Modelo | Descripción |
|--------|-------------|
| `TeacherEvaluationQuestion` | Pregunta configurable por tenant (escala 1-5 o texto). 4 preguntas default: claridad, metodología, motivación, respeto. |
| `TeacherEvaluation` | Evaluación anónima de un estudiante hacia su profesor, por periodo. |
| `TeacherEvaluationExtraResponse` | Respuesta a cada pregunta de evaluación. |

### Otros

| Modelo | Descripción |
|--------|-------------|
| `ScheduleSlot` | Franja horaria (día, hora inicio/fin) vinculada a materia y periodo. |
| `TeacherAttendanceShift` | Check-in/out diario de docentes. Una sola entrada abierta a la vez. |
| `StudentFinancialHold` | Bloqueo financiero de un estudiante (monto, moneda, fechas). |

---

## Grupo: Mensajería (`messaging`)

| Modelo | Descripción |
|--------|-------------|
| `Conversation` | Conversación entre participantes (M2M con User). Puede ser `LOCKED` por moderación. |
| `Message` | Mensaje individual dentro de una conversación. |

---

## Grupo: Notificaciones (`notifications`)

| Modelo | Descripción |
|--------|-------------|
| `Notification` | Notificación central por tipo: `ENROLLMENT_CREATED`, `RESULTS_UPDATED`, `OBSERVATION_CREATED`, `ABSENCE_RECORDED`, `REPORT_READY`, `NEW_MESSAGE`, `GENERAL`. |

---

## Nota sobre Constraints y Performance

El proyecto hace uso extensivo de:

- **`UniqueConstraint`** con condiciones parciales (ej. un solo periodo abierto por tenant)
- **`CheckConstraint`** para validaciones a nivel DB (ej. horarios válidos)
- **Indexes compuestos** para queries frecuentes scoped por tenant
- **`select_related` / `prefetch_related`** en querysets para evitar N+1
