# 6. Autenticación y Seguridad

## Autenticación JWT

El backend usa **SimpleJWT** para autenticación stateless basada en tokens.

### Flujo de Login

```mermaid
sequenceDiagram
    participant C as Cliente
    participant API as Backend
    participant DB as PostgreSQL

    C->>API: POST /api/v1/auth/login/<br/>{email, password}
    API->>DB: User.objects.get(email=...)
    API->>API: check_password()
    API->>API: Verificar is_email_verified
    API->>API: Verificar tenant activo
    API-->>C: 200 {access, refresh, user, tenant}
    
    Note over C: Almacena tokens
    
    C->>API: GET /api/v1/courses/subjects/<br/>Authorization: Bearer <access>
    API->>API: JWTAuthentication.authenticate()
    API-->>C: 200 [datos]
    
    Note over C: Token expirado (60 min)
    
    C->>API: POST /api/v1/auth/token/refresh/<br/>{refresh}
    API-->>C: 200 {access} (nuevo token)
```

### Configuración de Tokens

| Parámetro | Valor | Archivo |
|-----------|-------|---------|
| Access Token lifetime | 60 minutos | `config/settings/base.py` |
| Refresh Token lifetime | 7 días | `config/settings/base.py` |
| Rotate Refresh Tokens | `False` | `config/settings/base.py` |
| Blacklist After Rotation | `False` | `config/settings/base.py` |

### JWT Custom Claims

Los tokens incluyen el `tenant_id` del usuario en el payload vía `accounts/jwt_utils.py`, permitiendo resolución de tenant desde el token.

---

## Google OAuth

### Flujo de Login con Google

```mermaid
sequenceDiagram
    participant C as Cliente
    participant G as Google
    participant API as Backend

    C->>G: Google Sign-In (frontend)
    G-->>C: id_token
    C->>API: POST /api/v1/auth/google-login/<br/>{id_token}
    API->>G: Verificar id_token (google-auth lib)
    G-->>API: {email, name, sub}
    
    alt Usuario existe
        API-->>C: 200 {access, refresh, user}
    else Usuario nuevo
        API-->>C: 200 {needs_registration: true, google_data}
        C->>API: POST /complete-google-registration/<br/>{role, tenant_info, ...}
        API-->>C: 201 {access, refresh, user}
    end
```

### Configuración

La variable `GOOGLE_CLIENT_ID` debe configurarse en `.env` para verificar los tokens de Google.

---

## Sistema de Permisos

### Clases de Permiso

```mermaid
graph TD
    BP["BasePermission (DRF)"]
    
    BP --> IA["IsAdmin<br/>role == ADMIN"]
    BP --> IT["IsTeacher<br/>role == TEACHER"]
    BP --> IS["IsStudent<br/>role == STUDENT"]
    BP --> ITU["IsTutor<br/>role == TUTOR"]
    BP --> IGA["IsGlobalAdmin<br/>is_global_admin == True"]
    BP --> ITA["IsTeacherOrAdmin<br/>role in {ADMIN, TEACHER}"]
    BP --> IOT["IsOwnerTeacherOrAdmin<br/>Object-level: teacher del subject"]
    BP --> ITAA["IsTeacherAttendanceActionAllowed<br/>Action-based routing"]
```

### Matriz de Permisos por Recurso

| Recurso | LIST | CREATE | UPDATE | DELETE |
|---------|------|--------|--------|--------|
| Subjects | Teacher, Admin | Teacher, Admin | Owner Teacher, Admin | Owner Teacher, Admin |
| Exercises | Teacher, Student | Teacher | Owner Teacher | Owner Teacher |
| Results | Teacher, Student | Teacher, Student | Teacher | — |
| Observations | Teacher, Student, Tutor | Teacher | Teacher | Teacher |
| Absences | Teacher, Student, Tutor | Teacher | Teacher | Teacher |
| Announcements | All roles | Admin, Teacher | Admin, Teacher | Admin, Teacher |
| Calendar Events | All roles | Teacher, Admin | Teacher, Admin | Teacher, Admin |
| School Years | Admin | Admin | Admin | Admin |
| Academic Periods | Admin, Teacher | Admin | Admin | Admin |
| Evaluations | Student, Teacher, Admin | Student | — | — |
| Bulletins (student) | Student, Tutor | — | — | — |
| Bulletins (admin) | Admin | — | Admin (approve/issue) | — |
| Users (tenant) | Admin | Admin | Admin | Admin |
| Conversations | Authenticated | Authenticated | — | — |
| Messages | Authenticated | Authenticated | — | — |

