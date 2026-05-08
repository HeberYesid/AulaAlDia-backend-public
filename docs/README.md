# 📚 AulaAlDía Backend — Documentación

Bienvenido a la documentación técnica del backend de **AulaAlDía**, una plataforma SaaS multi-tenant de gestión académica construida con Django 5 y Django REST Framework.

---

## Índice General

| # | Sección | Archivo | Descripción |
|---|---------|---------|-------------|
| 1 | [Visión General](./01-overview.md) | `01-overview.md` | Qué es AulaAlDía, stack tecnológico, arquitectura de alto nivel |
| 2 | [Guía de Inicio Rápido](./02-getting-started.md) | `02-getting-started.md` | Clonar, configurar entorno, correr local |
| 3 | [Estructura del Proyecto](./03-project-structure.md) | `03-project-structure.md` | Mapa de carpetas y responsabilidad de cada módulo |
| 4 | [Modelos de Datos](./04-data-models.md) | `04-data-models.md` | Diagrama ER completo y descripción de cada modelo |
| 5 | [API Reference](./05-api-reference.md) | `05-api-reference.md` | Endpoints agrupados por dominio con métodos y permisos |
| 6 | [Autenticación y Seguridad](./06-auth-and-security.md) | `06-auth-and-security.md` | JWT, Google OAuth, permisos, rate limiting, CSP |
| 7 | [Multi-Tenancy](./07-multi-tenancy.md) | `07-multi-tenancy.md` | Modelo de aislamiento, resolución de tenant, cuotas |
| 8 | [Auditoría y Observabilidad](./08-auditing.md) | `08-auditing.md` | Sistema de audit trails, middleware, logging |
| 9 | [Testing](./09-testing.md) | `09-testing.md` | Ejecutar tests, fixtures compartidos, convenciones |
| 10 | [Despliegue](./10-deployment.md) | `10-deployment.md` | Entornos, variables, Railway, Render, Gunicorn |
| ADR | [Decisiones Arquitectónicas](./adr/README.md) | `adr/README.md` | Registro histórico de decisiones (JWT, failover, etc) |

---

## Cómo usar esta documentación

- **Nuevo en el proyecto?** → Empieza por [Visión General](./01-overview.md) y [Guía de Inicio Rápido](./02-getting-started.md).
- **Necesitás entender los datos?** → [Modelos de Datos](./04-data-models.md) tiene el diagrama ER completo.
- **Vas a tocar un endpoint?** → [API Reference](./05-api-reference.md) lista todos los endpoints con permisos.
- **Trabajando en seguridad?** → [Auth y Seguridad](./06-auth-and-security.md) + [Multi-Tenancy](./07-multi-tenancy.md).
- **Debuggeando?** → [Auditoría](./08-auditing.md) explica el pipeline de observabilidad.

---

> **Última actualización:** Mayo 2026
