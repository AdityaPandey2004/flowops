import asyncio
import hashlib
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-for-unit-tests-at-least-32-bytes")

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.webhooks import MAX_WEBHOOK_BODY_BYTES, _read_limited_body
from app.core.database import Base, get_db
from app.main import app
from app.models.workflow import Workflow
from app.services.executor import execute_workflow
from app.services.webhooks import verify_webhook_secret, hash_webhook_secret

SECRET_HEADER = "X-FlowOps-Webhook-Secret"

TRIGGER_CONDITION_DEFINITION = {
    "nodes": [
        {
            "id": "t1",
            "type": "workflow",
            "position": {"x": 0, "y": 0},
            "data": {"label": "Webhook", "kind": "trigger"},
        },
        {
            "id": "c1",
            "type": "workflow",
            "position": {"x": 200, "y": 0},
            "data": {
                "label": "Check",
                "kind": "condition",
                "config": {
                    "left": "trigger.ok",
                    "operator": "eq",
                    "right": True,
                },
            },
        },
    ],
    "edges": [
        {
            "id": "e1",
            "source": "t1",
            "target": "c1",
            "sourceHandle": None,
            "targetHandle": None,
            "type": "default",
        }
    ],
}

# The HTTP node is rejected by the executor's SSRF guard before any network
# access, so this fails deterministically and offline.
FAILING_DEFINITION = {
    "nodes": [
        {
            "id": "t1",
            "type": "workflow",
            "position": {"x": 0, "y": 0},
            "data": {"label": "Webhook", "kind": "trigger"},
        },
        {
            "id": "h1",
            "type": "workflow",
            "position": {"x": 200, "y": 0},
            "data": {
                "label": "Call",
                "kind": "http",
                "config": {"url": "http://localhost/internal"},
            },
        },
    ],
    "edges": [
        {
            "id": "e1",
            "source": "t1",
            "target": "h1",
            "sourceHandle": None,
            "targetHandle": None,
            "type": "default",
        }
    ],
}


class _FakeRequest:
    """Minimal stand-in for starlette's Request, for body-limit unit tests."""

    def __init__(self, chunks: list[bytes], headers: dict[str, str] | None = None):
        self.headers = headers or {}
        self._chunks = chunks

    async def stream(self):
        for chunk in self._chunks:
            yield chunk


