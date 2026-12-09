import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";

import {
  ReactFlow,
  Background,
  Controls,
  MiniMap,
  Handle,
  Position,
  MarkerType,
  addEdge,
  useNodesState,
  useEdgesState,
  type Node,
  type Edge,
  type Connection,
  type NodeProps,
  type OnNodesChange,
  type OnEdgesChange,
} from "@xyflow/react";

import "@xyflow/react/dist/style.css";
import "./App.css";

import { Plus, Search, X } from "lucide-react";

import {
  ApiError,
  clearStoredToken,
  createWorkflow,
  getCurrentUser,
  getStoredToken,
  getWorkflow,
  getWorkflowRun,
  listWorkflowRuns,
  listWorkflows,
  loginUser,
  registerUser,
  rotateWorkflowWebhook,
  runWorkflow,
  setStoredToken,
  updateWorkflow,
  type SerializedEdge,
  type SerializedNode,
  type UserRead,
  type WorkflowDefinition,
  type WorkflowRead,
  type WorkflowRunRead,
} from "./api";
import { NodeConfigForm } from "./NodeConfigForm";
import { RunPanel } from "./RunPanel";
import { WebhookPanel } from "./WebhookPanel";

// ------------------------------------------
// Node kinds
//
// The kind is stored in each node's data and never inferred from the
// editable label, so renaming a node can't change what it is.
// ------------------------------------------

type NodeKind = "trigger" | "http" | "ai" | "condition" | "delay";

type KindMeta = {
  tag: string; // short kind name shown on the node
  defaultName: string; // label given to a newly added node
  description: string;
};

const KIND_ORDER: NodeKind[] = ["trigger", "http", "ai", "condition", "delay"];

const NODE_KINDS: Record<NodeKind, KindMeta> = {
  trigger: {
    tag: "Trigger",
    defaultName: "Webhook Trigger",
    description: "Start from an event",
  },
  http: {
    tag: "HTTP",
    defaultName: "HTTP Request",
    description: "Call an external API",
  },
  ai: {
    tag: "AI",
    defaultName: "AI Analysis",
    description: "Process data with AI",
  },
  condition: {
    tag: "Condition",
    defaultName: "Condition",
    description: "Branch your workflow",
  },
  delay: {
    tag: "Delay",
    defaultName: "Delay",
    description: "Wait before continuing",
  },
};

type FlowNodeData = {
  label: string;
  kind: NodeKind;
  config?: Record<string, unknown>;
};

type FlowNode = Node<FlowNodeData, "workflow">;

const ExecutionStatusContext = createContext<Record<string, string>>({});

function isNodeKind(value: unknown): value is NodeKind {
  return (
    typeof value === "string" &&
    (KIND_ORDER as string[]).includes(value)
  );
}

// ------------------------------------------
// Visual constants that React Flow takes as props rather than CSS.
// Keep these in step with --edge, --line-strong and --panel in index.css.
// ------------------------------------------

const EDGE_COLOR = "#7a7566";
const GRID_MINOR = "#d3cdbd";
const GRID_MAJOR = "#b3ab96";
const MINIMAP_BG = "#faf8f3";
const MINIMAP_NODE = "#c9c2b0";
const MINIMAP_MASK = "rgba(27, 26, 23, 0.07)";

// ------------------------------------------
// Glyphs: plain geometric marks drawn in ink, one per kind
// ------------------------------------------

function KindGlyph({ kind, size = 16 }: { kind: NodeKind; size?: number }) {
  let shape;

  switch (kind) {
    case "trigger":
      shape = <path d="M4.5 3 L13 8 L4.5 13 Z" />;
      break;
    case "http":
      shape = (
        <>
          <path d="M2.5 5.5 H12.5 M10 3 L12.5 5.5 L10 8" />
          <path d="M13.5 10.5 H3.5 M6 8 L3.5 10.5 L6 13" />
        </>
      );
      break;
    case "ai":
      shape = (
        <path d="M8 2 L9.5 6.5 L14 8 L9.5 9.5 L8 14 L6.5 9.5 L2 8 L6.5 6.5 Z" />
      );
      break;
    case "condition":
      shape = <path d="M8 2 L14 8 L8 14 L2 8 Z" />;
      break;
    default:
      shape = (
        <>
          <circle cx="8" cy="8" r="5.5" />
          <path d="M8 5 V8.2 L10 9.5" />
        </>
      );
  }

  return (
    <svg
      className="glyph"
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {shape}
    </svg>
  );
}

function BrandMark() {
  return (
    <svg
      className="brand-mark"
      width="26"
      height="26"
      viewBox="0 0 26 26"
      fill="none"
      strokeWidth="1.5"
      aria-hidden="true"
    >
      <rect className="brand-square" x="2.75" y="15.75" width="6.5" height="6.5" />
      <rect className="brand-square" x="16.75" y="3.75" width="6.5" height="6.5" />
      <path className="brand-curve" d="M9.25 19 C 15 19, 11 7, 16.75 7" />
    </svg>
  );
}

// ------------------------------------------
// Custom workflow node
// ------------------------------------------

