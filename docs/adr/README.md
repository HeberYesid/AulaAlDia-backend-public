# Architecture Decision Records (ADRs)

Este directorio contiene los **Architecture Decision Records (ADRs)** del backend de AulaAlDía.

## ¿Qué es un ADR?
Un ADR es un documento corto que describe una decisión arquitectónica importante tomada en el proyecto, junto con su contexto y las consecuencias de esa decisión. 

Los ADRs nos ayudan a entender **POR QUÉ** el sistema está diseñado de la forma en que está, previniendo que en el futuro alguien cambie cosas fundamentales sin entender las razones originales (el clásico "Chesterton's fence").

## Índice de Decisiones

| ID | Decisión | Estado |
|----|----------|--------|
| [0001](./0001-multi-tenancy-por-fk.md) | Multi-Tenancy mediante Foreign Key (Shared DB) | Aceptada |
| [0002](./0002-auditoria-por-middleware.md) | Sistema de auditoría centralizado en Middleware | Aceptada |
| [0003](./0003-email-failover-multiprovider.md) | Failover automático multi-proveedor para emails | Aceptada |
| [0004](./0004-rbac-roles-en-modelo-usuario.md) | Role-Based Access Control (RBAC) integrado en el modelo User | Aceptada |
| [0005](./0005-autenticacion-stateless-jwt.md) | Autenticación stateless mediante JWT | Aceptada |

---

## Template para nuevos ADRs

Si vas a tomar una decisión arquitectónica que afecte el sistema (agregar una herramienta clave, cambiar un patrón estructural, etc.), copiá este template en un nuevo archivo `XXXX-nombre-de-la-decision.md`:

```markdown
# [Título corto de la decisión]

- **Estado:** [Propuesta | Aceptada | Rechazada | Deprecada | Reemplazada por ADR-XXXX]
- **Fecha:** [YYYY-MM-DD]

## Contexto y Problema

[Explicá el contexto y por qué necesitamos tomar una decisión. ¿Cuál es el problema que estamos resolviendo?]

## Decisión

[La decisión que tomamos. Sé claro y directo.]

## Consecuencias

[Lo bueno, lo malo y lo feo de esta decisión.]
- ✅ **Positivo:** [Ventaja]
- ❌ **Negativo:** [Desventaja o trade-off]
- ⚠️ **Riesgo:** [Algo a tener en cuenta]
```