class TestWebhooksApi(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=self.engine)
        self.SessionLocal = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
        )

        def override_get_db():
            db = self.SessionLocal()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_get_db

        self.session_local_patch = patch(
            "app.api.webhooks.SessionLocal",
            self.SessionLocal,
        )
        self.session_local_patch.start()
        self.addCleanup(self.session_local_patch.stop)

        self.client = TestClient(app)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=self.engine)
        self.engine.dispose()

    # ---- helpers -------------------------------------------------------

    def _register_and_login(self, email: str, password: str = "password123") -> dict[str, str]:
        reg = self.client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": password},
        )
        self.assertEqual(reg.status_code, 201)

        login = self.client.post(
            "/api/v1/auth/login",
            data={"username": email, "password": password},
        )
        self.assertEqual(login.status_code, 200)
        token = login.json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    def _create_workflow(self, headers: dict[str, str], definition: dict | None = None) -> int:
        res = self.client.post(
            "/api/v1/workflows",
            headers=headers,
            json={
                "name": "Webhook Test Flow",
                "definition": definition or TRIGGER_CONDITION_DEFINITION,
            },
        )
        self.assertEqual(res.status_code, 201)
        return res.json()["id"]

    def _rotate(self, headers: dict[str, str], workflow_id: int) -> dict:
        res = self.client.post(
            f"/api/v1/workflows/{workflow_id}/webhook/rotate",
            headers=headers,
        )
        self.assertEqual(res.status_code, 200)
        return res.json()

    def _setup_webhook(self, definition: dict | None = None):
        """Create an owner, a workflow and webhook credentials."""
        headers = self._register_and_login("owner@example.com")
        workflow_id = self._create_workflow(headers, definition)
        creds = self._rotate(headers, workflow_id)
        return headers, workflow_id, creds["webhook_id"], creds["webhook_secret"]

    def _trigger(self, webhook_id: str, secret: str | None, **kwargs):
        headers = {SECRET_HEADER: secret} if secret is not None else {}
        return self.client.post(
            f"/api/v1/webhooks/{webhook_id}",
            headers=headers,
            **kwargs,
        )

    def _list_runs(self, headers: dict[str, str], workflow_id: int) -> list[dict]:
        res = self.client.get(
            f"/api/v1/workflows/{workflow_id}/runs",
            headers=headers,
        )
        self.assertEqual(res.status_code, 200)
        return res.json()

    # ---- 1-2: rotation -------------------------------------------------

    def test_owner_can_rotate_credentials(self) -> None:
        headers = self._register_and_login("owner@example.com")
        workflow_id = self._create_workflow(headers)

        first = self.client.post(
            f"/api/v1/workflows/{workflow_id}/webhook/rotate",
            headers=headers,
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.headers.get("cache-control"), "no-store")
        body = first.json()
        self.assertEqual(set(body), {"webhook_id", "webhook_secret"})
        self.assertTrue(body["webhook_id"])
        self.assertGreaterEqual(len(body["webhook_secret"]), 32)

        second = self._rotate(headers, workflow_id)
        self.assertEqual(second["webhook_id"], body["webhook_id"])
        self.assertNotEqual(second["webhook_secret"], body["webhook_secret"])

    def test_non_owner_cannot_rotate_credentials(self) -> None:
        owner_headers = self._register_and_login("owner@example.com")
        other_headers = self._register_and_login("other@example.com")
        workflow_id = self._create_workflow(owner_headers)

        res = self.client.post(
            f"/api/v1/workflows/{workflow_id}/webhook/rotate",
            headers=other_headers,
        )
        self.assertEqual(res.status_code, 404)

        missing = self.client.post(
            "/api/v1/workflows/99999/webhook/rotate",
            headers=owner_headers,
        )
        self.assertEqual(missing.status_code, 404)

        anonymous = self.client.post(
            f"/api/v1/workflows/{workflow_id}/webhook/rotate"
        )
        self.assertEqual(anonymous.status_code, 401)

        with self.SessionLocal() as db:
            workflow = db.get(Workflow, workflow_id)
            self.assertIsNone(workflow.webhook_id)
            self.assertIsNone(workflow.webhook_secret_hash)

    # ---- 3: no leakage -------------------------------------------------

    def test_workflow_responses_never_expose_secret_or_hash(self) -> None:
        headers, workflow_id, webhook_id, secret = self._setup_webhook()
        secret_hash = hashlib.sha256(secret.encode("utf-8")).hexdigest()

        responses = [
            self.client.get(f"/api/v1/workflows/{workflow_id}", headers=headers),
            self.client.get("/api/v1/workflows", headers=headers),
            self.client.put(
                f"/api/v1/workflows/{workflow_id}",
                headers=headers,
                json={"name": "Renamed"},
            ),
        ]
        for res in responses:
            self.assertEqual(res.status_code, 200)
            self.assertNotIn(secret, res.text)
            self.assertNotIn(secret_hash, res.text)
            self.assertNotIn("webhook_secret", res.text)

        # The public identifier is visible to the owner; the credentials are not.
        self.assertEqual(responses[0].json()["webhook_id"], webhook_id)

        # Only the hash is persisted.
        with self.SessionLocal() as db:
            workflow = db.get(Workflow, workflow_id)
            self.assertEqual(workflow.webhook_secret_hash, secret_hash)
            self.assertNotEqual(workflow.webhook_secret_hash, secret)

        # A PUT cannot overwrite credentials, even if the body tries to.
        self.client.put(
            f"/api/v1/workflows/{workflow_id}",
            headers=headers,
            json={"webhook_id": "hijacked", "webhook_secret_hash": "x"},
        )
        with self.SessionLocal() as db:
            workflow = db.get(Workflow, workflow_id)
            self.assertEqual(workflow.webhook_id, webhook_id)
            self.assertEqual(workflow.webhook_secret_hash, secret_hash)

    # ---- 4-6: successful execution -------------------------------------

    def test_valid_webhook_executes_workflow(self) -> None:
        headers, workflow_id, webhook_id, secret = self._setup_webhook()
        payload = {"ok": True, "source": "webhook-test"}

        res = self._trigger(webhook_id, secret, json=payload)
        self.assertEqual(res.status_code, 201)
        body = res.json()
        self.assertEqual(body["workflow_id"], workflow_id)
        self.assertEqual(body["status"], "completed")
        self.assertEqual(body["trigger_type"], "webhook")
        self.assertEqual(body["input_data"], payload)
        self.assertEqual(len(body["step_runs"]), 2)
        self.assertEqual(body["step_runs"][0]["output_data"], payload)
        self.assertEqual(body["step_runs"][1]["output_data"]["branch"], "true")

        # The run is persisted and visible through the normal run history.
        runs = self._list_runs(headers, workflow_id)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["id"], body["id"])
        self.assertEqual(runs[0]["trigger_type"], "webhook")

    def test_executor_receives_correct_payload(self) -> None:
        _, workflow_id, webhook_id, secret = self._setup_webhook()
        payload = {"ok": True, "nested": {"amount": 250, "tags": ["a", "b"]}}

        captured = {}

        def capture_execution(db, workflow, **kwargs):
            captured["workflow_id"] = workflow.id
            captured.update(kwargs)
            return execute_workflow(db, workflow, **kwargs)

        with patch(
            "app.api.webhooks.execute_workflow",
            side_effect=capture_execution,
        ) as spy:
            res = self._trigger(webhook_id, secret, json=payload)

        self.assertEqual(res.status_code, 201)
        spy.assert_called_once()
        self.assertEqual(captured["workflow_id"], workflow_id)
        self.assertEqual(captured["input_data"], payload)
        self.assertEqual(captured["trigger_type"], "webhook")

    # ---- 7-8: rejected credentials -------------------------------------

    def test_missing_secret_is_rejected(self) -> None:
        headers, workflow_id, webhook_id, _ = self._setup_webhook()

        res = self._trigger(webhook_id, None, json={"ok": True})
        self.assertEqual(res.status_code, 401)
        self.assertEqual(self._list_runs(headers, workflow_id), [])

    def test_incorrect_secret_is_rejected_without_revealing_webhook_id(self) -> None:
        headers, workflow_id, webhook_id, _ = self._setup_webhook()

        wrong = self._trigger(webhook_id, "not-the-secret", json={"ok": True})
        empty = self._trigger(webhook_id, "", json={"ok": True})
        unknown = self._trigger("unknown-webhook-id", "not-the-secret", json={"ok": True})
        unknown_no_header = self._trigger("unknown-webhook-id", None, json={"ok": True})
        malformed_id = self._trigger("bad%00id", "x", json={"ok": True})

        for res in (wrong, empty, unknown, unknown_no_header, malformed_id):
            self.assertEqual(res.status_code, 401)
            self.assertEqual(res.json(), wrong.json())

        self.assertEqual(self._list_runs(headers, workflow_id), [])

    # ---- 9: rotation invalidates -------------------------------------

    def test_rotation_invalidates_old_secret(self) -> None:
        headers, workflow_id, webhook_id, old_secret = self._setup_webhook()
        payload = {"ok": True}

        self.assertEqual(
            self._trigger(webhook_id, old_secret, json=payload).status_code, 201
        )

        new_creds = self._rotate(headers, workflow_id)
        self.assertEqual(new_creds["webhook_id"], webhook_id)

        old_attempt = self._trigger(webhook_id, old_secret, json=payload)
        self.assertEqual(old_attempt.status_code, 401)

        new_attempt = self._trigger(
            webhook_id, new_creds["webhook_secret"], json=payload
        )
        self.assertEqual(new_attempt.status_code, 201)

    # ---- 10: inactive ------------------------------------------------

    def test_inactive_workflow_cannot_be_triggered(self) -> None:
        headers, workflow_id, webhook_id, secret = self._setup_webhook()

        deactivate = self.client.put(
            f"/api/v1/workflows/{workflow_id}",
            headers=headers,
            json={"is_active": False},
        )
        self.assertEqual(deactivate.status_code, 200)

        res = self._trigger(webhook_id, secret, json={"ok": True})
        self.assertEqual(res.status_code, 403)
        self.assertEqual(self._list_runs(headers, workflow_id), [])

        # A caller without the secret learns nothing about the inactive state.
        stranger = self._trigger(webhook_id, "wrong", json={"ok": True})
        self.assertEqual(stranger.status_code, 401)

    # ---- 11-12: payload validation -------------------------------------

    def test_non_object_json_payloads_are_rejected(self) -> None:
        headers, workflow_id, webhook_id, secret = self._setup_webhook()
        json_header = {"Content-Type": "application/json"}

        for raw in (b"[]", b'[{"ok": true}]', b'"text"', b"123", b"null", b"true"):
            res = self.client.post(
                f"/api/v1/webhooks/{webhook_id}",
                headers={SECRET_HEADER: secret, **json_header},
                content=raw,
            )
            self.assertEqual(res.status_code, 422, raw)

        for raw in (b"", b"{not json", b'{"a": NaN}', b'{"a": Infinity}'):
            res = self.client.post(
                f"/api/v1/webhooks/{webhook_id}",
                headers={SECRET_HEADER: secret, **json_header},
                content=raw,
            )
            self.assertEqual(res.status_code, 400, raw)

        self.assertEqual(self._list_runs(headers, workflow_id), [])

    def test_oversized_payload_is_rejected(self) -> None:
        headers, workflow_id, webhook_id, secret = self._setup_webhook()

        too_big = {"ok": True, "blob": "x" * (MAX_WEBHOOK_BODY_BYTES + 1024)}
        res = self._trigger(webhook_id, secret, json=too_big)
        self.assertEqual(res.status_code, 413)
        self.assertEqual(self._list_runs(headers, workflow_id), [])

        # Authentication happens before the body is considered.
        unauthenticated = self._trigger(webhook_id, "wrong", json=too_big)
        self.assertEqual(unauthenticated.status_code, 401)

        # A reasonably large payload under the limit is still accepted.
        large_ok = {"ok": True, "blob": "x" * (100 * 1024)}
        accepted = self._trigger(webhook_id, secret, json=large_ok)
        self.assertEqual(accepted.status_code, 201)

    def test_body_limit_is_enforced_without_content_length(self) -> None:
        limit = 1024

        single_oversized_chunk = _FakeRequest([b"x" * (limit + 1)])
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(_read_limited_body(single_oversized_chunk, limit))
        self.assertEqual(ctx.exception.status_code, 413)

        too_large = _FakeRequest([b"a" * 600, b"b" * 600])
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(_read_limited_body(too_large, limit))
        self.assertEqual(ctx.exception.status_code, 413)

        declared = _FakeRequest([b"{}"], headers={"content-length": str(limit + 1)})
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(_read_limited_body(declared, limit))
        self.assertEqual(ctx.exception.status_code, 413)

        garbage = _FakeRequest([b"{}"], headers={"content-length": "abc"})
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(_read_limited_body(garbage, limit))
        self.assertEqual(ctx.exception.status_code, 400)

        ok = _FakeRequest([b"{", b"}"])
        self.assertEqual(asyncio.run(_read_limited_body(ok, limit)), b"{}")

    def test_workflow_update_rejects_null_for_non_nullable_fields(self) -> None:
        headers, workflow_id, _, _ = self._setup_webhook()

        for field in ("name", "definition", "is_active"):
            with self.subTest(field=field):
                response = self.client.put(
                    f"/api/v1/workflows/{workflow_id}",
                    headers=headers,
                    json={field: None},
                )
                self.assertEqual(response.status_code, 422)

        workflow = self.client.get(
            f"/api/v1/workflows/{workflow_id}",
            headers=headers,
        ).json()
        self.assertEqual(workflow["name"], "Webhook Test Flow")
        self.assertTrue(workflow["is_active"])

    # ---- 13: failures persisted ----------------------------------------

    def test_execution_failure_is_persisted(self) -> None:
        headers, workflow_id, webhook_id, secret = self._setup_webhook(
            FAILING_DEFINITION
        )

        res = self._trigger(webhook_id, secret, json={"ok": True})
        # Same convention as the manual endpoint: the failed run is returned.
        self.assertEqual(res.status_code, 201)
        body = res.json()
        self.assertEqual(body["status"], "failed")
        self.assertEqual(body["trigger_type"], "webhook")
        self.assertIn("localhost", body["error"])
        self.assertEqual(
            [step["status"] for step in body["step_runs"]],
            ["completed", "failed"],
        )

        runs = self._list_runs(headers, workflow_id)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["id"], body["id"])
        self.assertEqual(runs[0]["status"], "failed")
        self.assertEqual(runs[0]["step_runs"][1]["status"], "failed")

    def test_invalid_dag_returns_422_without_creating_a_run(self) -> None:
        looping = {
            "nodes": [
                {
                    "id": "1",
                    "type": "workflow",
                    "position": {"x": 0, "y": 0},
                    "data": {"label": "Loop", "kind": "trigger"},
                }
            ],
            "edges": [
                {
                    "id": "e1",
                    "source": "1",
                    "target": "1",
                    "sourceHandle": None,
                    "targetHandle": None,
                    "type": "default",
                }
            ],
        }
        headers, workflow_id, webhook_id, secret = self._setup_webhook(looping)

        res = self._trigger(webhook_id, secret, json={})
        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()["detail"]["code"], "self_loop")
        self.assertEqual(self._list_runs(headers, workflow_id), [])

    # ---- 14: manual execution unchanged --------------------------------

    def test_manual_execution_is_unchanged(self) -> None:
        headers, workflow_id, webhook_id, secret = self._setup_webhook()

        # Manual runs still use JWT only and never need the webhook secret.
        res = self.client.post(
            f"/api/v1/workflows/{workflow_id}/run",
            headers=headers,
            json={"input_data": {"ok": True}},
        )
        self.assertEqual(res.status_code, 201)
        body = res.json()
        self.assertEqual(body["status"], "completed")
        self.assertEqual(body["trigger_type"], "manual")
        self.assertEqual(len(body["step_runs"]), 2)

        # The webhook secret does not authorise the JWT-protected endpoint.
        res = self.client.post(
            f"/api/v1/workflows/{workflow_id}/run",
            headers={SECRET_HEADER: secret},
            json={"input_data": {}},
        )
        self.assertEqual(res.status_code, 401)

        # Manual and webhook runs coexist in one history, newest first.
        self.assertEqual(
            self._trigger(webhook_id, secret, json={"ok": False}).status_code, 201
        )
        types = [run["trigger_type"] for run in self._list_runs(headers, workflow_id)]
        self.assertEqual(types, ["webhook", "manual"])


class TestWebhookSecretVerification(unittest.TestCase):
    def test_verify_webhook_secret(self) -> None:
        stored = hash_webhook_secret("correct-secret")

        self.assertTrue(verify_webhook_secret("correct-secret", stored))
        self.assertFalse(verify_webhook_secret("wrong-secret", stored))
        self.assertFalse(verify_webhook_secret("", stored))
        self.assertFalse(verify_webhook_secret(None, stored))
        self.assertFalse(verify_webhook_secret("correct-secret", None))
        self.assertFalse(verify_webhook_secret(None, None))
        # The stored hash itself is not an acceptable secret.
        self.assertFalse(verify_webhook_secret(stored, stored))


if __name__ == "__main__":
    unittest.main()