function WorkflowNode({ id, data, selected }: NodeProps<FlowNode>) {
  const meta = NODE_KINDS[data.kind];
  const isTrigger = data.kind === "trigger";
  const isCondition = data.kind === "condition";
  const statusByNode = useContext(ExecutionStatusContext);
  const runStatus = statusByNode[id];

  return (
    <div
      className={`flow-node${selected ? " is-selected" : ""}${
        runStatus ? ` is-status-${runStatus}` : ""
      }`}
      data-kind={data.kind}
    >
      {/* A trigger starts a workflow, so it has no input port. */}
      {!isTrigger && <Handle type="target" position={Position.Left} />}

      <div className="flow-node__head">
        <KindGlyph kind={data.kind} size={15} />
        <span>{meta.tag}</span>
        {runStatus && (
          <span
            className={`flow-node__status flow-node__status--${runStatus}`}
            title={`Last run: ${runStatus}`}
          >
            {runStatus}
          </span>
        )}
      </div>

      <div className="flow-node__name" title={data.label}>
        {data.label || "Untitled node"}
      </div>

      {isCondition ? (
        <div className="flow-node__ports">
          <div className="flow-node__port">
            <span>True</span>
            <Handle id="true" type="source" position={Position.Right} />
          </div>
          <div className="flow-node__port">
            <span>False</span>
            <Handle id="false" type="source" position={Position.Right} />
          </div>
        </div>
      ) : (
        <Handle type="source" position={Position.Right} />
      )}
    </div>
  );
}

const nodeTypes = {
  workflow: WorkflowNode,
};

// ------------------------------------------
// Edges: true Bezier curves ("default" is React Flow's Bezier edge;
// "smoothstep" is the stepped, right-angled one).
// ------------------------------------------

function makeEdge(
  source: string,
  target: string,
  sourceHandle: string | null = null,
  targetHandle: string | null = null,
  id?: string
): Edge {
  const label =
    sourceHandle === "true"
      ? "True"
      : sourceHandle === "false"
        ? "False"
        : undefined;

  return {
    id: id ?? `e-${source}${sourceHandle ? `:${sourceHandle}` : ""}-${target}`,
    source,
    target,
    sourceHandle,
    targetHandle,
    type: "default",
    label,
    labelBgPadding: [6, 3],
    labelBgBorderRadius: 2,
    markerEnd: {
      type: MarkerType.ArrowClosed,
      width: 16,
      height: 16,
      color: EDGE_COLOR,
    },
  };
}

// ------------------------------------------
// Serialization helpers
// ------------------------------------------

function serializeDefinition(
  nodes: FlowNode[],
  edges: Edge[]
): WorkflowDefinition {
  const cleanNodes: SerializedNode[] = nodes.map((node) => {
    const data: SerializedNode["data"] = {
      label: node.data.label,
      kind: node.data.kind,
    };
    if (node.data.config && Object.keys(node.data.config).length > 0) {
      data.config = node.data.config;
    }
    return {
      id: node.id,
      type: "workflow",
      position: {
        x: node.position.x,
        y: node.position.y,
      },
      data,
    };
  });

  const cleanEdges: SerializedEdge[] = edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
    sourceHandle: edge.sourceHandle ?? null,
    targetHandle: edge.targetHandle ?? null,
    type: "default",
  }));

  return {
    nodes: cleanNodes,
    edges: cleanEdges,
  };
}

function deserializeDefinition(definition?: WorkflowDefinition | null): {
  nodes: FlowNode[];
  edges: Edge[];
} {
  const rawNodes = Array.isArray(definition?.nodes) ? definition.nodes : [];
  const rawEdges = Array.isArray(definition?.edges) ? definition.edges : [];

  const nodes: FlowNode[] = rawNodes.map((raw) => {
    const kind: NodeKind = isNodeKind(raw.data?.kind)
      ? raw.data.kind
      : "delay";

    const rawConfig = raw.data?.config;
    const config =
      rawConfig &&
      typeof rawConfig === "object" &&
      !Array.isArray(rawConfig)
        ? (rawConfig as Record<string, unknown>)
        : undefined;

    return {
      id: String(raw.id),
      type: "workflow",
      position: {
        x: typeof raw.position?.x === "number" ? raw.position.x : 0,
        y: typeof raw.position?.y === "number" ? raw.position.y : 0,
      },
      data: {
        label:
          typeof raw.data?.label === "string"
            ? raw.data.label
            : NODE_KINDS[kind].defaultName,
        kind,
        ...(config ? { config } : {}),
      },
    };
  });

  const edges: Edge[] = rawEdges.map((raw) =>
    makeEdge(
      String(raw.source),
      String(raw.target),
      raw.sourceHandle ?? null,
      raw.targetHandle ?? null,
      raw.id ? String(raw.id) : undefined
    )
  );

  return { nodes, edges };
}

// ------------------------------------------
// Initial workflow data (used for new drafts)
// ------------------------------------------

const initialNodes: FlowNode[] = [
  {
    id: "1",
    type: "workflow",
    position: { x: 40, y: 180 },
    data: { label: "Webhook Trigger", kind: "trigger" },
  },
  {
    id: "2",
    type: "workflow",
    position: { x: 360, y: 180 },
    data: { label: "HTTP Request", kind: "http" },
  },
  {
    id: "3",
    type: "workflow",
    position: { x: 680, y: 180 },
    data: { label: "AI Analysis", kind: "ai" },
  },
  {
    id: "4",
    type: "workflow",
    position: { x: 1000, y: 180 },
    data: { label: "Condition", kind: "condition" },
  },
];

const initialEdges: Edge[] = [
  makeEdge("1", "2"),
  makeEdge("2", "3"),
  makeEdge("3", "4"),
];

