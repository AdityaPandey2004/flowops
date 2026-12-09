import os
import unittest

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-for-unit-tests-at-least-32-bytes")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import app


class TestWorkflowRunsApi(unittest.TestCase):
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
        self.client = TestClient(app)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=self.engine)
        self.engine.dispose()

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

    def _create_workflow(self, headers: dict[str, str], definition: dict) -> int:
        res = self.client.post(
            "/api/v1/workflows",
            headers=headers,
            json={"name": "API Test Flow", "definition": definition},
        )
        self.assertEqual(res.status_code, 201)
        return res.json()["id"]

    def test_requires_authentication(self) -> None:
        res = self.client.post("/api/v1/workflows/1/run", json={"input_data": {}})
        self.assertEqual(res.status_code, 401)

        res_get = self.client.get("/api/v1/workflows/1/runs/1")
        self.assertEqual(res_get.status_code, 401)

    def test_ownership_enforced(self) -> None:
        owner_headers = self._register_and_login("owner@example.com")
        other_headers = self._register_and_login("other@example.com")

        workflow_id = self._create_workflow(
            owner_headers,
            {
                "nodes": [
                    {
                        "id": "t1",
                        "type": "workflow",
                        "position": {"x": 0, "y": 0},
                        "data": {"label": "Start", "kind": "trigger"},
                    }
                ],
                "edges": [],
            },
        )

        # Other user cannot run or list runs for owner's workflow
        run_res = self.client.post(
            f"/api/v1/workflows/{workflow_id}/run",
            headers=other_headers,
            json={"input_data": {}},
        )
        self.assertEqual(run_res.status_code, 404)

        list_res = self.client.get(
            f"/api/v1/workflows/{workflow_id}/runs",
            headers=other_headers,
        )
        self.assertEqual(list_res.status_code, 404)

    def test_run_and_retrieve_workflow_run_and_steps(self) -> None:
        headers = self._register_and_login("builder@example.com")
        workflow_id = self._create_workflow(
            headers,
            {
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
            },
        )

        run_res = self.client.post(
            f"/api/v1/workflows/{workflow_id}/run",
            headers=headers,
            json={"input_data": {"ok": True, "source": "manual-test"}},
        )
        self.assertEqual(run_res.status_code, 201)
        body = run_res.json()
        self.assertEqual(body["workflow_id"], workflow_id)
        self.assertEqual(body["status"], "completed")
        self.assertEqual(body["input_data"], {"ok": True, "source": "manual-test"})
        self.assertEqual(len(body["step_runs"]), 2)

        run_id = body["id"]
        get_res = self.client.get(
            f"/api/v1/workflows/{workflow_id}/runs/{run_id}",
            headers=headers,
        )
        self.assertEqual(get_res.status_code, 200)
        detail = get_res.json()
        self.assertEqual(detail["id"], run_id)
        self.assertEqual(detail["step_runs"][0]["node_id"], "t1")
        self.assertEqual(detail["step_runs"][1]["output_data"]["branch"], "true")

        list_res = self.client.get(
            f"/api/v1/workflows/{workflow_id}/runs",
            headers=headers,
        )
        self.assertEqual(list_res.status_code, 200)
        self.assertEqual(len(list_res.json()), 1)

    def test_invalid_dag_returns_422(self) -> None:
        headers = self._register_and_login("dag@example.com")
        workflow_id = self._create_workflow(
            headers,
            {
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
            },
        )

        res = self.client.post(
            f"/api/v1/workflows/{workflow_id}/run",
            headers=headers,
        )
        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()["detail"]["code"], "self_loop")


if __name__ == "__main__":
    unittest.main()
