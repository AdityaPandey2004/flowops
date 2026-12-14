from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Any
MAX_WORKFLOW_NODES = 100
MAX_WORKFLOW_EDGES = 200
MAX_NODE_ID_LENGTH = 100
VALID_NODE_KINDS: frozenset[str] = frozenset(
    {"trigger", "http", "ai", "condition", "delay"}
)
VALID_CONDITION_HANDLES: frozenset[str] = frozenset({"true", "false"})


class WorkflowValidationError(ValueError):
    """Structured validation error raised for invalid workflow definitions."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "validation_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}


@dataclass(frozen=True, slots=True)
class ParsedNode:
    """Validated workflow node preserving its original React Flow payload."""

    id: str
    kind: str
    label: str
    config: dict[str, Any] | None
    raw: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ParsedEdge:
    """Validated directed edge between two workflow nodes."""

    id: str
    source: str
    target: str
    source_handle: str | None
    target_handle: str | None
    raw: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ValidatedWorkflowGraph:
    """Validated DAG with deterministic topological order and adjacency maps."""

    execution_order: tuple[str, ...]
    ordered_nodes: tuple[ParsedNode, ...]
    nodes_by_id: dict[str, ParsedNode]
    edges: tuple[ParsedEdge, ...]
    incoming: dict[str, list[ParsedEdge]] = field(default_factory=dict)
    outgoing: dict[str, list[ParsedEdge]] = field(default_factory=dict)
    outgoing_by_handle: dict[str, dict[str | None, list[ParsedEdge]]] = field(
        default_factory=dict
    )



def _validate_nodes(
    raw_nodes: list[Any],
) -> tuple[dict[str, ParsedNode], dict[str, int]]:
    """Validate raw node dictionaries and preserve original input order."""
    if not raw_nodes:
        raise WorkflowValidationError(
            "Workflow must contain at least one node.",
            code="empty_workflow",
        )

    if len(raw_nodes) > MAX_WORKFLOW_NODES:
        raise WorkflowValidationError(
            f"Workflow cannot contain more than {MAX_WORKFLOW_NODES} nodes.",
            code="too_many_nodes",
            details={"maximum": MAX_WORKFLOW_NODES},
        )

    nodes_by_id: dict[str, ParsedNode] = {}
    node_order_index: dict[str, int] = {}

    for index, raw_node in enumerate(raw_nodes):
        if not isinstance(raw_node, dict):
            raise WorkflowValidationError(
                f"Node at index {index} must be an object.",
                code="invalid_node",
                details={"index": index},
            )

        node_id = raw_node.get("id")
        if (
            not isinstance(node_id, str)
            or not node_id
            or node_id != node_id.strip()
        ):
            raise WorkflowValidationError(
                f"Node at index {index} must have a non-empty string id without leading or trailing whitespace.",
                code="invalid_node_id",
                details={"index": index},
            )

        if len(node_id) > MAX_NODE_ID_LENGTH:
            raise WorkflowValidationError(
                f"Node id cannot exceed {MAX_NODE_ID_LENGTH} characters.",
                code="node_id_too_long",
                details={
                    "index": index,
                    "maximum": MAX_NODE_ID_LENGTH,
                },
            )

        if node_id in nodes_by_id:
            raise WorkflowValidationError(
                f"Duplicate node id '{node_id}'.",
                code="duplicate_node_id",
                details={"node_id": node_id},
            )

        data = raw_node.get("data")
        if not isinstance(data, dict):
            raise WorkflowValidationError(
                f"Node '{node_id}' must contain a 'data' object.",
                code="invalid_node_data",
                details={"node_id": node_id},
            )

        kind = data.get("kind")
        if not isinstance(kind, str) or kind not in VALID_NODE_KINDS:
            allowed = ", ".join(sorted(VALID_NODE_KINDS))
            raise WorkflowValidationError(
                f"Node '{node_id}' has invalid kind '{kind}'. Allowed kinds: {allowed}.",
                code="invalid_node_kind",
                details={"node_id": node_id, "kind": kind},
            )

        raw_label = data.get("label")
        if raw_label is None:
            label = ""
        elif isinstance(raw_label, str):
            label = raw_label
        else:
            raise WorkflowValidationError(
                f"Node '{node_id}' label must be a string if provided.",
                code="invalid_node_label",
                details={"node_id": node_id},
            )

        config = data.get("config")
        if config is not None and not isinstance(config, dict):
            raise WorkflowValidationError(
                f"Node '{node_id}' config must be an object if provided.",
                code="invalid_node_config",
                details={"node_id": node_id},
            )

        nodes_by_id[node_id] = ParsedNode(
            id=node_id,
            kind=kind,
            label=label,
            config=config,
            raw=dict(raw_node),
        )
        node_order_index[node_id] = index

    return nodes_by_id, node_order_index


def _validate_edges(
    raw_edges: list[Any],
    nodes_by_id: dict[str, ParsedNode],
) -> tuple[ParsedEdge, ...]:
    """Validate raw edge dictionaries against the parsed node set."""
    parsed_edges: list[ParsedEdge] = []
    seen_connections: set[tuple[str, str, str | None, str | None]] = set()
    seen_edge_ids: set[str] = set()

    for index, raw_edge in enumerate(raw_edges):
        if not isinstance(raw_edge, dict):
            raise WorkflowValidationError(
                f"Edge at index {index} must be an object.",
                code="invalid_edge",
                details={"index": index},
            )

        source = raw_edge.get("source")
        target = raw_edge.get("target")
        if (
            not isinstance(source, str)
            or not source
            or source != source.strip()
        ):
            raise WorkflowValidationError(
                f"Edge at index {index} must have a non-empty string 'source'.",
                code="invalid_edge",
                details={"index": index},
            )
        if (
            not isinstance(target, str)
            or not target
            or target != target.strip()
        ):
            raise WorkflowValidationError(
                f"Edge at index {index} must have a non-empty string 'target'.",
                code="invalid_edge",
                details={"index": index},
            )

        if source not in nodes_by_id:
            raise WorkflowValidationError(
                f"Edge at index {index} references missing source node '{source}'.",
                code="missing_node",
                details={"index": index, "node_id": source, "role": "source"},
            )
        if target not in nodes_by_id:
            raise WorkflowValidationError(
                f"Edge at index {index} references missing target node '{target}'.",
                code="missing_node",
                details={"index": index, "node_id": target, "role": "target"},
            )

        if source == target:
            raise WorkflowValidationError(
                f"Self-loop detected on node '{source}'.",
                code="self_loop",
                details={"index": index, "node_id": source},
            )

        source_handle = raw_edge.get("sourceHandle")
        if source_handle is not None and not isinstance(source_handle, str):
            raise WorkflowValidationError(
                f"Edge at index {index} 'sourceHandle' must be a string or null.",
                code="invalid_edge_handle",
                details={"index": index, "handle": "sourceHandle"},
            )

        target_handle = raw_edge.get("targetHandle")
        if target_handle is not None and not isinstance(target_handle, str):
            raise WorkflowValidationError(
                f"Edge at index {index} 'targetHandle' must be a string or null.",
                code="invalid_edge_handle",
                details={"index": index, "handle": "targetHandle"},
            )

        if (
            nodes_by_id[source].kind == "condition"
            and source_handle not in VALID_CONDITION_HANDLES
        ):
            raise WorkflowValidationError(
                f"Condition node '{source}' outgoing edge at index {index} must use 'true' or 'false' sourceHandle.",
                code="invalid_condition_handle",
                details={
                    "index": index,
                    "node_id": source,
                    "source_handle": source_handle,
                },
            )

        connection_key = (source, target, source_handle, target_handle)
        if connection_key in seen_connections:
            raise WorkflowValidationError(
                f"Duplicate edge from '{source}' to '{target}'.",
                code="duplicate_edge",
                details={
                    "index": index,
                    "source": source,
                    "target": target,
                    "source_handle": source_handle,
                    "target_handle": target_handle,
                },
            )
        seen_connections.add(connection_key)

        raw_id = raw_edge.get("id")
        if raw_id is None:
            edge_id = f"e-{source}-{target}-{index}"
            if edge_id in seen_edge_ids:
                raise WorkflowValidationError(
                    f"Duplicate edge id '{edge_id}'.",
                    code="duplicate_edge_id",
                    details={"index": index, "edge_id": edge_id},
                )
            seen_edge_ids.add(edge_id)
        elif isinstance(raw_id, str) and raw_id and raw_id == raw_id.strip():
            if raw_id in seen_edge_ids:
                raise WorkflowValidationError(
                    f"Duplicate edge id '{raw_id}'.",
                    code="duplicate_edge_id",
                    details={"index": index, "edge_id": raw_id},
                )
            seen_edge_ids.add(raw_id)
            edge_id = raw_id
        else:
            raise WorkflowValidationError(
                f"Edge at index {index} 'id' must be a non-empty string if provided.",
                code="invalid_edge_id",
                details={"index": index},
            )

        parsed_edges.append(
            ParsedEdge(
                id=edge_id,
                source=source,
                target=target,
                source_handle=source_handle,
                target_handle=target_handle,
                raw=dict(raw_edge),
            )
        )

    return tuple(parsed_edges)


def validate_and_sort_workflow(
    definition: Any,
) -> ValidatedWorkflowGraph:
    """Validate a workflow definition and return a deterministic DAG topological sort.

    Uses Kahn's algorithm with a min-heap ordered by each node's original index in
    ``definition["nodes"]`` so independent ready nodes always resolve deterministically.
    """
    if not isinstance(definition, dict):
        raise WorkflowValidationError(
            "Workflow definition must be an object.",
            code="invalid_definition",
        )

    if "nodes" not in definition or not isinstance(definition["nodes"], list):
        raise WorkflowValidationError(
            "Workflow definition must contain a 'nodes' list.",
            code="invalid_definition",
        )

    if "edges" not in definition or not isinstance(definition["edges"], list):
        raise WorkflowValidationError(
            "Workflow definition must contain an 'edges' list.",
            code="invalid_definition",
        )
    if len(definition["edges"]) > MAX_WORKFLOW_EDGES:
        raise WorkflowValidationError(
            f"Workflow cannot contain more than {MAX_WORKFLOW_EDGES} edges.",
            code="too_many_edges",
            details={"maximum": MAX_WORKFLOW_EDGES},
        )

    nodes_by_id, node_order_index = _validate_nodes(definition["nodes"])
    edges = _validate_edges(definition["edges"], nodes_by_id)

    incoming: dict[str, list[ParsedEdge]] = {nid: [] for nid in nodes_by_id}
    outgoing: dict[str, list[ParsedEdge]] = {nid: [] for nid in nodes_by_id}
    outgoing_by_handle: dict[str, dict[str | None, list[ParsedEdge]]] = {
        nid: {} for nid in nodes_by_id
    }
    in_degree: dict[str, int] = {nid: 0 for nid in nodes_by_id}

    for edge in edges:
        outgoing[edge.source].append(edge)
        incoming[edge.target].append(edge)
        outgoing_by_handle[edge.source].setdefault(
            edge.source_handle, []
        ).append(edge)
        in_degree[edge.target] += 1

    # Kahn's algorithm with a min-heap keyed by original node index for stability
    ready_heap: list[tuple[int, str]] = [
        (node_order_index[nid], nid)
        for nid, degree in in_degree.items()
        if degree == 0
    ]
    heapq.heapify(ready_heap)

    execution_order: list[str] = []
    while ready_heap:
        _, current_id = heapq.heappop(ready_heap)
        execution_order.append(current_id)

        for edge in outgoing[current_id]:
            target_id = edge.target
            in_degree[target_id] -= 1
            if in_degree[target_id] == 0:
                heapq.heappush(ready_heap, (node_order_index[target_id], target_id))

    if len(execution_order) != len(nodes_by_id):
        visited = set(execution_order)
        cycle_nodes = [nid for nid in nodes_by_id if nid not in visited]
        raise WorkflowValidationError(
            f"Workflow contains a cycle involving nodes: {', '.join(cycle_nodes)}.",
            code="cycle_detected",
            details={"nodes": cycle_nodes},
        )

    ordered_nodes = tuple(nodes_by_id[nid] for nid in execution_order)

    return ValidatedWorkflowGraph(
        execution_order=tuple(execution_order),
        ordered_nodes=ordered_nodes,
        nodes_by_id=nodes_by_id,
        edges=edges,
        incoming=incoming,
        outgoing=outgoing,
        outgoing_by_handle=outgoing_by_handle,
    )