function plural(count: number, word: string) {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}

// ------------------------------------------
// Auth view
// ------------------------------------------

function AuthScreen({
  initialError,
  onAuthenticated,
}: {
  initialError: string | null;
  onAuthenticated: (token: string, user: UserRead) => Promise<void>;
}) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(initialError);

  useEffect(() => {
    setError(initialError);
  }, [initialError]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);

    const trimmedEmail = email.trim();
    if (!trimmedEmail) {
      setError("Please enter your email address.");
      return;
    }

    if (mode === "register" && password.length < 8) {
      setError("Password must be at least 8 characters.");
      return;
    }

    if (!password) {
      setError("Please enter your password.");
      return;
    }

    setSubmitting(true);
    try {
      if (mode === "register") {
        await registerUser(trimmedEmail, password);
      }

      const tokenResult = await loginUser(trimmedEmail, password);
      setStoredToken(tokenResult.access_token);

      const currentUser = await getCurrentUser(tokenResult.access_token);
      setPassword("");
      await onAuthenticated(tokenResult.access_token, currentUser);
    } catch (err) {
      clearStoredToken();
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Authentication failed. Please try again.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <BrandMark />
          <span className="brand-name">FlowOps</span>
        </div>
      </header>

      <main className="auth-stage">
        <div className="auth-card">
          <div className="auth-card__head">
            <h1 className="auth-card__title">
              {mode === "login" ? "Sign in" : "Create account"}
            </h1>
            <p className="auth-card__subtitle">
              {mode === "login"
                ? "Sign in to load and save your workflows."
                : "Register a FlowOps account to save workflows."}
            </p>
          </div>

          {error && (
            <div className="status-banner status-banner--error" role="alert">
              {error}
            </div>
          )}

          <form className="auth-form" onSubmit={handleSubmit}>
            <label className="field-label" htmlFor="auth-email">
              Email
            </label>
            <input
              id="auth-email"
              type="email"
              className="input"
              autoComplete="email"
              placeholder="you@company.com"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              disabled={submitting}
              required
            />

            <label className="field-label" htmlFor="auth-password">
              Password
            </label>
            <input
              id="auth-password"
              type="password"
              className="input"
              autoComplete={
                mode === "login" ? "current-password" : "new-password"
              }
              placeholder={
                mode === "register" ? "At least 8 characters" : "Password"
              }
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              disabled={submitting}
              required
            />

            <button
              type="submit"
              className="btn btn-primary auth-submit"
              disabled={submitting}
            >
              {submitting
                ? mode === "login"
                  ? "Signing in..."
                  : "Creating account..."
                : mode === "login"
                  ? "Sign in"
                  : "Create account"}
            </button>
          </form>

          <hr className="rule" />

          <div className="auth-switch">
            <span>
              {mode === "login"
                ? "Need an account?"
                : "Already have an account?"}
            </span>
            <button
              type="button"
              className="link-button"
              onClick={() => {
                setMode(mode === "login" ? "register" : "login");
                setError(null);
              }}
              disabled={submitting}
            >
              {mode === "login" ? "Register" : "Sign in"}
            </button>
          </div>
        </div>
      </main>
    </div>
  );
}

// ------------------------------------------
// Main application
// ------------------------------------------

