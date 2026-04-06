"""Locust baseline scenarios for 1000 concurrent users target."""

import os

from locust import HttpUser, between, task


def _extract_items(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("results"), list):
        return payload["results"]
    return []


class AulaAlDiaUser(HttpUser):
    wait_time = between(1, 3)

    def on_start(self):
        self.access_token = os.getenv("LOADTEST_ACCESS_TOKEN")
        self.active_tenant_id = os.getenv("LOADTEST_TENANT_ID")
        self.last_conversation_id = None

        # For read-heavy baselines, reuse a pre-generated token to avoid
        # creating artificial write contention on login updates.
        if not self.access_token:
            self._login()

    def _auth_headers(self):
        headers = {}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        if self.active_tenant_id:
            headers["X-Tenant-ID"] = self.active_tenant_id
        return headers

    def _login(self):
        email = os.getenv("LOADTEST_EMAIL")
        password = os.getenv("LOADTEST_PASSWORD")
        login_path = os.getenv("LOADTEST_LOGIN_PATH", "/api/v1/auth/login/")

        if not email or not password:
            raise RuntimeError(
                "Set LOADTEST_EMAIL and LOADTEST_PASSWORD before running Locust."
            )

        with self.client.post(
            login_path,
            json={"email": email, "password": password},
            name="POST /auth/login",
            catch_response=True,
        ) as response:
            if response.status_code >= 400:
                response.failure(
                    f"Login failed with status {response.status_code}: {response.text}"
                )
                return

            data = response.json()
            self.access_token = data.get("access")
            self.active_tenant_id = self.active_tenant_id or data.get("active_tenant_id")

            if not self.access_token:
                response.failure("Login response missing access token.")

    def _checked_get(self, path, name):
        with self.client.get(
            path,
            headers=self._auth_headers(),
            name=name,
            catch_response=True,
        ) as response:
            if response.status_code >= 400:
                response.failure(
                    f"Request failed ({response.status_code}) path={path} body={response.text}"
                )
                return None

            return response

    @task(4)
    def list_subjects(self):
        self._checked_get(
            "/api/v1/courses/subjects/?limit=50",
            "GET /courses/subjects",
        )

    @task(3)
    def student_dashboard(self):
        self._checked_get(
            "/api/v1/courses/student-dashboard/",
            "GET /courses/student-dashboard",
        )

    @task(3)
    def list_notifications(self):
        self._checked_get(
            "/api/v1/courses/notifications/?limit=20",
            "GET /courses/notifications",
        )

    @task(2)
    def list_conversations(self):
        response = self._checked_get(
            "/api/v1/messaging/conversations/?limit=20",
            "GET /messaging/conversations",
        )
        if response is None:
            return

        items = _extract_items(response.json())
        if items:
            self.last_conversation_id = items[0].get("id")

    @task(2)
    def list_messages_for_conversation(self):
        if not self.last_conversation_id:
            return

        self._checked_get(
            f"/api/v1/messaging/messages/?conversation={self.last_conversation_id}&limit=50",
            "GET /messaging/messages",
        )
