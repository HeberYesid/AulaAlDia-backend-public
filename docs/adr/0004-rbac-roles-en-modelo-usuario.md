# 0004: Role-Based Access Control (RBAC) integrado en el modelo User

- **Estado:** Aceptada
- **Fecha:** 2026-05-08

## Contexto y Problema

Para controlar quién puede acceder a qué endpoints, necesitábamos definir perfiles de usuario. Django trae un sistema de grupos y permisos (`Group`, `Permission`), muy flexible y granular.

Sin embargo, AulaAlDía tiene una estructura de roles sumamente rígida y predefinida por el dominio académico: 
- Alguien es un Administrador, un Profesor, un Estudiante, o un Acudiente (Tutor).
- Las reglas de negocio cambian drásticamente basadas en el rol (ej. un Estudiante tiene un Acudiente, un Profesor tiene materias asignadas).

## Decisión

Ignoramos el sistema de grupos de Django (excepto para superusuarios de Django Admin) e implementamos un campo `role` directamente en el modelo de `User` (`role = models.CharField(choices=...)`).

Creamos permisos custom de DRF basados en este campo:
- `IsAdmin`
- `IsTeacher`
- `IsStudent`
- `IsTutor`

## Consecuencias

- ✅ **Positivo:** Evaluación ultra rápida de permisos (`if request.user.role == "ADMIN"`). No requiere joins con tablas asociativas de grupos/permisos de Django.
- ✅ **Positivo:** Lógica de negocio más fácil de leer.
- ✅ **Positivo:** Reduce la complejidad del registro de usuarios (solo le asignamos el rol string, no hay que buscar instancias de `Group` en BD).
- ❌ **Negativo:** Falta de granularidad. Si el día de mañana un colegio dice "quiero que este estudiante específico pueda subir anuncios (comportamiento de admin/profesor)", el sistema no lo soporta sin tocar código, porque los roles son rígidos a nivel de sistema.