function App() {
  const [authStatus, setAuthStatus] = useState<
    "checking" | "unauthenticated" | "authenticated"
  >("checking");
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<UserRead | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);

  const [workflows, setWorkflows] = useState<WorkflowRead[]>([]);
  const [activeWorkflowId, setActiveWorkflowId] = useState<number | null>(null);
  const [workflowName, setWorkflowName] = useState("Untitled workflow");
  const [isLoadingWorkflows, setIsLoadingWorkflows] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [hasUnsavedChanges, setHasUnsavedChanges] = useState(false);
  const [apiError, setApiError] = useState<string | null>(null);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);

  const [nodes, setNodes, onNodesChange] = useNodesState<FlowNode>(initialNodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>(initialEdges);
  const [search, setSearch] = useState("");

  const [inspectorTab, setInspectorTab] = useState<
    "configure" | "runs" | "webhook"
  >("configure");
  const [runs, setRuns] = useState<WorkflowRunRead[]>([]);
  const [selectedRun, setSelectedRun] = useState<WorkflowRunRead | null>(null);
  const [isLoadingRuns, setIsLoadingRuns] = useState(false);
  const [isLoadingRunDetail, setIsLoadingRunDetail] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);

  const [isRunModalOpen, setIsRunModalOpen] = useState(false);
  const [triggerInputText, setTriggerInputText] = useState("{}");
  const [triggerInputError, setTriggerInputError] = useState<string | null>(
    null
  );
  const [isRunning, setIsRunning] = useState(false);
  const [runModalError, setRunModalError] = useState<string | null>(null);

  // The plaintext webhook secret lives only in this state: never persisted,
  // never refetched, and cleared whenever the workflow or session changes.
  const [webhookSecret, setWebhookSecret] = useState<{
    workflowId: number;
    secret: string;
  } | null>(null);
  const [isRotatingWebhook, setIsRotatingWebhook] = useState(false);
  const [webhookError, setWebhookError] = useState<string | null>(null);
  const webhookRequestGeneration = useRef(0);

  const stepStatusByNodeId = useMemo(() => {
    const map: Record<string, string> = {};
    if (selectedRun) {
      for (const step of selectedRun.step_runs) {
        map[step.node_id] = step.status;
      }
    }
    return map;
  }, [selectedRun]);

  const loadRunsForWorkflow = async (
    activeToken: string,
    workflowId: number
  ) => {
    setIsLoadingRuns(true);
    setRunError(null);
    try {
      const list = await listWorkflowRuns(activeToken, workflowId);
      setRuns(list);
      setSelectedRun((prev) => {
        if (list.length === 0) return null;
        if (prev && prev.workflow_id === workflowId) {
          const match = list.find((r) => r.id === prev.id);
          return match ?? list[0];
        }
        return list[0];
      });
    } catch (err) {
      if (err instanceof ApiError && err.isUnauthorized) {
        handleUnauthorized();
        return;
      }
      setRunError(
        err instanceof ApiError ? err.message : "Failed to load run history."
      );
    } finally {
      setIsLoadingRuns(false);
    }
  };

  // Load a workflow object into the canvas without triggering dirty state
  const applyWorkflowToCanvas = (
    workflow: WorkflowRead,
    activeToken?: string
  ) => {
    webhookRequestGeneration.current += 1;
    const restored = deserializeDefinition(workflow.definition);
    setActiveWorkflowId(workflow.id);
    setWorkflowName(workflow.name);
    setNodes(restored.nodes);
    setEdges(restored.edges);
    setHasUnsavedChanges(false);
    setApiError(null);
    setRuns([]);
    setSelectedRun(null);
    setRunError(null);
    setWebhookSecret(null);
    setWebhookError(null);
    const tok = activeToken ?? token;
    if (tok) {
      void loadRunsForWorkflow(tok, workflow.id);
    }
  };

  const resetToNewDraft = () => {
    webhookRequestGeneration.current += 1;
    setActiveWorkflowId(null);
    setWorkflowName("Untitled workflow");
    setNodes(initialNodes);
    setEdges(initialEdges);
    setHasUnsavedChanges(false);
    setApiError(null);
    setSaveMessage(null);
    setRuns([]);
    setSelectedRun(null);
    setRunError(null);
    setWebhookSecret(null);
    setWebhookError(null);
    setInspectorTab("configure");
  };

  const handleUnauthorized = (message = "Session expired. Please sign in again.") => {
    webhookRequestGeneration.current += 1;
    clearStoredToken();
    setToken(null);
    setUser(null);
    setWorkflows([]);
    setWebhookSecret(null);
    setWebhookError(null);
    setAuthError(message);
    setAuthStatus("unauthenticated");
  };

  const loadUserWorkflows = async (activeToken: string) => {
    setIsLoadingWorkflows(true);
    setApiError(null);
    try {
      const list = await listWorkflows(activeToken);
      setWorkflows(list);

      if (list.length > 0) {
        applyWorkflowToCanvas(list[0], activeToken);
      } else {
        resetToNewDraft();
      }
    } catch (err) {
      if (err instanceof ApiError && err.isUnauthorized) {
        handleUnauthorized();
        return;
      }
      setApiError(
        err instanceof ApiError
          ? err.message
          : "Failed to load your saved workflows."
      );
    } finally {
      setIsLoadingWorkflows(false);
    }
  };

  // Restore session on mount
  useEffect(() => {
    let cancelled = false;

    const restoreSession = async () => {
      const stored = getStoredToken();
      if (!stored) {
        if (!cancelled) {
          setAuthStatus("unauthenticated");
        }
        return;
      }

      try {
        const currentUser = await getCurrentUser(stored);
        if (cancelled) return;
        setToken(stored);
        setUser(currentUser);
        setAuthError(null);
        setAuthStatus("authenticated");
        await loadUserWorkflows(stored);
      } catch (err) {
        if (cancelled) return;
        clearStoredToken();
        setToken(null);
        setUser(null);
        setAuthError(
          err instanceof ApiError && !err.isUnauthorized ? err.message : null
        );
        setAuthStatus("unauthenticated");
      }
    };

    void restoreSession();

    return () => {
      cancelled = true;
    };
  }, []);

  const handleAuthenticated = async (
    newToken: string,
    authenticatedUser: UserRead
  ) => {
    setToken(newToken);
    setUser(authenticatedUser);
    setAuthError(null);
    setAuthStatus("authenticated");
    await loadUserWorkflows(newToken);
  };

  const handleSignOut = () => {
    webhookRequestGeneration.current += 1;
    clearStoredToken();
    setToken(null);
    setUser(null);
    setWorkflows([]);
    setActiveWorkflowId(null);
    setWorkflowName("Untitled workflow");
    setNodes(initialNodes);
    setEdges(initialEdges);
    setHasUnsavedChanges(false);
    setApiError(null);
    setSaveMessage(null);
    setRuns([]);
    setSelectedRun(null);
    setRunError(null);
    setWebhookSecret(null);
    setWebhookError(null);
    setIsRunModalOpen(false);
    setAuthError(null);
    setAuthStatus("unauthenticated");
  };

  // Selection lives in React Flow's own node state, so clicking, box-selecting
  // and adding a node all drive the inspector the same way.
  const selectedNodes = nodes.filter((node) => node.selected);
  const selectedNode = selectedNodes.length === 1 ? selectedNodes[0] : undefined;

  const handleNodesChange: OnNodesChange<FlowNode> = (changes) => {
    onNodesChange(changes);
    if (
      changes.getByType("position").length > 0 ||
      changes.getByType("remove").length > 0 ||
      changes.getByType("add").length > 0 ||
      changes.getByType("replace").length > 0
    ) {
      setHasUnsavedChanges(true);
      setSaveMessage(null);
    }
  };

  const handleEdgesChange: OnEdgesChange<Edge> = (changes) => {
    onEdgesChange(changes);
    if (
      changes.getByType("remove").length > 0 ||
      changes.getByType("add").length > 0 ||
      changes.getByType("replace").length > 0
    ) {
      setHasUnsavedChanges(true);
      setSaveMessage(null);
    }
  };

  // Connect nodes

  const onConnect = (connection: Connection) => {
    setEdges((current) =>
      addEdge(
        makeEdge(
          connection.source,
          connection.target,
          connection.sourceHandle,
          connection.targetHandle
        ),
        current
      )
    );
    setHasUnsavedChanges(true);
    setSaveMessage(null);
  };

  // Add a node from the library

  const addNode = (kind: NodeKind) => {
    const id = crypto.randomUUID();

    const newNode: FlowNode = {
      id,
      type: "workflow",
      position: {
        x: 180 + nodes.length * 35,
        y: 360 + (nodes.length % 3) * 30,
      },
      data: {
        label: NODE_KINDS[kind].defaultName,
        kind,
        config:
          kind === "delay"
            ? { seconds: 1 }
            : kind === "condition"
              ? { operator: "eq" }
              : {},
      },
      selected: true,
    };

    setNodes((current) => [
      ...current.map((node) =>
        node.selected ? { ...node, selected: false } : node
      ),
      newNode,
    ]);
    setHasUnsavedChanges(true);
    setSaveMessage(null);
  };

  // Rename the selected node (its kind is untouched)

  const updateNodeName = (value: string) => {
    if (!selectedNode) return;

    setNodes((current) =>
      current.map((node) =>
        node.id === selectedNode.id
          ? { ...node, data: { ...node.data, label: value } }
          : node
      )
    );
    setHasUnsavedChanges(true);
    setSaveMessage(null);
  };

  const updateNodeConfig = (nextConfig: Record<string, unknown>) => {
    if (!selectedNode) return;

    setNodes((current) =>
      current.map((node) =>
        node.id === selectedNode.id
          ? { ...node, data: { ...node.data, config: nextConfig } }
          : node
      )
    );
    setHasUnsavedChanges(true);
    setSaveMessage(null);
  };

  // Delete the selected node and any connections attached to it

  const deleteSelectedNode = () => {
    if (!selectedNode) return;

    const id = selectedNode.id;

    setNodes((current) => current.filter((node) => node.id !== id));

    setEdges((current) =>
      current.filter((edge) => edge.source !== id && edge.target !== id)
    );
    setHasUnsavedChanges(true);
    setSaveMessage(null);
  };

  const clearSelection = () => {
    setNodes((current) =>
      current.map((node) =>
        node.selected ? { ...node, selected: false } : node
      )
    );
  };

  // Save current workflow (POST for new draft, PUT for existing)

  const handleSave = async () => {
    if (!token || isSaving) return;

    const trimmedName = workflowName.trim() || "Untitled workflow";
    if (trimmedName !== workflowName) {
      setWorkflowName(trimmedName);
    }

    const definition = serializeDefinition(nodes, edges);

    setIsSaving(true);
    setApiError(null);
    setSaveMessage(null);

    try {
      if (activeWorkflowId === null) {
        const created = await createWorkflow(token, {
          name: trimmedName,
          definition,
        });
        setWorkflows((current) => [created, ...current]);
        setActiveWorkflowId(created.id);
        setWorkflowName(created.name);
        setHasUnsavedChanges(false);
        setSaveMessage("Saved");
      } else {
        const updated = await updateWorkflow(token, activeWorkflowId, {
          name: trimmedName,
          definition,
        });
        setWorkflows((current) =>
          current.map((wf) => (wf.id === updated.id ? updated : wf))
        );
        setWorkflowName(updated.name);
        setHasUnsavedChanges(false);
        setSaveMessage("Saved");
      }
    } catch (err) {
      if (err instanceof ApiError && err.isUnauthorized) {
        handleUnauthorized();
        return;
      }
      setApiError(
        err instanceof ApiError ? err.message : "Failed to save workflow."
      );
    } finally {
      setIsSaving(false);
    }
  };

  // Switch to another saved workflow or start a new one

  const handleSelectWorkflow = async (value: string) => {
    if (!token) return;

    if (value === "__new__") {
      if (activeWorkflowId === null && !hasUnsavedChanges) return;
      if (
        hasUnsavedChanges &&
        !window.confirm(
          "You have unsaved changes. Discard them and start a new workflow?"
        )
      ) {
        return;
      }
      resetToNewDraft();
      return;
    }

    const nextId = Number(value);
    if (!Number.isFinite(nextId) || nextId === activeWorkflowId) return;

    if (
      hasUnsavedChanges &&
      !window.confirm(
        "You have unsaved changes. Discard them and switch workflows?"
      )
    ) {
      return;
    }

    setIsLoadingWorkflows(true);
    setApiError(null);
    setSaveMessage(null);
    try {
      const loaded = await getWorkflow(token, nextId);
      setWorkflows((current) =>
        current.map((wf) => (wf.id === loaded.id ? loaded : wf))
      );
      applyWorkflowToCanvas(loaded);
    } catch (err) {
      if (err instanceof ApiError && err.isUnauthorized) {
        handleUnauthorized();
        return;
      }
      setApiError(
        err instanceof ApiError ? err.message : "Failed to load workflow."
      );
    } finally {
      setIsLoadingWorkflows(false);
    }
  };

  const handleSelectRun = async (runId: number) => {
    if (!token || activeWorkflowId === null) return;
    setIsLoadingRunDetail(true);
    setRunError(null);
    try {
      const detail = await getWorkflowRun(token, activeWorkflowId, runId);
      setSelectedRun(detail);
    } catch (err) {
      if (err instanceof ApiError && err.isUnauthorized) {
        handleUnauthorized();
        return;
      }
      setRunError(
        err instanceof ApiError ? err.message : "Failed to load run details."
      );
    } finally {
      setIsLoadingRunDetail(false);
    }
  };

  const handleOpenRunModal = () => {
    setRunModalError(null);
    setTriggerInputError(null);
    setIsRunModalOpen(true);
  };

  const handleExecuteRun = async () => {
    if (!token || activeWorkflowId === null || hasUnsavedChanges || isRunning) {
      return;
    }

    let parsedInput: Record<string, unknown> = {};
    const trimmed = triggerInputText.trim();
    if (trimmed) {
      try {
        const parsed = JSON.parse(trimmed);
        if (
          typeof parsed !== "object" ||
          parsed === null ||
          Array.isArray(parsed)
        ) {
          setTriggerInputError(
            "Trigger input must be a JSON object (for example, {} or {\"amount\": 250})."
          );
          return;
        }
        parsedInput = parsed as Record<string, unknown>;
      } catch {
        setTriggerInputError("Trigger input is not valid JSON.");
        return;
      }
    }

    setTriggerInputError(null);
    setRunModalError(null);
    setIsRunning(true);

    try {
      const result = await runWorkflow(token, activeWorkflowId, parsedInput);
      setRuns((current) => [result, ...current]);
      setSelectedRun(result);
      setIsRunModalOpen(false);
      setInspectorTab("runs");
    } catch (err) {
      if (err instanceof ApiError && err.isUnauthorized) {
        setIsRunModalOpen(false);
        handleUnauthorized();
        return;
      }
      setRunModalError(
        err instanceof ApiError ? err.message : "Workflow execution failed."
      );
    } finally {
      setIsRunning(false);
    }
  };

  const activeWorkflow =
    workflows.find((wf) => wf.id === activeWorkflowId) ?? null;

  const handleRotateWebhook = async () => {
    if (!token || activeWorkflowId === null || isRotatingWebhook) return;

    if (
      activeWorkflow?.webhook_id &&
      !window.confirm(
        "Rotate the webhook secret? The current secret stops working immediately."
      )
    ) {
      return;
    }

    const workflowId = activeWorkflowId;
    const requestGeneration = ++webhookRequestGeneration.current;
    setIsRotatingWebhook(true);
    setWebhookError(null);

    try {
      const result = await rotateWorkflowWebhook(token, workflowId);

      if (webhookRequestGeneration.current !== requestGeneration) return;

      setWebhookSecret({ workflowId, secret: result.webhook_secret });
      setWorkflows((current) =>
        current.map((wf) =>
          wf.id === workflowId ? { ...wf, webhook_id: result.webhook_id } : wf
        )
      );
    } catch (err) {
      if (webhookRequestGeneration.current !== requestGeneration) return;

      if (err instanceof ApiError && err.isUnauthorized) {
        handleUnauthorized();
        return;
      }
      setWebhookError(
        err instanceof ApiError
          ? err.message
          : "Failed to rotate webhook credentials."
      );
    } finally {
      if (webhookRequestGeneration.current === requestGeneration) {
        setIsRotatingWebhook(false);
      }
    }
  };

  const selectedNodeIncomingCount = selectedNode
    ? edges.filter((edge) => edge.target === selectedNode.id).length
    : 0;

  // Library search matches name, kind and description

  const query = search.trim().toLowerCase();

  const visibleKinds = KIND_ORDER.filter((kind) => {
    if (!query) return true;
    const meta = NODE_KINDS[kind];
    return (
      meta.defaultName.toLowerCase().includes(query) ||
      meta.tag.toLowerCase().includes(query) ||
      meta.description.toLowerCase().includes(query)
    );
  });

  if (authStatus === "checking") {
    return (
      <div className="app-shell">
        <header className="topbar">
          <div className="brand">
            <BrandMark />
            <span className="brand-name">FlowOps</span>
          </div>
        </header>
        <main className="auth-stage">
          <div className="auth-card">
            <p className="auth-card__subtitle">Restoring session...</p>
          </div>
        </main>
      </div>
    );
  }

  if (authStatus === "unauthenticated") {
    return (
      <AuthScreen
        initialError={authError}
        onAuthenticated={handleAuthenticated}
      />
    );
  }

  const statusLabel = isSaving
    ? "Saving..."
    : isLoadingWorkflows
      ? "Loading..."
      : hasUnsavedChanges
        ? "Unsaved changes"
        : activeWorkflowId === null
          ? "Unsaved draft"
          : saveMessage ?? "Saved";

  return (
    <div className="app-shell">
      {/* Top bar */}

      <header className="topbar">
        <div className="brand">
          <BrandMark />
          <span className="brand-name">FlowOps</span>
        </div>

        <div className="topbar-actions">
          {user && (
            <span className="user-email" title={user.email}>
              {user.email}
            </span>
          )}

          <button
            type="button"
            className="btn"
            onClick={handleSignOut}
          >
            Sign out
          </button>

          <span className="draft-status">{statusLabel}</span>

          <button
            type="button"
            className="btn"
            onClick={() => void handleSave()}
            disabled={isSaving || isLoadingWorkflows}
          >
            {isSaving ? "Saving..." : "Save"}
          </button>

          <button
            type="button"
            className="btn btn-primary"
            onClick={handleOpenRunModal}
            disabled={isRunning || isLoadingWorkflows}
          >
            {isRunning ? "Running..." : "Run workflow"}
          </button>
        </div>
      </header>

      {/* Main workspace */}

      <main className="workspace">
        {/* Left: node library */}

        <aside className="panel sidebar">
          <div className="panel-head">
            <h2 className="panel-title">Nodes</h2>
          </div>

          <label className="search">
            <Search size={16} aria-hidden="true" />
            <input
              type="search"
              placeholder="Search nodes"
              aria-label="Search nodes"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
          </label>

          <div className="library">
            {visibleKinds.length > 0 ? (
              <ul className="library-list">
                {visibleKinds.map((kind) => {
                  const meta = NODE_KINDS[kind];

                  return (
                    <li key={kind}>
                      <button
                        type="button"
                        className="library-item"
                        onClick={() => addNode(kind)}
                        aria-label={`Add ${meta.defaultName}`}
                      >
                        <KindGlyph kind={kind} />

                        <span className="library-copy">
                          <strong>{meta.defaultName}</strong>
                          <span>{meta.description}</span>
                        </span>

                        <Plus
                          size={16}
                          className="library-add"
                          aria-hidden="true"
                        />
                      </button>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="library-empty">
                No nodes match &ldquo;{search.trim()}&rdquo;. Try &ldquo;http&rdquo; or &ldquo;branch&rdquo;.
              </p>
            )}
          </div>
        </aside>

        {/* Centre: workflow editor */}

        <section className="editor">
          <div className="editor-bar">
            <div className="editor-title">
              <input
                type="text"
                className="workflow-name-input"
                aria-label="Workflow name"
                maxLength={255}
                value={workflowName}
                onChange={(event) => {
                  setWorkflowName(event.target.value);
                  setHasUnsavedChanges(true);
                  setSaveMessage(null);
                }}
              />

              <select
                className="workflow-select"
                aria-label="Switch workflow"
                value={activeWorkflowId === null ? "__new__" : String(activeWorkflowId)}
                onChange={(event) => void handleSelectWorkflow(event.target.value)}
                disabled={isLoadingWorkflows || isSaving}
              >
                {activeWorkflowId === null && (
                  <option value="__new__">New draft</option>
                )}
                {workflows.map((wf) => (
                  <option key={wf.id} value={String(wf.id)}>
                    {wf.name}
                  </option>
                ))}
                {activeWorkflowId !== null && (
                  <option value="__new__">+ New workflow</option>
                )}
              </select>

              <span className="tag">
                {activeWorkflowId === null ? "Draft" : `#${activeWorkflowId}`}
              </span>
            </div>

            <div className="editor-stats">
              <span>{plural(nodes.length, "node")}</span>
              <span>{plural(edges.length, "connection")}</span>
            </div>
          </div>

          {apiError && (
            <div className="editor-error" role="alert">
              <span>{apiError}</span>
              <button
                type="button"
                className="icon-button"
                onClick={() => setApiError(null)}
                aria-label="Dismiss error"
              >
                <X size={15} aria-hidden="true" />
              </button>
            </div>
          )}

          <div className="canvas">
            <ExecutionStatusContext.Provider value={stepStatusByNodeId}>
              <ReactFlow
                nodes={nodes}
                edges={edges}
                nodeTypes={nodeTypes}
                onNodesChange={handleNodesChange}
                onEdgesChange={handleEdgesChange}
                onConnect={onConnect}
                onNodeClick={() => setInspectorTab("configure")}
                fitView
                fitViewOptions={{ padding: 0.2 }}
                defaultEdgeOptions={{ type: "default" }}
                proOptions={{ hideAttribution: true }}
              >
                {/* Drafting-paper grid: a dot every 20px, a heavier one every 100px */}
                <Background id="grid-minor" gap={20} size={1} color={GRID_MINOR} />
                <Background id="grid-major" gap={100} size={2} color={GRID_MAJOR} />

                <Controls />

                <MiniMap
                  bgColor={MINIMAP_BG}
                  nodeColor={MINIMAP_NODE}
                  maskColor={MINIMAP_MASK}
                  style={{ width: 160, height: 104 }}
                  pannable
                  zoomable
                />
              </ReactFlow>
            </ExecutionStatusContext.Provider>

            <div className="canvas-hint">
              Drag nodes to arrange them. Drag from a port to connect. Press
              Backspace to delete the selection.
            </div>
          </div>
        </section>

        {/* Right: inspector */}

        <aside className="panel inspector">
          <div className="panel-head">
            <div className="inspector-tabs" role="tablist" aria-label="Inspector">
              <button
                type="button"
                role="tab"
                aria-selected={inspectorTab === "configure"}
                className={`inspector-tab${
                  inspectorTab === "configure" ? " is-active" : ""
                }`}
                onClick={() => setInspectorTab("configure")}
              >
                Configure
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={inspectorTab === "runs"}
                className={`inspector-tab${
                  inspectorTab === "runs" ? " is-active" : ""
                }`}
                onClick={() => setInspectorTab("runs")}
              >
                Runs{runs.length > 0 ? ` (${runs.length})` : ""}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={inspectorTab === "webhook"}
                className={`inspector-tab${
                  inspectorTab === "webhook" ? " is-active" : ""
                }`}
                onClick={() => setInspectorTab("webhook")}
              >
                Webhook
              </button>
            </div>

            {inspectorTab === "configure" && selectedNode && (
              <button
                type="button"
                className="icon-button"
                onClick={clearSelection}
                aria-label="Deselect node"
              >
                <X size={18} aria-hidden="true" />
              </button>
            )}
          </div>

          {inspectorTab === "runs" ? (
            <RunPanel
              workflowId={activeWorkflowId}
              runs={runs}
              selectedRun={selectedRun}
              isLoadingRuns={isLoadingRuns}
              isLoadingDetail={isLoadingRunDetail}
              error={runError}
              onRefresh={() => {
                if (token && activeWorkflowId !== null) {
                  void loadRunsForWorkflow(token, activeWorkflowId);
                }
              }}
              onSelectRun={(runId) => void handleSelectRun(runId)}
            />
          ) : inspectorTab === "webhook" ? (
            <WebhookPanel
              workflowId={activeWorkflowId}
              webhookId={activeWorkflow?.webhook_id ?? null}
              secret={
                webhookSecret !== null &&
                webhookSecret.workflowId === activeWorkflowId
                  ? webhookSecret.secret
                  : null
              }
              isRotating={isRotatingWebhook}
              error={webhookError}
              onRotate={() => void handleRotateWebhook()}
            />
          ) : selectedNode ? (
            <div className="inspector-body">
              <div className="inspector-kind">
                <KindGlyph kind={selectedNode.data.kind} />
                <span>{NODE_KINDS[selectedNode.data.kind].tag}</span>
              </div>

              <p className="inspector-name">
                {selectedNode.data.label || "Untitled node"}
              </p>

              <p className="inspector-desc">
                {NODE_KINDS[selectedNode.data.kind].description}
              </p>

              <hr className="rule" />

              <label className="field-label" htmlFor="node-name">
                Name
              </label>

              <input
                id="node-name"
                className="input"
                maxLength={48}
                value={selectedNode.data.label}
                onChange={(event) => updateNodeName(event.target.value)}
              />

              <NodeConfigForm
                nodeId={selectedNode.id}
                kind={selectedNode.data.kind}
                config={selectedNode.data.config}
                hasMultipleInputs={selectedNodeIncomingCount > 1}
                onChange={updateNodeConfig}
              />

              <span className="field-label">Node ID</span>
              <div className="readonly">{selectedNode.id}</div>

              <hr className="rule" />

              <button
                type="button"
                className="btn btn-danger"
                onClick={deleteSelectedNode}
              >
                Delete node
              </button>
            </div>
          ) : (
            <div className="inspector-empty">
              <strong>No node selected</strong>
              <p>Select a node on the canvas to configure, rename, or delete it.</p>
            </div>
          )}
        </aside>
      </main>

      {isRunModalOpen && (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="run-modal-title"
        >
          <div className="modal-card">
            <div className="modal-card__head">
              <h2 id="run-modal-title" className="modal-card__title">
                Run workflow
              </h2>
              <button
                type="button"
                className="icon-button"
                onClick={() => !isRunning && setIsRunModalOpen(false)}
                disabled={isRunning}
                aria-label="Close run dialog"
              >
                <X size={18} aria-hidden="true" />
              </button>
            </div>

            {activeWorkflowId === null || hasUnsavedChanges ? (
              <div className="modal-card__body">
                <div className="status-banner status-banner--warn">
                  Save your workflow before running so the backend executes your
                  latest nodes and configuration.
                </div>
                <div className="modal-card__actions">
                  <button
                    type="button"
                    className="btn"
                    onClick={() => setIsRunModalOpen(false)}
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => void handleSave()}
                    disabled={isSaving}
                  >
                    {isSaving ? "Saving..." : "Save workflow"}
                  </button>
                </div>
              </div>
            ) : (
              <div className="modal-card__body">
                <p className="modal-card__hint">
                  Executes <strong>{workflowName}</strong> synchronously on the
                  server. Optionally provide a JSON trigger payload.
                </p>

                {runModalError && (
                  <div className="status-banner status-banner--error" role="alert">
                    {runModalError}
                  </div>
                )}

                <label className="field-label" htmlFor="trigger-input-json">
                  Trigger input (JSON object)
                </label>
                <textarea
                  id="trigger-input-json"
                  className="textarea mono"
                  rows={5}
                  value={triggerInputText}
                  onChange={(event) => {
                    setTriggerInputText(event.target.value);
                    setTriggerInputError(null);
                  }}
                  disabled={isRunning}
                />
                {triggerInputError && (
                  <p className="field-error" role="alert">
                    {triggerInputError}
                  </p>
                )}

                <div className="modal-card__actions">
                  <button
                    type="button"
                    className="btn"
                    onClick={() => setIsRunModalOpen(false)}
                    disabled={isRunning}
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => void handleExecuteRun()}
                    disabled={isRunning}
                  >
                    {isRunning ? "Running..." : "Start run"}
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export default App;