### Permiso Default Global

```python
REST_FRAMEWORK = {
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
}
```

Todos los endpoints requieren autenticación excepto los marcados explícitamente como públicos.

---

## Rate Limiting

El sistema implementa rate limiting por endpoint usando `django-ratelimit` con cache backend configurable.

### Configuración

| Variable | Default | Descripción |
|----------|---------|-------------|
| `RATELIMIT_ENABLE` | `True` | Activar/desactivar globalmente |
| `RATELIMIT_USE_CACHE` | `ratelimit` | Cache backend (Redis en prod) |

### Límites por Endpoint

Los decoradores de rate limiting están definidos en `accounts/ratelimit.py` y se aplican a endpoints sensibles como:

- Login: limitado por IP y por email
- Registro: limitado por IP
- Verificación de código: limitado por IP y por usuario
- Reenvío de código: limitado por IP
- Reset de password: limitado por IP

> En tests, el rate limiting se desactiva automáticamente (excepto en `test_ratelimit.py`).

---

## Seguridad de Headers

### Headers configurados

| Header | Valor | Propósito |
|--------|-------|----------|
| `X-Content-Type-Options` | `nosniff` | Prevenir MIME sniffing |
| `X-XSS-Protection` | `1; mode=block` | Filtro XSS del navegador |
| `X-Frame-Options` | `DENY` | Prevenir clickjacking |
| `Content-Security-Policy` | Restrictivo | Controlar fuentes de contenido |

### Content Security Policy (CSP)

```
default-src: 'self'
script-src:  'self', accounts.google.com, cdn.jsdelivr.net
style-src:   'self', 'unsafe-inline', fonts.googleapis.com
img-src:     'self', data:, https://*
font-src:    'self', fonts.gstatic.com, data:
connect-src: 'self', accounts.google.com
frame-src:   'self', accounts.google.com
worker-src:  'self', blob:
```

> En producción, `'unsafe-inline'` para scripts se deshabilita por defecto.

---

## Cookies de Sesión

| Cookie | `HttpOnly` | `SameSite` | `Secure` (prod) |
|--------|-----------|-----------|-----------------|
| Session | ✅ | `Lax` | ✅ |
| CSRF | ✅ | `Lax` | ✅ |

---

## Verificación de Email

```mermaid
sequenceDiagram
    participant U as Usuario
    participant API as Backend
    participant E as Email Provider

    U->>API: POST /register/ {email, password, ...}
    API->>API: Crear User (is_email_verified=False)
    API->>API: Generar código 6 dígitos
    API->>E: Enviar email con código
    API-->>U: 201 {user_id, message: "Verifica tu email"}
    
    U->>API: POST /verify-code/ {email, code}
    API->>API: Validar código (no usado, no expirado)
    API->>API: user.is_email_verified = True
    API-->>U: 200 {access, refresh, user}
```

Los códigos de verificación:
- Son de **6 dígitos** numéricos
- Expiran en **15 minutos**
- Se invalidan los anteriores al crear uno nuevo
- Tipos: `EMAIL_VERIFICATION` y `PASSWORD_RESET`

---

## Email Delivery con Failover

El sistema implementa failover automático entre múltiples proveedores de email:

```mermaid
graph LR
    A["Enviar email"] --> B{"Brevo"}
    B -->|Fallo/Cuota| C{"Resend"}
    C -->|Fallo/Cuota| D{"MailerSend"}
    D -->|Fallo/Cuota| E{"Mailtrap"}
    E -->|Fallo/Cuota| F["Django SMTP<br/>(último fallback)"]
```

Cada proveedor tiene:
- **Cuota mensual** configurable
- **Cooldown** después de fallo (300s por defecto)
- **Timeout** de request (8s por defecto)

Configurado via `EMAIL_PROVIDER_ORDER` en `.env`.
