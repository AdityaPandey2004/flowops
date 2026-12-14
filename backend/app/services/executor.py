from __future__ import annotations
from unittest.mock import patch
import ipaddress
import json
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlsplit
import socket
import httpx
import httpcore
from google import genai
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.step_run import StepRun
from app.models.workflow import Workflow
from app.models.workflow_run import WorkflowRun
from app.services.dag import (
    ParsedNode,
    ValidatedWorkflowGraph,
    validate_and_sort_workflow,
)

MAX_DELAY_SECONDS = 30.0
MAX_HTTP_TIMEOUT_SECONDS = 30.0
MAX_HTTP_RESPONSE_BYTES = 1_000_000
DEFAULT_HTTP_TIMEOUT_SECONDS = 10.0
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
MAX_RETRIES = 3

ALLOWED_HTTP_METHODS: frozenset[str] = frozenset(
    {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"}
)
ALLOWED_CONDITION_OPERATORS: frozenset[str] = frozenset(
    {"eq", "neq", "gt", "lt", "gte", "lte", "contains", "truthy", "falsy"}
)


class StepExecutionError(Exception):
    """Raised when a workflow step fails during execution."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.retryable = retryable


class StepConfigurationError(StepExecutionError):
    """Raised when a node's configuration is invalid (never retried)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=False)


@dataclass
class ExecutionDependencies:
    """Injectable external dependencies for testing without live network/sleeps."""

    http_client_factory: Callable[[float], httpx.Client] | None = None
    dns_resolver: Callable[[str, int], list[Any]] | None = None
    ai_generate_fn: Callable[[str, str], str] | None = None
    sleep_fn: Callable[[float], None] = time.sleep


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _truncate_error(message: str, limit: int = 2000) -> str:
    if len(message) <= limit:
        return message
    return message[: limit - 3] + "..."


def _is_public_unicast_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return whether an address is globally routable unicast without a scope."""
    return (
        address.is_global
        and not address.is_multicast
        and not address.is_reserved
        and getattr(address, "scope_id", None) is None
    )


def _validate_dns_resolution(
    hostname: str,
    port: int,
    resolver: Callable[[str, int], list[Any]] | None = None,
) -> tuple[str, ...]:
    """Reject hostnames that resolve to any non-public IP address."""
    try:
        if resolver is None:
            results = socket.getaddrinfo(
                hostname,
                port,
                type=socket.SOCK_STREAM,
            )
        else:
            results = resolver(hostname, port)
    except socket.gaierror as exc:
        raise StepConfigurationError(
            "HTTP node hostname could not be resolved."
        ) from exc

    if not results:
        raise StepConfigurationError(
            "HTTP node hostname did not resolve to an IP address."
        )

    validated_addresses: list[str] = []
    for result in results:
        try:
            address = result[4][0]
        except (IndexError, TypeError) as exc:
            raise StepConfigurationError(
                "HTTP node hostname resolved to an invalid IP address."
            ) from exc

        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise StepConfigurationError(
                "HTTP node hostname resolved to an invalid IP address."
            ) from exc

        if not _is_public_unicast_address(ip):
            raise StepConfigurationError(
                "HTTP node hostname resolves to a non-public IP address."
            )

        normalized = ip.compressed
        if normalized not in validated_addresses:
            validated_addresses.append(normalized)
    return tuple(validated_addresses)


def _validate_http_url(
    url: str,
    dns_resolver: Callable[[str, int], list[Any]] | None = None,
) -> tuple[str, ...]:
    """Validate URL structure and reject direct access to non-public IPs."""
    if "\\" in url or any(char.isspace() for char in url):
        raise StepConfigurationError("HTTP node 'url' contains invalid characters.")

    try:
        parsed = urlsplit(url)

        if parsed.scheme not in {"http", "https"}:
            raise StepConfigurationError(
                "HTTP node 'url' must use http or https."
            )

        hostname = parsed.hostname

        if not hostname:
            raise StepConfigurationError(
                "HTTP node 'url' must contain a valid hostname."
            )

        if parsed.username is not None or parsed.password is not None:
            raise StepConfigurationError(
                "HTTP node 'url' must not contain embedded credentials."
            )

        # Accessing .port also validates that the port is well-formed.
        parsed.port

    except ValueError as exc:
        raise StepConfigurationError(
            "HTTP node 'url' is malformed."
        ) from exc

    hostname = hostname.rstrip(".").lower()

    if (
        hostname == "localhost"
        or hostname.endswith(".localhost")
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
        or hostname in {
            "metadata",
            "metadata.google.internal",
            "instance-data",
        }
    ):
        raise StepConfigurationError(
            "HTTP node cannot access localhost or internal hostnames."
        )

    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        port = parsed.port if parsed.port is not None else (
            443 if parsed.scheme == "https" else 80
        )
        if port == 0:
            raise StepConfigurationError("HTTP node 'url' port must be between 1 and 65535.")
        import idna

        # Match HTTPX/httpcore's IDNA-normalized origin hostname.
        try:
            normalized_hostname = idna.encode(hostname).decode("ascii").lower()
        except idna.IDNAError as exc:
            raise StepConfigurationError("HTTP node 'url' is malformed.") from exc
        return _validate_dns_resolution(normalized_hostname, port, dns_resolver)

    if not _is_public_unicast_address(address):
        raise StepConfigurationError(
            "HTTP node cannot access private, reserved, or non-public IP addresses."
        )
    return (address.compressed,)


class _PinnedNetworkBackend(httpcore.NetworkBackend):
    """Resolve an HTTP origin only to the IPs validated for this request."""

    def __init__(self, hostname: str, port: int, addresses: tuple[str, ...]) -> None:
        self._hostname = hostname.lower()
        self._port = port
        self._addresses = addresses
        self._backend = httpcore.SyncBackend()

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options=None,
    ):
        if host.lower() != self._hostname or port != self._port:
            raise httpcore.ConnectError("Unvalidated HTTP origin requested.")

        last_error: Exception | None = None
        for address in self._addresses:
            try:
                return self._backend.connect_tcp(
                    address,
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last_error = exc
        if last_error is not None:
            raise last_error
        raise httpcore.ConnectError("No validated HTTP addresses are available.")

    def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise httpcore.ConnectError("Unix sockets are not allowed for HTTP nodes.")

    def sleep(self, seconds: float) -> None:
        self._backend.sleep(seconds)


def _default_http_client_factory(
    timeout: float,
    hostname: str,
    port: int,
    addresses: tuple[str, ...],
) -> httpx.Client:
    """Build a direct client whose only connection destinations are pinned IPs."""
    if httpx.__version__ != "0.29.0" or httpcore.__version__ != "1.0.9":
        raise StepConfigurationError(
            "HTTP DNS pinning is unsupported by the installed HTTP client versions."
        )

    transport = httpx.HTTPTransport(trust_env=False)
    pool = getattr(transport, "_pool", None)
    if pool is None or not hasattr(pool, "_network_backend"):
        transport.close()
        raise StepConfigurationError("HTTP DNS pinning transport is unavailable.")

    try:
        pool._network_backend = _PinnedNetworkBackend(hostname, port, addresses)
    except Exception:
        transport.close()
        raise StepConfigurationError("HTTP DNS pinning transport is unavailable.")

    try:
        return httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )
    except Exception:
        transport.close()
        raise


def _default_ai_generate(model: str, prompt: str) -> str:
    api_key = settings.gemini_api_key.strip()
    if not api_key:
        raise StepConfigurationError(
            "Gemini API key is not configured on the server."
        )

    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=model,
            contents=prompt,
        )
    except StepConfigurationError:
        raise
    except Exception as exc:
        error_message = str(exc).replace(api_key, "[REDACTED]")
        raise StepExecutionError(
            f"AI generation failed: {type(exc).__name__}: "
            f"{_truncate_error(error_message)}",
            retryable=True,
        ) from exc

    text = getattr(response, "text", None)
    if text is None:
        return ""
    return str(text)


def _resolve_path(data: Any, path: str) -> Any:
    """Safely resolve a dotted path (e.g. 'upstream.n1.status_code') without eval."""
    current = data
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def _finite_float(value: Any) -> float | None:
    """Convert a numeric value to float, rejecting non-finite values."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None

    try:
        result = float(value)
    except (OverflowError, TypeError, ValueError):
        return None

    return result if math.isfinite(result) else None


def _to_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None

    if isinstance(value, (int, float)):
        return _finite_float(value)

    if isinstance(value, str):
        try:
            result = float(value.strip())
        except (ValueError, OverflowError):
            return None

        return result if math.isfinite(result) else None

    return None


def _evaluate_comparison(
    operator: str,
    left_value: Any,
    right_value: Any,
) -> bool:
    if operator == "truthy":
        return bool(left_value)
    if operator == "falsy":
        return not bool(left_value)
    if operator == "eq":
        return left_value == right_value
    if operator == "neq":
        return left_value != right_value
    if operator == "contains":
        if isinstance(left_value, str):
            return str(right_value) in left_value if right_value is not None else False
        if isinstance(left_value, (list, tuple, set, dict)):
            try:
                return right_value in left_value
            except TypeError:
                return False
        return False

    left_num = _to_number(left_value)
    right_num = _to_number(right_value)
    if left_num is None or right_num is None:
        return False

    if operator == "gt":
        return left_num > right_num
    if operator == "lt":
        return left_num < right_num
    if operator == "gte":
        return left_num >= right_num
    if operator == "lte":
        return left_num <= right_num

    raise StepConfigurationError(f"Unsupported condition operator '{operator}'.")


def _get_max_retries(config: dict[str, Any]) -> int:
    raw = config.get("max_retries", 0)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise StepConfigurationError(
            "Field 'max_retries' must be a non-negative integer."
        )
    if raw > MAX_RETRIES:
        raise StepConfigurationError(
            f"Field 'max_retries' cannot exceed {MAX_RETRIES}."
        )
    return raw


def _execute_trigger(
    node: ParsedNode,
    step_input: dict[str, Any],
) -> dict[str, Any]:
    _ = node.config or {}
    trigger_payload = step_input.get("trigger", {})
    if isinstance(trigger_payload, dict):
        return dict(trigger_payload)
    return {"value": trigger_payload}



def _execute_http(
    node: ParsedNode,
    deps: ExecutionDependencies,
) -> dict[str, Any]:
    config = node.config
    if not isinstance(config, dict):
        raise StepConfigurationError("HTTP node requires a 'config' object.")

    url = config.get("url")
    if not isinstance(url, str) or not url.strip():
        raise StepConfigurationError("HTTP node requires a non-empty 'url'.")

    url = url.strip()
    pinned_addresses = _validate_http_url(url, deps.dns_resolver)
    parsed_url = urlsplit(url)
    # Keep a trailing dot if the request URL has one; HTTPX will pass that
    # exact origin host to httpcore even though DNS lookup ignores the dot.
    hostname = (parsed_url.hostname or "").lower()
    try:
        transport_hostname = ipaddress.ip_address(hostname).compressed
    except ValueError:
        try:
            import idna

            transport_hostname = idna.encode(hostname).decode("ascii").lower()
        except idna.IDNAError as exc:
            raise StepConfigurationError("HTTP node 'url' is malformed.") from exc
    port = parsed_url.port if parsed_url.port is not None else (
        443 if parsed_url.scheme == "https" else 80
    )

    raw_method = config.get("method", "GET")
    if not isinstance(raw_method, str):
        raise StepConfigurationError("HTTP node 'method' must be a string.")
    method = raw_method.strip().upper()
    if method not in ALLOWED_HTTP_METHODS:
        allowed = ", ".join(sorted(ALLOWED_HTTP_METHODS))
        raise StepConfigurationError(
            f"HTTP node has unsupported method '{method}'. Allowed: {allowed}."
        )

    headers = config.get("headers")
    if headers is not None:
        if not isinstance(headers, dict) or not all(
            isinstance(k, str) and isinstance(v, str)
            for k, v in headers.items()
        ):
            raise StepConfigurationError(
                "HTTP node 'headers' must be an object mapping strings to strings."
            )

    timeout_raw = config.get("timeout_seconds", DEFAULT_HTTP_TIMEOUT_SECONDS)
    timeout_seconds = _finite_float(timeout_raw)

    if (
        timeout_seconds is None
        or timeout_seconds <= 0
        or timeout_seconds > MAX_HTTP_TIMEOUT_SECONDS
    ):
        raise StepConfigurationError(
            f"HTTP node 'timeout_seconds' must be > 0 and <= {MAX_HTTP_TIMEOUT_SECONDS}."
        )

    json_body = config.get("body", config.get("json"))
    factory = deps.http_client_factory

    try:
        if factory is None:
            client_context = _default_http_client_factory(
                timeout_seconds,
                transport_hostname,
                port,
                pinned_addresses,
            )
        else:
            client_context = factory(timeout_seconds)
        with client_context as client:
            with client.stream(
                method=method,
                url=url,
                headers=headers,
                json=json_body,
                follow_redirects=False,
            ) as response:
                if response.status_code >= 500:
                    raise StepExecutionError(
                        f"HTTP server returned status {response.status_code}.",
                        retryable=True,
                    )

                if response.status_code >= 400:
                    raise StepExecutionError(
                        f"HTTP request failed with status {response.status_code}.",
                        retryable=False,
                    )

                response_body = bytearray()

                for chunk in response.iter_bytes():
                    if len(response_body) + len(chunk) > MAX_HTTP_RESPONSE_BYTES:
                        raise StepConfigurationError(
                            "HTTP response exceeds the maximum allowed size of 1 MB."
                        )
                    response_body.extend(chunk)

                body_bytes = bytes(response_body)
                response_headers = dict(response.headers)
                response_encoding = response.encoding or "utf-8"
                status_code = response.status_code

    except httpx.TimeoutException as exc:
        raise StepExecutionError(
            f"HTTP request timed out after {timeout_raw}s.",
            retryable=True,
        ) from exc
    except httpx.RequestError as exc:
        raise StepExecutionError(
            f"HTTP request failed: {type(exc).__name__}",
            retryable=True,
        ) from exc

    parsed_body: Any
    try:
        parsed_body = json.loads(body_bytes)
    except (ValueError, UnicodeDecodeError):
        parsed_body = body_bytes.decode(
            response_encoding,
            errors="replace",
        )

    return {
        "status_code": status_code,
        "headers": response_headers,
        "body": parsed_body,
    }



def _execute_ai(
    node: ParsedNode,
    step_input: dict[str, Any],
    deps: ExecutionDependencies,
) -> dict[str, Any]:
    config = node.config
    if not isinstance(config, dict):
        raise StepConfigurationError("AI node requires a 'config' object.")

    prompt = config.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise StepConfigurationError("AI node requires a non-empty 'prompt'.")

    model = config.get("model", DEFAULT_GEMINI_MODEL)
    if not isinstance(model, str) or not model.strip():
        raise StepConfigurationError("AI node 'model' must be a non-empty string.")

    context_json = json.dumps(step_input, default=str)
    full_prompt = f"{prompt.strip()}\n\nUpstream context:\n{context_json}"

    generate_fn = deps.ai_generate_fn or _default_ai_generate
    try:
        output_text = generate_fn(model.strip(), full_prompt)
    except StepExecutionError:
        raise
    except Exception as exc:
        raise StepExecutionError(
            f"AI node execution failed: {type(exc).__name__}",
            retryable=True,
        ) from exc

    return {
        "model": model.strip(),
        "prompt": prompt.strip(),
        "text": output_text,
    }


def _execute_condition(
    node: ParsedNode,
    step_input: dict[str, Any],
) -> dict[str, Any]:
    config = node.config
    if not isinstance(config, dict):
        raise StepConfigurationError("Condition node requires a 'config' object.")

    operator = config.get("operator")
    if (
        not isinstance(operator, str)
        or operator not in ALLOWED_CONDITION_OPERATORS
    ):
        allowed = ", ".join(sorted(ALLOWED_CONDITION_OPERATORS))
        raise StepConfigurationError(
            f"Condition node has invalid 'operator'. Allowed: {allowed}."
        )

    left_path = config.get("left", config.get("field"))
    if not isinstance(left_path, str) or not left_path.strip():
        raise StepConfigurationError(
            "Condition node requires a non-empty 'left' (or 'field') path."
        )

    has_right = "right" in config or "value" in config
    right_value = config.get("right", config.get("value"))
    if operator not in {"truthy", "falsy"} and not has_right:
        raise StepConfigurationError(
            f"Condition operator '{operator}' requires a 'right' (or 'value') field."
        )

    left_value = _resolve_path(step_input, left_path.strip())
    result = _evaluate_comparison(operator, left_value, right_value)
    branch = "true" if result else "false"

    return {
        "result": result,
        "branch": branch,
        "operator": operator,
        "left_value": left_value,
    }



def _execute_delay(
    node: ParsedNode,
    step_input: dict[str, Any],
    deps: ExecutionDependencies,
) -> dict[str, Any]:
    config = node.config
    if not isinstance(config, dict):
        raise StepConfigurationError("Delay node requires a 'config' object.")

    seconds = config.get("seconds")
    delay_seconds = _finite_float(seconds)

    if (
        delay_seconds is None
        or delay_seconds < 0
        or delay_seconds > MAX_DELAY_SECONDS
    ):
        raise StepConfigurationError(
            f"Delay node 'seconds' must be between 0 and {MAX_DELAY_SECONDS}."
        )

    deps.sleep_fn(delay_seconds)
    return {
        "delayed_seconds": delay_seconds,
        "upstream": step_input.get("upstream", {}),
    }


def _run_node_once(
    node: ParsedNode,
    step_input: dict[str, Any],
    deps: ExecutionDependencies,
) -> dict[str, Any]:
    if node.kind == "trigger":
        return _execute_trigger(node, step_input)
    if node.kind == "http":
        return _execute_http(node, deps)
    if node.kind == "ai":
        return _execute_ai(node, step_input, deps)
    if node.kind == "condition":
        return _execute_condition(node, step_input)
    if node.kind == "delay":
        return _execute_delay(node, step_input, deps)
    raise StepConfigurationError(f"Unsupported node kind '{node.kind}'.")


def _execute_with_retries(
    node: ParsedNode,
    step_input: dict[str, Any],
    deps: ExecutionDependencies,
) -> tuple[dict[str, Any], int]:
    config = node.config if isinstance(node.config, dict) else {}
    max_retries = _get_max_retries(config)

    retry_delay = _finite_float(
        config.get("retry_delay_seconds", 0.0)
    )
    if retry_delay is None or retry_delay < 0:
        raise StepConfigurationError(
            "Field 'retry_delay_seconds' must be a finite, non-negative number."
        )

    total_attempts = 1 + max_retries

    for attempt in range(1, total_attempts + 1):
        try:
            output = _run_node_once(node, step_input, deps)
            return output, attempt
        except StepConfigurationError:
            raise
        except StepExecutionError as exc:
            if not exc.retryable or attempt >= total_attempts:
                exc.args = (exc.message,)
                setattr(exc, "attempt", attempt)
                raise
            if retry_delay > 0:
                deps.sleep_fn(min(retry_delay, 5.0))

    raise StepExecutionError("Step failed after retries.")


def _build_step_input(
    node: ParsedNode,
    graph: ValidatedWorkflowGraph,
    trigger_input: dict[str, Any],
    node_outputs: dict[str, dict[str, Any]],
    active_edges: set[str],
) -> tuple[bool, dict[str, Any]]:
    """Determine if a node should execute and build its structured input payload.

    For nodes with multiple incoming edges (joins), the default ``join_mode`` is
    ``"all"``, meaning all incoming edges must be active so the node never runs
    with incomplete upstream inputs. Setting ``config.join_mode = "any"`` allows
    execution when at least one incoming edge is active (e.g. diamond merges).
    """
    incoming_edges = graph.incoming[node.id]
    if not incoming_edges:
        return True, {
            "trigger": dict(trigger_input),
            "upstream": {},
            "latest": dict(trigger_input),
        }

    active_incoming = [
        edge for edge in incoming_edges if edge.id in active_edges
    ]
    if not active_incoming:
        return False, {}

    config = node.config if isinstance(node.config, dict) else {}
    join_mode = config.get("join_mode", "all")
    if join_mode not in {"all", "any"}:
        raise StepConfigurationError(
            f"Node '{node.id}' has invalid join_mode '{join_mode}'. Use 'all' or 'any'."
        )

    if join_mode == "all" and len(active_incoming) < len(incoming_edges):
        return False, {}

    upstream_outputs = {
        edge.source: node_outputs[edge.source]
        for edge in active_incoming
        if edge.source in node_outputs
    }
    latest_output = next(
        (
            upstream_outputs[node_id]
            for node_id in reversed(graph.execution_order)
            if node_id in upstream_outputs
        ),
        {},
    )

    return True, {
        "trigger": dict(trigger_input),
        "upstream": upstream_outputs,
        "latest": latest_output,
    }


def execute_workflow(
    db: Session,
    workflow: Workflow,
    input_data: dict[str, Any] | None = None,
    *,
    trigger_type: str = "manual",
    deps: ExecutionDependencies | None = None,
) -> WorkflowRun:
    """Validate and synchronously execute a saved workflow in topological order.

    Persists ``WorkflowRun`` and ``StepRun`` state transitions in PostgreSQL/SQLAlchemy.
    Raises ``WorkflowValidationError`` before creating a run if the DAG is invalid.
    """
    graph = validate_and_sort_workflow(workflow.definition)
    dependencies = deps or ExecutionDependencies()
    trigger_payload = dict(input_data or {})

    workflow_run = WorkflowRun(
        workflow_id=workflow.id,
        status="pending",
        trigger_type=trigger_type,
        input_data=trigger_payload,
    )
    db.add(workflow_run)
    db.flush()

    step_runs_by_node: dict[str, StepRun] = {}
    for node in graph.ordered_nodes:
        step_run = StepRun(
            workflow_run_id=workflow_run.id,
            node_id=node.id,
            node_type=node.kind,
            status="pending",
            input_data={},
            attempt=1,
        )
        db.add(step_run)
        step_runs_by_node[node.id] = step_run

    workflow_run.status = "running"
    workflow_run.started_at = _utcnow()
    db.commit()

    node_outputs: dict[str, dict[str, Any]] = {}
    active_edges: set[str] = set()

    try:
        for node in graph.ordered_nodes:
            step_run = step_runs_by_node[node.id]
            should_run, step_input = _build_step_input(
                node=node,
                graph=graph,
                trigger_input=trigger_payload,
                node_outputs=node_outputs,
                active_edges=active_edges,
            )

            if not should_run:
                step_run.status = "skipped"
                step_run.finished_at = _utcnow()
                db.commit()
                continue

            step_run.status = "running"
            step_run.input_data = step_input
            step_run.started_at = _utcnow()
            db.commit()

            start_perf = time.perf_counter()
            try:
                output, attempts = _execute_with_retries(
                    node, step_input, dependencies
                )
            except StepExecutionError as exc:
                elapsed_ms = int((time.perf_counter() - start_perf) * 1000)
                step_run.status = "failed"
                step_run.error = _truncate_error(exc.message)
                step_run.attempt = getattr(exc, "attempt", 1)
                step_run.duration_ms = elapsed_ms
                step_run.finished_at = _utcnow()

                _mark_remaining_skipped(
                    graph, node.id, step_runs_by_node
                )
                workflow_run.status = "failed"
                workflow_run.error = _truncate_error(
                    f"Step '{node.id}' ({node.kind}) failed: {exc.message}"
                )
                workflow_run.finished_at = _utcnow()
                db.commit()
                db.refresh(workflow_run)
                return workflow_run

            elapsed_ms = int((time.perf_counter() - start_perf) * 1000)
            step_run.status = "completed"
            step_run.output_data = output
            step_run.attempt = attempts
            step_run.duration_ms = elapsed_ms
            step_run.finished_at = _utcnow()
            db.commit()

            node_outputs[node.id] = output

            if node.kind == "condition":
                chosen_branch = output["branch"]
                for edge in graph.outgoing_by_handle[node.id].get(
                    chosen_branch, []
                ):
                    active_edges.add(edge.id)
            else:
                for edge in graph.outgoing[node.id]:
                    active_edges.add(edge.id)

        workflow_run.status = "completed"
        workflow_run.finished_at = _utcnow()
        db.commit()
        db.refresh(workflow_run)
        return workflow_run


    except Exception as exc:
        db.rollback()

        workflow_run = db.get(WorkflowRun, workflow_run.id) or workflow_run

        now = _utcnow()
        error_message = _truncate_error(
            f"Unexpected execution error: {type(exc).__name__}"
        )

        # Mark any step left running as failed.
        for step_run in workflow_run.step_runs:
            if step_run.status == "running":
                step_run.status = "failed"
                step_run.error = error_message
                step_run.finished_at = now

            # Mark steps that never started as skipped.
            elif step_run.status == "pending":
                step_run.status = "skipped"
                step_run.finished_at = now

        workflow_run.status = "failed"
        workflow_run.error = error_message
        workflow_run.finished_at = now

        db.commit()
        db.refresh(workflow_run)
        return workflow_run



def _mark_remaining_skipped(
    graph: ValidatedWorkflowGraph,
    failed_node_id: str,
    step_runs_by_node: dict[str, StepRun],
) -> None:
    seen_failed = False
    now = _utcnow()
    for node in graph.ordered_nodes:
        if node.id == failed_node_id:
            seen_failed = True
            continue
        if seen_failed:
            step_run = step_runs_by_node[node.id]
            if step_run.status == "pending":
                step_run.status = "skipped"
                step_run.finished_at = now
