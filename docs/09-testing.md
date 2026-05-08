# 9. Testing

## Stack de Testing

| Herramienta | Versión | Propósito |
|-------------|---------|-----------|
| pytest | 9.0 | Test runner |
| pytest-django | 4.12 | Integración Django |
| pytest-cov | 7.1 | Cobertura de código |
| factory-boy | 3.3 | Fábricas de datos |
| faker | 22.6 | Generación de datos falsos |

## Configuración

### `pytest.ini`

```ini
[pytest]
DJANGO_SETTINGS_MODULE = config.settings
python_files = tests.py test_*.py *_tests.py
```

### `conftest.py` (raíz)

Fixtures globales disponibles en todos los tests:

| Fixture | Descripción |
|---------|-------------|
| `api_client` | `APIClient()` de DRF |
| `user_data` | Dict con datos de usuario de ejemplo |
| `create_user` | Factory function para crear usuarios |
| `student_user` | Usuario con role `STUDENT` |
| `teacher_user` | Usuario con role `TEACHER` |
| `tutor_user` | Usuario con role `TUTOR` |
| `admin_user` | Usuario con role `ADMIN` (staff + superuser) |
| `authenticated_client` | APIClient con estudiante autenticado |
| `teacher_client` | APIClient con profesor autenticado |
| `admin_client` | APIClient con admin autenticado |
| `assign_user_to_tenant` | Helper para asignar usuario a un tenant |

### Aislamiento de Rate Limiting

```python
@pytest.fixture(autouse=True)
def isolate_ratelimit_state(settings, request):
    """Keep rate-limit state isolated across tests."""
    is_ratelimit_suite = "test_ratelimit.py" in request.node.nodeid
    settings.RATELIMIT_ENABLE = True if is_ratelimit_suite else False
    # Clear cache before and after each test
```

El rate limiting se desactiva automáticamente en TODOS los tests excepto los de `test_ratelimit.py`, evitando falsos 429.

---

## Estructura de Tests

```
AulaAlDia-Backend/
├── conftest.py                     # Fixtures globales
├── accounts/
│   └── tests/
│       ├── test_api.py             # Tests de endpoints auth
│       ├── test_ratelimit.py       # Tests de rate limiting
│       └── ...
├── courses/
│   └── tests/
│       ├── test_api.py             # Tests de endpoints académicos
│       ├── test_performance.py     # Tests de N+1 queries
│       └── ...
├── messaging/
│   └── tests/
│       └── ...
├── notifications/
│   └── tests/
│       └── ...
└── config/
    └── tests/
        └── ...
```

---

## Ejecutar Tests

### Suite completa

```powershell
uv run pytest
```

### Un archivo específico

```powershell
uv run pytest accounts/tests/test_api.py
```

### Un test específico

```powershell
uv run pytest accounts/tests/test_api.py::TestLogin::test_login_success
```

### Con cobertura

```powershell
uv run pytest --cov

# Generar reporte HTML
uv run pytest --cov --cov-report=html
# → Abre htmlcov/index.html
```

### Con output detallado

```powershell
uv run pytest -v              # Verbose
uv run pytest -s              # Sin captura de print/stdout
uv run pytest --tb=short      # Traceback corto
uv run pytest -x              # Parar al primer fallo
```

---

## Patrones de Testing

### Test de Endpoint Básico

```python
@pytest.mark.django_db
class TestMyEndpoint:
    def test_requires_auth(self, api_client):
        response = api_client.get("/api/v1/courses/subjects/")
        assert response.status_code == 401

    def test_list_scoped_by_tenant(self, teacher_client, tenant):
        # Setup: crear datos en el tenant
        response = teacher_client.get("/api/v1/courses/subjects/")
        assert response.status_code == 200
        # Verificar que solo retorna datos del tenant correcto
```

### Test con Tenant

```python
@pytest.mark.django_db
class TestTenantScoping:
    def test_student_sees_only_own_tenant_data(
        self, api_client, student_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Test", slug="test")
        assign_user_to_tenant(student_user, tenant)
        api_client.force_authenticate(user=student_user)
        
        response = api_client.get("/api/v1/courses/my-enrollments/")
        assert response.status_code == 200
```

### Test de Performance (N+1)

```python
@pytest.mark.django_db
class TestQueryPerformance:
    def test_dashboard_constant_queries(self, ...):
        with CaptureQueriesContext(connection) as ctx:
            response = client.get("/api/v1/courses/student-dashboard/")
        
        assert response.status_code == 200
        assert len(ctx.captured_queries) <= EXPECTED_QUERY_COUNT
```

---

## Convenciones

| Convención | Detalle |
|-----------|---------|
| Naming | `test_<behavior>` (descriptivo basado en comportamiento) |
| Marcadores | `@pytest.mark.django_db` para tests que tocan BD |
| Aislamiento | Cada test crea sus propios datos, no depende de estado global |
| Fixtures | Preferir fixtures de `conftest.py` sobre setup manual |
| Assertions | Verificar status code + estructura del response |
| Tenant | Siempre verificar que el scoping por tenant funciona |

---

## Cobertura Actual

Para ver el estado actual de cobertura:

```powershell
uv run pytest --cov --cov-report=term-missing
```

El reporte HTML se genera en `htmlcov/` y está incluido en `.gitignore`.
