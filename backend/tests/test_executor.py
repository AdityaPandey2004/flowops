import os
import socket
import unittest
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-for-unit-tests-at-least-32-bytes")

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.user import User
from app.models.workflow import Workflow
from app.services.executor import (
    ExecutionDependencies,
    StepConfigurationError,
    execute_workflow,
)


def make_node(
    node_id: str,
    kind: str,
    label: str = "Node",
    config: dict | None = None,
) -> dict:
    data: dict = {"label": label, "kind": kind}
    if config is not None:
        data["config"] = config
    return {
        "id": node_id,
        "type": "workflow",
        "position": {"x": 0, "y": 0},
        "data": data,
    }


def make_edge(
    source: str,
    target: str,
    source_handle: str | None = None,
    edge_id: str | None = None,
) -> dict:
    return {
        "id": edge_id or f"e-{source}{f':{source_handle}' if source_handle else ''}-{target}",
        "source": source,
        "target": target,
        "sourceHandle": source_handle,
        "targetHandle": None,
        "type": "default",
    }


class TestWorkflowExecutor(unittest.TestCase):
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
        self.db: Session = self.SessionLocal()

        self.user = User(email="runner@example.com", password_hash="hashed")
        self.db.add(self.user)
        self.db.commit()
        self.db.refresh(self.user)
        self.dns_patch = patch(
            "app.services.executor.socket.getaddrinfo",
            return_value=[
                (
                    socket.AF_INET,
                    socket.SOCK_STREAM,
                    6,
                    "",
                    ("93.184.216.34", 443),
                )
            ],
        )
        self.dns_patch.start()

    def test_rejects_non_finite_http_timeout(self) -> None:
        for invalid_timeout in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(timeout=invalid_timeout):
                wf = self._create_workflow(
                    {
                        "nodes": [
                            make_node("t1", "trigger", "Start"),
                            make_node(
                                "h1",
                                "http",
                                "Request",
                                config={
                                    "url": "https://example.com",
                                    "timeout_seconds": invalid_timeout,
                                },
                            ),
                        ],
                        "edges": [make_edge("t1", "h1")],
                    }
                )

                run = execute_workflow(self.db, wf)

                self.assertEqual(run.status, "failed")
                steps = {step.node_id: step for step in run.step_runs}
                self.assertEqual(steps["h1"].status, "failed")
                self.assertIn("timeout_seconds", steps["h1"].error)

    def test_rejects_non_finite_delay(self) -> None:
        for invalid_seconds in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(seconds=invalid_seconds):
                wf = self._create_workflow(
                    {
                        "nodes": [
                            make_node("t1", "trigger", "Start"),
                            make_node(
                                "d1",
                                "delay",
                                "Wait",
                                config={"seconds": invalid_seconds},
                            ),
                        ],
                        "edges": [make_edge("t1", "d1")],
                    }
                )

                run = execute_workflow(self.db, wf)

                self.assertEqual(run.status, "failed")
                steps = {step.node_id: step for step in run.step_runs}
                self.assertEqual(steps["d1"].status, "failed")
                self.assertIn("seconds", steps["d1"].error)

    def test_rejects_non_finite_retry_delay(self) -> None:
        wf = self._create_workflow(
            {
                "nodes": [
                    make_node("t1", "trigger", "Start"),
                    make_node(
                        "d1",
                        "delay",
                        "Wait",
                        config={
                            "seconds": 0,
                            "retry_delay_seconds": float("nan"),
                        },
                    ),
                ],
                "edges": [make_edge("t1", "d1")],
            }
        )

        run = execute_workflow(self.db, wf)

        self.assertEqual(run.status, "failed")
        steps = {step.node_id: step for step in run.step_runs}
        self.assertEqual(steps["d1"].status, "failed")
        self.assertIn("retry_delay_seconds", steps["d1"].error)

    def test_non_finite_condition_numbers_evaluate_false(self) -> None:
        from app.services.executor import _evaluate_comparison

        self.assertFalse(
            _evaluate_comparison("gt", float("nan"), 10)
        )
        self.assertFalse(
            _evaluate_comparison("gt", float("inf"), 10)
        )
        self.assertFalse(
            _evaluate_comparison("lt", 10, "inf")
        )

    def tearDown(self) -> None:
        self.dns_patch.stop()
        self.db.close()
        Base.metadata.drop_all(bind=self.engine)
        self.engine.dispose()

    def _create_workflow(self, definition: dict, name: str = "Test Flow") -> Workflow:
        wf = Workflow(
            name=name,
            owner_id=self.user.id,
            definition=definition,
        )
        self.db.add(wf)
        self.db.commit()
        self.db.refresh(wf)
        return wf

    def test_linear_workflow_and_trigger_propagation(self) -> None:
        slept: list[float] = []
        seen_prompts: list[str] = []

        def fake_ai(model: str, prompt: str) -> str:
            seen_prompts.append(prompt)
            return f"summary({model})"

        wf = self._create_workflow(
            {
                "nodes": [
                    make_node("t1", "trigger", "Start"),
                    make_node("d1", "delay", "Wait", config={"seconds": 1.5}),
                    make_node("a1", "ai", "Summarize", config={"prompt": "Summarize event"}),
                ],
                "edges": [
                    make_edge("t1", "d1"),
                    make_edge("d1", "a1"),
                ],
            }
        )

        deps = ExecutionDependencies(
            sleep_fn=lambda s: slept.append(s),
            ai_generate_fn=fake_ai,
        )
        run = execute_workflow(
            self.db,
            wf,
            input_data={"order_id": 42, "customer": "Ada"},
            deps=deps,
        )

        self.assertEqual(run.status, "completed")
        self.assertIsNotNone(run.started_at)
        self.assertIsNotNone(run.finished_at)
        self.assertEqual(run.input_data, {"order_id": 42, "customer": "Ada"})
        self.assertEqual(slept, [1.5])
        self.assertEqual(len(seen_prompts), 1)
        self.assertIn("Ada", seen_prompts[0])

        steps = {s.node_id: s for s in run.step_runs}
        self.assertEqual(steps["t1"].status, "completed")
        self.assertEqual(steps["t1"].output_data, {"order_id": 42, "customer": "Ada"})
        self.assertEqual(steps["d1"].status, "completed")
        self.assertEqual(steps["d1"].output_data["delayed_seconds"], 1.5)
        self.assertEqual(steps["a1"].status, "completed")
        self.assertEqual(steps["a1"].output_data["text"], "summary(gemini-3.5-flash-lite)")

    def test_unexpected_execution_error_marks_steps_terminal(self) -> None:
        wf = self._create_workflow(
            {
                "nodes": [
                    make_node("t1", "trigger", "Start"),
                    make_node("d1", "delay", "Wait", config={"seconds": 1}),
                    make_node("a1", "ai", "Analyze", config={"prompt": "Analyze"}),
                ],
                "edges": [
                    make_edge("t1", "d1"),
                    make_edge("d1", "a1"),
                ],
            }
        )

        def unexpected_sleep(_: float) -> None:
            raise RuntimeError("Unexpected executor failure")

        run = execute_workflow(
            self.db,
            wf,
            deps=ExecutionDependencies(sleep_fn=unexpected_sleep),
        )

        self.assertEqual(run.status, "failed")
        self.assertIsNotNone(run.finished_at)
        self.assertIn("Unexpected execution error", run.error)

        steps = {step.node_id: step for step in run.step_runs}

        self.assertEqual(steps["t1"].status, "completed")
        self.assertEqual(steps["d1"].status, "failed")
        self.assertEqual(steps["a1"].status, "skipped")

        self.assertIsNotNone(steps["d1"].finished_at)
        self.assertIsNotNone(steps["a1"].finished_at)
        self.assertIn("Unexpected execution error", steps["d1"].error)

    def test_http_node_success_and_failure(self) -> None:
        def ok_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"received": request.method, "url": str(request.url)},
            )

        wf_ok = self._create_workflow(
            {
                "nodes": [
                    make_node(
                        "h1",
                        "http",
                        "Call API",
                        config={
                            "method": "POST",
                            "url": "https://api.example.com/items",
                            "headers": {"X-Test": "1"},
                            "body": {"hello": "world"},
                        },
                    )
                ],
                "edges": [],
            }
        )
        deps_ok = ExecutionDependencies(
            http_client_factory=lambda timeout: httpx.Client(
                transport=httpx.MockTransport(ok_handler),
                timeout=timeout,
            )
        )
        run_ok = execute_workflow(self.db, wf_ok, deps=deps_ok)
        self.assertEqual(run_ok.status, "completed")
        self.assertEqual(run_ok.step_runs[0].output_data["status_code"], 200)
        self.assertEqual(run_ok.step_runs[0].output_data["body"]["received"], "POST")

        def fail_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404, json={"error": "not found"})

        wf_fail = self._create_workflow(
            {
                "nodes": [
                    make_node(
                        "h1",
                        "http",
                        "Call Missing",
                        config={"url": "https://api.example.com/missing", "max_retries": 2},
                    )
                ],
                "edges": [],
            }
        )
        deps_fail = ExecutionDependencies(
            http_client_factory=lambda timeout: httpx.Client(
                transport=httpx.MockTransport(fail_handler),
                timeout=timeout,
            )
        )
        run_fail = execute_workflow(self.db, wf_fail, deps=deps_fail)
        self.assertEqual(run_fail.status, "failed")
        self.assertEqual(run_fail.step_runs[0].status, "failed")
        # 4xx is non-retryable, so only 1 attempt is made
        self.assertEqual(run_fail.step_runs[0].attempt, 1)
        self.assertIn("404", run_fail.step_runs[0].error)

    def test_http_node_rejects_oversized_response(self) -> None:
        def large_response_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                content=b"x" * 1_000_001,
            )

        workflow = self._create_workflow(
            {
                "nodes": [
                    make_node(
                        "h1",
                        "http",
                        "Large Response",
                        config={
                            "url": "https://api.example.com/large",
                        },
                    )
                ],
                "edges": [],
            }
        )

        deps = ExecutionDependencies(
            http_client_factory=lambda timeout: httpx.Client(
                transport=httpx.MockTransport(large_response_handler),
                timeout=timeout,
            )
        )

        run = execute_workflow(self.db, workflow, deps=deps)

        self.assertEqual(run.status, "failed")
        self.assertEqual(run.step_runs[0].status, "failed")
        self.assertIn(
            "HTTP response exceeds the maximum allowed size",
            run.step_runs[0].error,
        )

    def test_http_node_rejects_non_public_urls(self) -> None:
        invalid_urls = [
            "http://localhost",
            "http://127.0.0.1",
            "http://192.168.1.10",
            "http://10.0.0.1",
            "http://169.254.169.254",
            "http://[::1]",
            "http://metadata.google.internal",
        ]

        for url in invalid_urls:
            with self.subTest(url=url):
                wf = self._create_workflow(
                    {
                        "nodes": [
                            make_node(
                                "h1",
                                "http",
                                "Request",
                                config={"url": url},
                            )
                        ],
                        "edges": [],
                    }
                )

                run = execute_workflow(self.db, wf)

                self.assertEqual(run.status, "failed")
                self.assertIn("cannot access", run.step_runs[0].error.lower())

    def test_http_node_rejects_embedded_credentials(self) -> None:
        wf = self._create_workflow(
            {
                "nodes": [
                    make_node(
                        "h1",
                        "http",
                        "Request",
                        config={"url": "https://user:password@example.com"},
                    )
                ],
                "edges": [],
            }
        )

        run = execute_workflow(self.db, wf)

        self.assertEqual(run.status, "failed")
        self.assertIn("credentials", run.step_runs[0].error.lower())

    def test_http_node_does_not_follow_redirects(self) -> None:
        def redirect_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                302,
                headers={"Location": "http://127.0.0.1"},
            )

        wf = self._create_workflow(
            {
                "nodes": [
                    make_node(
                        "h1",
                        "http",
                        "Request",
                        config={"url": "https://api.example.com/redirect"},
                    )
                ],
                "edges": [],
            }
        )

        deps = ExecutionDependencies(
            http_client_factory=lambda timeout: httpx.Client(
                transport=httpx.MockTransport(redirect_handler),
                timeout=timeout,
            )
        )

        run = execute_workflow(self.db, wf, deps=deps)

        self.assertEqual(run.status, "completed")
        self.assertEqual(run.step_runs[0].output_data["status_code"], 302)

    def test_dns_validation_rejects_private_ip(self) -> None:
        import socket
        from unittest.mock import patch

        fake_result = [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                ("192.168.1.10", 443),
            )
        ]

        with patch(
            "app.services.executor.socket.getaddrinfo",
            return_value=fake_result,
        ):
            from app.services.executor import _validate_dns_resolution

            with self.assertRaises(StepConfigurationError):
                _validate_dns_resolution("internal.example.com", 443)

    def test_dns_validation_accepts_public_ip(self) -> None:
        import socket
        from unittest.mock import patch

        fake_result = [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                ("93.184.216.34", 443),
            )
        ]

        with patch(
            "app.services.executor.socket.getaddrinfo",
            return_value=fake_result,
        ):
            from app.services.executor import _validate_dns_resolution

            _validate_dns_resolution("example.com", 443)

    def test_ai_node_failure_persists_error(self) -> None:
        def broken_ai(model: str, prompt: str) -> str:
            raise RuntimeError("Upstream AI outage")

        wf = self._create_workflow(
            {
                "nodes": [
                    make_node("a1", "ai", "Analyze", config={"prompt": "Hello"}),
                    make_node("d1", "delay", "After", config={"seconds": 1}),
                ],
                "edges": [make_edge("a1", "d1")],
            }
        )

        run = execute_workflow(
            self.db,
            wf,
            deps=ExecutionDependencies(ai_generate_fn=broken_ai),
        )
        self.assertEqual(run.status, "failed")
        self.assertIsNotNone(run.finished_at)
        steps = {s.node_id: s for s in run.step_runs}
        self.assertEqual(steps["a1"].status, "failed")
        self.assertEqual(steps["d1"].status, "skipped")

    def test_condition_true_and_false_branches_skip_inactive(self) -> None:
        wf = self._create_workflow(
            {
                "nodes": [
                    make_node("t1", "trigger", "Start"),
                    make_node(
                        "c1",
                        "condition",
                        "Is High Value",
                        config={"left": "trigger.amount", "operator": "gt", "right": 100},
                    ),
                    make_node("yes", "delay", "True Branch", config={"seconds": 0}),
                    make_node("no", "delay", "False Branch", config={"seconds": 0}),
                ],
                "edges": [
                    make_edge("t1", "c1"),
                    make_edge("c1", "yes", source_handle="true"),
                    make_edge("c1", "no", source_handle="false"),
                ],
            }
        )
        deps = ExecutionDependencies(sleep_fn=lambda _: None)

        run_true = execute_workflow(self.db, wf, input_data={"amount": 250}, deps=deps)
        self.assertEqual(run_true.status, "completed")
        steps_true = {s.node_id: s for s in run_true.step_runs}
        self.assertEqual(steps_true["c1"].output_data["branch"], "true")
        self.assertEqual(steps_true["yes"].status, "completed")
        self.assertEqual(steps_true["no"].status, "skipped")

        run_false = execute_workflow(self.db, wf, input_data={"amount": 25}, deps=deps)
        self.assertEqual(run_false.status, "completed")
        steps_false = {s.node_id: s for s in run_false.step_runs}
        self.assertEqual(steps_false["c1"].output_data["branch"], "false")
        self.assertEqual(steps_false["yes"].status, "skipped")
        self.assertEqual(steps_false["no"].status, "completed")

    def test_condition_operators(self) -> None:
        cases = [
            ({"left": "trigger.tag", "operator": "contains", "right": "vip"}, {"tag": "gold-vip"}, True),
            ({"left": "trigger.status", "operator": "eq", "right": "ok"}, {"status": "ok"}, True),
            ({"left": "trigger.status", "operator": "neq", "right": "ok"}, {"status": "err"}, True),
            ({"left": "trigger.count", "operator": "lte", "right": 5}, {"count": 5}, True),
            ({"left": "trigger.flag", "operator": "truthy"}, {"flag": True}, True),
            ({"left": "trigger.missing", "operator": "falsy"}, {}, True),
        ]
        for idx, (cfg, payload, expected) in enumerate(cases):
            with self.subTest(case=idx):
                wf = self._create_workflow(
                    {
                        "nodes": [make_node("c1", "condition", "Check", config=cfg)],
                        "edges": [],
                    }
                )
                run = execute_workflow(self.db, wf, input_data=payload)
                self.assertEqual(run.status, "completed")
                self.assertEqual(run.step_runs[0].output_data["result"], expected)

    def test_multiple_incoming_edges_and_join_behavior(self) -> None:
        # Parallel branches feeding a join node (default join_mode="all" executes)
        wf_parallel = self._create_workflow(
            {
                "nodes": [
                    make_node("t1", "trigger", "Start"),
                    make_node("b1", "delay", "Branch 1", config={"seconds": 0}),
                    make_node("b2", "delay", "Branch 2", config={"seconds": 0}),
                    make_node("join", "ai", "Join", config={"prompt": "Merge"}),
                ],
                "edges": [
                    make_edge("t1", "b1"),
                    make_edge("t1", "b2"),
                    make_edge("b1", "join"),
                    make_edge("b2", "join"),
                ],
            }
        )
        deps = ExecutionDependencies(
            sleep_fn=lambda _: None,
            ai_generate_fn=lambda m, p: "merged",
        )
        run_parallel = execute_workflow(self.db, wf_parallel, deps=deps)
        self.assertEqual(run_parallel.status, "completed")
        steps_parallel = {s.node_id: s for s in run_parallel.step_runs}
        self.assertEqual(steps_parallel["join"].status, "completed")
        self.assertEqual(
            set(steps_parallel["join"].input_data["upstream"].keys()),
            {"b1", "b2"},
        )

        # Diamond after condition: default join_mode="all" skips join when one branch is skipped
        wf_diamond_strict = self._create_workflow(
            {
                "nodes": [
                    make_node("c1", "condition", "Cond", config={"left": "trigger.ok", "operator": "truthy"}),
                    make_node("t_branch", "delay", "T", config={"seconds": 0}),
                    make_node("f_branch", "delay", "F", config={"seconds": 0}),
                    make_node("join", "delay", "Join", config={"seconds": 0}),
                ],
                "edges": [
                    make_edge("c1", "t_branch", source_handle="true"),
                    make_edge("c1", "f_branch", source_handle="false"),
                    make_edge("t_branch", "join"),
                    make_edge("f_branch", "join"),
                ],
            }
        )
        run_strict = execute_workflow(self.db, wf_diamond_strict, input_data={"ok": True}, deps=deps)
        steps_strict = {s.node_id: s for s in run_strict.step_runs}
        self.assertEqual(steps_strict["join"].status, "skipped")

        # Diamond with join_mode="any" runs with the active branch
        wf_diamond_any = self._create_workflow(
            {
                "nodes": [
                    make_node("c1", "condition", "Cond", config={"left": "trigger.ok", "operator": "truthy"}),
                    make_node("t_branch", "delay", "T", config={"seconds": 0}),
                    make_node("f_branch", "delay", "F", config={"seconds": 0}),
                    make_node("join", "delay", "Join", config={"seconds": 0, "join_mode": "any"}),
                ],
                "edges": [
                    make_edge("c1", "t_branch", source_handle="true"),
                    make_edge("c1", "f_branch", source_handle="false"),
                    make_edge("t_branch", "join"),
                    make_edge("f_branch", "join"),
                ],
            }
        )
        run_any = execute_workflow(self.db, wf_diamond_any, input_data={"ok": True}, deps=deps)
        steps_any = {s.node_id: s for s in run_any.step_runs}
        self.assertEqual(steps_any["join"].status, "completed")
        self.assertEqual(list(steps_any["join"].input_data["upstream"].keys()), ["t_branch"])

    def test_invalid_node_config_fails_without_retry(self) -> None:
        wf = self._create_workflow(
            {
                "nodes": [
                    make_node("d1", "delay", "Too Long", config={"seconds": 999}),
                ],
                "edges": [],
            }
        )
        run = execute_workflow(self.db, wf)
        self.assertEqual(run.status, "failed")
        self.assertIsNotNone(run.finished_at)
        self.assertEqual(run.step_runs[0].status, "failed")
        self.assertEqual(run.step_runs[0].attempt, 1)
        self.assertIn("30.0", run.step_runs[0].error)

    def test_bounded_retry_succeeds_after_transient_5xx(self) -> None:
        attempts = {"count": 0}

        def flaky_handler(request: httpx.Request) -> httpx.Response:
            attempts["count"] += 1
            if attempts["count"] < 3:
                return httpx.Response(503, json={"error": "busy"})
            return httpx.Response(200, json={"ok": True})

        wf = self._create_workflow(
            {
                "nodes": [
                    make_node(
                        "h1",
                        "http",
                        "Flaky API",
                        config={
                            "url": "https://api.example.com/flaky",
                            "max_retries": 2,
                        },
                    )
                ],
                "edges": [],
            }
        )
        deps = ExecutionDependencies(
            http_client_factory=lambda timeout: httpx.Client(
                transport=httpx.MockTransport(flaky_handler),
                timeout=timeout,
            ),
            sleep_fn=lambda _: None,
        )

        run = execute_workflow(self.db, wf, deps=deps)
        self.assertEqual(run.status, "completed")
        self.assertEqual(attempts["count"], 3)
        self.assertEqual(run.step_runs[0].attempt, 3)
        self.assertEqual(run.step_runs[0].output_data["status_code"], 200)


if __name__ == "__main__":
    unittest.main()
