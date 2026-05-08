# 0005: Autenticación stateless mediante JWT

- **Estado:** Aceptada
- **Fecha:** 2026-05-08

## Contexto y Problema

El cliente principal de AulaAlDía es una Single Page Application (SPA) en React. Necesitábamos un método de autenticación entre el Frontend y el Backend Django.

Podíamos usar autenticación por Sesiones (Cookies enviadas al browser) o autenticación por Tokens (JWT enviado en headers `Authorization: Bearer <token>`).

## Decisión

Elegimos usar **JSON Web Tokens (JWT)** con `djangorestframework-simplejwt`.

Decidimos enviar los tokens explícitamente en el response body durante el login y dejar que el Frontend sea responsable de almacenarlos (localStorage o memory) y adjuntarlos en cada request HTTP.

Inyectamos un claim personalizado en el JWT que incluye el `tenant_id` y `role` del usuario.

## Consecuencias

- ✅ **Positivo:** Completamente stateless. Django no necesita validar contra la base de datos la tabla de sesiones (django_session) en cada request, el JWT contiene la información necesaria (user_id, rol).
- ✅ **Positivo:** Escalabilidad. Si desplegamos AulaAlDía en 10 servidores distintos, no nos tenemos que preocupar por sincronizar o centralizar una base de datos de sesiones en memoria; el JWT vale por sí solo.
- ✅ **Positivo:** Facilita el desarrollo mobile a futuro.
- ❌ **Negativo:** Mayor riesgo XSS en el frontend si se guarda en LocalStorage en lugar de cookies HttpOnly.
- ❌ **Negativo:** Invalidez de tokens ("logout real"). Al ser stateless, un token JWT es válido hasta que expire. Deshabilitar `BLACKLIST_AFTER_ROTATION` en SimpleJWT significa que los access tokens siguen vivos aunque se cierre sesión (por suerte duran solo 60 minutos).
