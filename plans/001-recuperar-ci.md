# P0 — Recuperar el workflow funcional de AulaAlDía Backend

**Estado:** pendiente · **Esfuerzo:** pequeño · **Riesgo:** bajo para el cambio local. Base: `4696d04`. Antes de editar: `git status --short` y `git diff --stat 4696d04..HEAD -- .github/workflows/ci.yml`. Si cambió el archivo, reproducir el fallo en la versión actual antes de proponer un cambio.

## Punto de partida

- `.github/workflows/ci.yml:34–42`: el valor `sqlite:///:memory:` aparece sin comillas. PyYAML rechazó el archivo en la línea 39, columna 42. El texto con el valor entrecomillado se pudo analizar en memoria y conservó los jobs `quality` y `test`. Eso no demuestra que esos jobs funcionen.
- El workflow declara `push` y `pull_request` hacia `main` y `develop`, Ruff, `pip-audit`, `manage.py check --deploy`, migraciones y `pytest` con cobertura mínima del 75 %. `pr-checks.yml` comprueba metadatos del PR y es independiente.
- Usar Python 3.13 y el lockfile `uv.lock`. Leer `AGENTS.md`; `config/settings/local.py` usa SQLite por defecto. Nunca ejecutar las migraciones de este plan contra una base existente de trabajo o producción.

## Pasos y verificación

1. **Corregir y validar el workflow.** En `.github/workflows/ci.yml`, entrecomillar únicamente ese valor. Conservar jobs, disparadores, umbral y nombres de checks durante la recuperación. Ejecutar `actionlint .github/workflows/ci.yml` (instalación/versionado de la herramienta por el ejecutor fuera del repositorio) y `git diff --check`; ambos deben devolver 0. La comprobación con PyYAML es complementaria, no sustituto de `actionlint` ni de una ejecución.
2. **Verificar los comandos en un checkout desechable**, con variables exclusivas de CI. `uv sync --frozen`, `uv run ruff check .`, `uv run pip-audit`, `uv run python manage.py check --deploy` con el entorno sintético declarado en el workflow, `uv run python manage.py migrate --plan`, `uv run python manage.py migrate --noinput`, `uv run python manage.py migrate --check` y `uv run pytest --cov=. --cov-report=term-missing --cov-fail-under=75`. Registrar salidas y advertencias de seguridad; un aviso de `check --deploy` no equivale a un error de salida. No usar `--continue-on-error`, omitir auditoría, bajar cobertura ni desactivar protecciones para pasar. Si falla algo que no sea sintaxis, capturar el error y separar ese trabajo.
3. **Demostrar el check remoto solamente con autorización para publicar el PR y cambiar GitHub.** En un PR de prueba, comprobar en los logs del SHA probado que migraciones y tests ejecutaron, no quedaron omitidos. Para `main`, exigir el check funcional con nombre estable: si se añade más adelante un check agregado, debe ejecutarse aunque falle una dependencia y dar error si un job obligatorio falla, se cancela o se omite. No hacer depender este check de filtros de rutas del workflow. Verificar con una aserción funcional falsa de prueba, sin mezclarla en `main`, que falla e impide el merge; retirar la aserción, confirmar verde. Los checks de título/rama conservan su política actual; cualquier cambio requiere decisión aparte.

**Terminado cuando:** sintaxis y comandos tienen evidencia; el PR autorizado demuestra un ciclo rojo → verde y GitHub bloquea el merge durante el rojo. Si el plan de GitHub no admite protección, marcar ese control como pendiente, no sustituirlo por un check decorativo.

**Límites:** la corrección inicial solo toca `.github/workflows/ci.yml`. P0 no cambia modelos, migraciones, autenticación, políticas remotas, ramas ni hosting por su cuenta. Detenerse si se requieren secretos reales o si el check funcional exige cambiar lógica de producto.
