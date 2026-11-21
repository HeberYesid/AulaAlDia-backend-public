# Planes de CI/CD — AulaAlDía Backend

| Orden | Plan | Dependencias | Estado |
|---|---|---|---|
| P0 | [Recuperar el workflow funcional](001-recuperar-ci.md) | — | Pendiente |
| P2a | [Verificar migraciones e aislamiento sobre PostgreSQL](002-postgresql-y-aislamiento.md) | P0 | Pendiente |

Alcance transversal: P0–P2, no P3. Orden recomendado: **P0 → [P1: piloto en investment-tracker](../../../investment-tracker/plans/001-piloto-cicd.md) → P2a → [P2b: navegador con backend real](../../AulaAlDia-Frontend/advisor-plans/001-e2e-con-backend.md)**. P1 no es dependencia técnica de P2a; P2b sí requiere una versión identificada y verificada del backend P2a. Los enlaces cruzados son para la disposición local de los repositorios; cada plan contiene sus propias instrucciones.

No se consideran evidencia de calidad un YAML que solo se puede leer, el formato de un PR ni un `/health/` que no prueba el acceso a datos. Para declarar un hito hecho, registrar separadamente la verificación local y la evidencia en el entorno remoto autorizado.
