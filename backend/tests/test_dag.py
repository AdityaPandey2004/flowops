import unittest

from app.services.dag import (
    WorkflowValidationError,
    validate_and_sort_workflow,
)


def make_node(
    node_id: str,
    kind: str = "http",
    label: str = "Node",
    config: dict | None = None,
) -> dict:
    data: dict = {"label": label, "kind": kind}
    if config is not None:
        data["config"] = config
    return {
        "id": node_id,
        "type": "workflow",
        "position": {"x": 100, "y": 200},
        "data": data,
    }


def make_edge(
    source: str,
    target: str,
    source_handle: str | None = None,
    target_handle: str | None = None,
    edge_id: str | None = None,
) -> dict:
    return {
        "id": edge_id or f"e-{source}-{target}",
        "source": source,
        "target": target,
        "sourceHandle": source_handle,
        "targetHandle": target_handle,
        "type": "default",
    }


class TestWorkflowDagValidation(unittest.TestCase):
    def test_linear_workflow(self) -> None:
        definition = {
            "nodes": [
                make_node("n1", "trigger", "Webhook Trigger"),
                make_node("n2", "http", "HTTP Request"),
                make_node("n3", "ai", "AI Analysis"),
                make_node("n4", "delay", "Delay"),
            ],
            "edges": [
                make_edge("n1", "n2"),
                make_edge("n2", "n3"),
                make_edge("n3", "n4"),
            ],
        }

        graph = validate_and_sort_workflow(definition)

        self.assertEqual(graph.execution_order, ("n1", "n2", "n3", "n4"))
        self.assertEqual(
            [node.kind for node in graph.ordered_nodes],
            ["trigger", "http", "ai", "delay"],
        )
        self.assertEqual(len(graph.outgoing["n1"]), 1)
        self.assertEqual(graph.outgoing["n1"][0].target, "n2")
        self.assertEqual(len(graph.incoming["n4"]), 1)
        self.assertEqual(graph.incoming["n4"][0].source, "n3")

    def test_multiple_independent_nodes_deterministic_order(self) -> None:
        definition = {
            "nodes": [
                make_node("z-first", "trigger", "First in array"),
                make_node("a-second", "http", "Second in array"),
                make_node("m-third", "ai", "Third in array"),
            ],
            "edges": [],
        }

        graph = validate_and_sort_workflow(definition)

        # Preserves original input order rather than arbitrary/alphabetical tie-breaking
        self.assertEqual(
            graph.execution_order,
            ("z-first", "a-second", "m-third"),
        )

    def test_branching_condition_workflow_preserves_handles(self) -> None:
        definition = {
            "nodes": [
                make_node("1", "trigger", "Webhook"),
                make_node("2", "condition", "Check Status"),
                make_node("3", "http", "On True"),
                make_node("4", "delay", "On False"),
            ],
            "edges": [
                make_edge("1", "2"),
                make_edge("2", "3", source_handle="true", edge_id="e-2:true-3"),
                make_edge("2", "4", source_handle="false", edge_id="e-2:false-4"),
            ],
        }

        graph = validate_and_sort_workflow(definition)

        self.assertEqual(graph.execution_order[0:2], ("1", "2"))
        self.assertEqual(set(graph.execution_order[2:]), {"3", "4"})
        self.assertEqual(graph.execution_order, ("1", "2", "3", "4"))

        true_edges = graph.outgoing_by_handle["2"]["true"]
        false_edges = graph.outgoing_by_handle["2"]["false"]
        self.assertEqual(len(true_edges), 1)
        self.assertEqual(true_edges[0].target, "3")
        self.assertEqual(true_edges[0].source_handle, "true")
        self.assertEqual(len(false_edges), 1)
        self.assertEqual(false_edges[0].target, "4")
        self.assertEqual(false_edges[0].source_handle, "false")

    def test_optional_config_fields(self) -> None:
        definition = {
            "nodes": [
                make_node("1", "trigger", "No config"),
                make_node(
                    "2",
                    "http",
                    "With config",
                    config={"method": "GET", "url": "https://example.com"},
                ),
            ],
            "edges": [make_edge("1", "2")],
        }

        graph = validate_and_sort_workflow(definition)

        self.assertIsNone(graph.nodes_by_id["1"].config)
        self.assertEqual(
            graph.nodes_by_id["2"].config,
            {"method": "GET", "url": "https://example.com"},
        )
        self.assertEqual(graph.nodes_by_id["1"].raw["type"], "workflow")

    def test_invalid_node_kind_rejected(self) -> None:
        definition = {
            "nodes": [make_node("1", "unknown_kind", "Bad Node")],
            "edges": [],
        }

        with self.assertRaises(WorkflowValidationError) as ctx:
            validate_and_sort_workflow(definition)

        self.assertEqual(ctx.exception.code, "invalid_node_kind")
        self.assertIn("unknown_kind", ctx.exception.message)

    def test_duplicate_node_ids_rejected(self) -> None:
        definition = {
            "nodes": [
                make_node("dup", "trigger", "One"),
                make_node("dup", "http", "Two"),
            ],
            "edges": [],
        }

        with self.assertRaises(WorkflowValidationError) as ctx:
            validate_and_sort_workflow(definition)

        self.assertEqual(ctx.exception.code, "duplicate_node_id")
        self.assertEqual(ctx.exception.details["node_id"], "dup")

    def test_missing_source_node_rejected(self) -> None:
        definition = {
            "nodes": [make_node("2", "http", "Target")],
            "edges": [make_edge("missing", "2")],
        }

        with self.assertRaises(WorkflowValidationError) as ctx:
            validate_and_sort_workflow(definition)

        self.assertEqual(ctx.exception.code, "missing_node")
        self.assertEqual(ctx.exception.details["role"], "source")

    def test_missing_target_node_rejected(self) -> None:
        definition = {
            "nodes": [make_node("1", "trigger", "Source")],
            "edges": [make_edge("1", "missing")],
        }

        with self.assertRaises(WorkflowValidationError) as ctx:
            validate_and_sort_workflow(definition)

        self.assertEqual(ctx.exception.code, "missing_node")
        self.assertEqual(ctx.exception.details["role"], "target")

    def test_self_loop_rejected(self) -> None:
        definition = {
            "nodes": [make_node("1", "http", "Self")],
            "edges": [make_edge("1", "1")],
        }

        with self.assertRaises(WorkflowValidationError) as ctx:
            validate_and_sort_workflow(definition)

        self.assertEqual(ctx.exception.code, "self_loop")

    def test_duplicate_edges_rejected(self) -> None:
        definition = {
            "nodes": [
                make_node("1", "trigger", "Start"),
                make_node("2", "http", "Next"),
            ],
            "edges": [
                make_edge("1", "2", edge_id="e1"),
                make_edge("1", "2", edge_id="e2"),
            ],
        }

        with self.assertRaises(WorkflowValidationError) as ctx:
            validate_and_sort_workflow(definition)

        self.assertEqual(ctx.exception.code, "duplicate_edge")

    def test_cycle_rejected(self) -> None:
        definition = {
            "nodes": [
                make_node("1", "trigger", "A"),
                make_node("2", "http", "B"),
                make_node("3", "ai", "C"),
            ],
            "edges": [
                make_edge("1", "2"),
                make_edge("2", "3"),
                make_edge("3", "1"),
            ],
        }

        with self.assertRaises(WorkflowValidationError) as ctx:
            validate_and_sort_workflow(definition)

        self.assertEqual(ctx.exception.code, "cycle_detected")
        self.assertEqual(set(ctx.exception.details["nodes"]), {"1", "2", "3"})

    def test_disconnected_cycle_rejected(self) -> None:
        definition = {
            "nodes": [
                make_node("start", "trigger", "Start"),
                make_node("end", "http", "End"),
                make_node("c1", "ai", "Cycle 1"),
                make_node("c2", "delay", "Cycle 2"),
            ],
            "edges": [
                make_edge("start", "end"),
                make_edge("c1", "c2"),
                make_edge("c2", "c1"),
            ],
        }

        with self.assertRaises(WorkflowValidationError) as ctx:
            validate_and_sort_workflow(definition)

        self.assertEqual(ctx.exception.code, "cycle_detected")
        self.assertEqual(set(ctx.exception.details["nodes"]), {"c1", "c2"})

    def test_empty_workflow_rejected(self) -> None:
        with self.assertRaises(WorkflowValidationError) as ctx:
            validate_and_sort_workflow({"nodes": [], "edges": []})

        self.assertEqual(ctx.exception.code, "empty_workflow")

    def test_malformed_definitions_rejected(self) -> None:
        malformed_cases = [
            None,
            [],
            "not a dict",
            {},
            {"nodes": "not a list", "edges": []},
            {"nodes": [make_node("1")], "edges": "not a list"},
            {"nodes": ["not a dict"], "edges": []},
            {"nodes": [{"id": "", "data": {"kind": "http"}}], "edges": []},
            {"nodes": [{"id": "1", "data": "not a dict"}], "edges": []},
            {
                "nodes": [
                    {
                        "id": "1",
                        "data": {"kind": "http", "config": "not a dict"},
                    }
                ],
                "edges": [],
            },
            {"nodes": [make_node("1")], "edges": ["not a dict"]},
            {"nodes": [make_node("1")], "edges": [{"source": "", "target": "1"}]},
        ]

        for bad_definition in malformed_cases:
            with self.subTest(definition=bad_definition):
                with self.assertRaises(WorkflowValidationError):
                    validate_and_sort_workflow(bad_definition)

    def test_node_id_with_whitespace_rejected(self) -> None:
        for bad_id in (" 1", "1 ", " 1 "):
            with self.subTest(node_id=bad_id):
                definition = {
                    "nodes": [make_node(bad_id, "trigger", "Bad ID")],
                    "edges": [],
                }
                with self.assertRaises(WorkflowValidationError) as ctx:
                    validate_and_sort_workflow(definition)
                self.assertEqual(ctx.exception.code, "invalid_node_id")

    def test_duplicate_edge_ids_rejected(self) -> None:
        definition = {
            "nodes": [
                make_node("1", "trigger", "Start"),
                make_node("2", "http", "A"),
                make_node("3", "delay", "B"),
            ],
            "edges": [
                make_edge("1", "2", edge_id="same-id"),
                make_edge("1", "3", edge_id="same-id"),
            ],
        }
        with self.assertRaises(WorkflowValidationError) as ctx:
            validate_and_sort_workflow(definition)
        self.assertEqual(ctx.exception.code, "duplicate_edge_id")
        self.assertEqual(ctx.exception.details["edge_id"], "same-id")

    def test_generated_edge_ids_cannot_collide_with_explicit_ids(self) -> None:
        nodes = [
            make_node("a", "trigger"),
            make_node("b", "delay"),
            make_node("c", "trigger"),
            make_node("d", "delay"),
        ]
        implicit_first = make_edge("a", "b")
        implicit_first.pop("id")
        implicit_last = make_edge("c", "d")
        implicit_last.pop("id")

        edge_sets = (
            [implicit_first, make_edge("c", "d", edge_id="e-a-b-0")],
            [make_edge("a", "b", edge_id="e-c-d-1"), implicit_last],
        )
        for edges in edge_sets:
            with self.subTest(edges=edges):
                with self.assertRaises(WorkflowValidationError) as ctx:
                    validate_and_sort_workflow({"nodes": nodes, "edges": edges})
                self.assertEqual(ctx.exception.code, "duplicate_edge_id")

    def test_condition_node_invalid_source_handle_rejected(self) -> None:
        for bad_handle in (None, "maybe", "TRUE", ""):
            with self.subTest(source_handle=bad_handle):
                definition = {
                    "nodes": [
                        make_node("1", "condition", "Check"),
                        make_node("2", "http", "Next"),
                    ],
                    "edges": [make_edge("1", "2", source_handle=bad_handle)],
                }
                with self.assertRaises(WorkflowValidationError) as ctx:
                    validate_and_sort_workflow(definition)
                self.assertEqual(ctx.exception.code, "invalid_condition_handle")


    def test_rejects_too_many_nodes(self) -> None:
        definition = {
            "nodes": [
                make_node(f"n{i}", "http")
                for i in range(101)
            ],
            "edges": [],
        }

        with self.assertRaises(WorkflowValidationError) as ctx:
            validate_and_sort_workflow(definition)

        self.assertEqual(ctx.exception.code, "too_many_nodes")
        self.assertEqual(ctx.exception.details["maximum"], 100)

    def test_rejects_too_many_edges(self) -> None:
        nodes = [
            make_node(f"n{i}", "http")
            for i in range(100)
        ]

        edges = [
            make_edge(
                f"n{i}",
                f"n{i + 1}",
                edge_id=f"e{i}",
            )
            for i in range(99)
        ]

        edges.extend(
            make_edge("n0", "n99", edge_id=f"extra{i}")
            for i in range(102)
        )

        definition = {
            "nodes": nodes,
            "edges": edges,
        }

        with self.assertRaises(WorkflowValidationError) as ctx:
            validate_and_sort_workflow(definition)

        self.assertEqual(ctx.exception.code, "too_many_edges")
        self.assertEqual(ctx.exception.details["maximum"], 200)

    def test_rejects_node_id_longer_than_database_column(self) -> None:
        definition = {
            "nodes": [
                make_node("n" * 101, "trigger"),
            ],
            "edges": [],
        }

        with self.assertRaises(WorkflowValidationError) as ctx:
            validate_and_sort_workflow(definition)

        self.assertEqual(ctx.exception.code, "node_id_too_long")
        self.assertEqual(ctx.exception.details["maximum"], 100)


if __name__ == "__main__":
    unittest.main()
