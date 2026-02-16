import { useCallback, useEffect, useMemo, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import {
  ReactFlow,
  addEdge,
  Background,
  Controls,
  Handle,
  MiniMap,
  Position,
  useEdgesState,
  useNodesState,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { toast } from "react-toastify";
import API_BASE_URL from "../config";
import styles from "../css/KnowledgeGraph.module.css";

const ACTION_TYPES = ["click", "type", "select", "hover", "submit", "navigate", "custom"];

const ScreenNode = ({ data }) => {
  return (
    <div className={styles.screenNode}>
      <Handle type="target" position={Position.Left} className={styles.handle} />
      <Handle type="source" position={Position.Right} className={styles.handle} />
      <div className={styles.screenThumb}>
        {data.imageUrl ? (
          <img src={data.imageUrl} alt={data.label} />
        ) : (
          <div className={styles.screenThumbFallback}>No image</div>
        )}
      </div>
      <div className={styles.screenLabel}>{data.label}</div>
    </div>
  );
};

const nodeTypes = { screenNode: ScreenNode };

const _normalizeTokens = (value) => {
  const base = String(value || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
  if (!base) return [];
  const raw = base.split(/\s+/).filter(Boolean);
  const expanded = new Set();
  raw.forEach((t) => {
    expanded.add(t);
    if (t.endsWith("s") && t.length > 3) {
      expanded.add(t.slice(0, -1));
    }
  });
  return Array.from(expanded);
};

const _charTrigrams = (value) => {
  const cleaned = String(value || "").toLowerCase().replace(/[^a-z0-9]+/g, "");
  const grams = new Set();
  if (cleaned.length <= 3) {
    if (cleaned) grams.add(cleaned);
    return grams;
  }
  for (let i = 0; i < cleaned.length - 2; i += 1) {
    grams.add(cleaned.slice(i, i + 3));
  }
  return grams;
};

const _jaccard = (a, b) => {
  if (!a.size && !b.size) return 0;
  let intersect = 0;
  a.forEach((item) => {
    if (b.has(item)) intersect += 1;
  });
  const union = a.size + b.size - intersect;
  return union ? intersect / union : 0;
};

const _inferEdgesFromNames = (nodeList) => {
  if (!nodeList.length) return [];

  const nodeMeta = nodeList.map((node) => {
    const label = node.data?.label || node.id;
    return {
      id: node.id,
      name: label,
      tokens: _normalizeTokens(label),
      grams: _charTrigrams(label),
      length: String(label).length,
    };
  });

  const VERB_HINTS = new Set([
    "add",
    "new",
    "create",
    "edit",
    "update",
    "view",
    "open",
    "apply",
    "submit",
    "setup",
    "configure",
    "config",
    "manage",
    "details",
    "detail",
    "form",
    "application",
  ]);

  const ROOT_HINTS = new Set(["dashboard", "home", "main", "overview", "start", "landing"]);

  const similarity = (a, b) => {
    if (!a || !b) return 0;
    const tokenOverlap = a.tokens.filter((t) => b.tokens.includes(t)).length;
    const tokenScore = tokenOverlap ? tokenOverlap / Math.max(a.tokens.length, b.tokens.length) : 0;
    const gramScore = _jaccard(a.grams, b.grams);
    return tokenScore * 0.7 + gramScore * 0.3;
  };

  const hasVerbHint = (meta) => {
    if (!meta.tokens.length) return false;
    const first = meta.tokens[0];
    if (VERB_HINTS.has(first)) return true;
    return meta.tokens.some((t) => VERB_HINTS.has(t));
  };

  const isRootHint = (meta) => meta.tokens.some((t) => ROOT_HINTS.has(t));

  const centrality = new Map();
  nodeMeta.forEach((a) => {
    let score = 0;
    nodeMeta.forEach((b) => {
      if (a.id === b.id) return;
      score += similarity(a, b);
    });
    centrality.set(a.id, score);
  });

  const threshold = 0.28;
  const edges = [];
  const parentMap = new Map();

  const overlapScore = (a, b) => {
    const overlap = a.tokens.filter((t) => b.tokens.includes(t)).length;
    if (!overlap) return 0;
    return overlap / Math.max(a.tokens.length, b.tokens.length);
  };

  const detailNodes = [];
  nodeMeta.forEach((child) => {
    let bestParent = null;
    let bestScore = 0;
    nodeMeta.forEach((candidate) => {
      if (candidate.id === child.id) return;
      const overlap = overlapScore(candidate, child);
      const sim = similarity(candidate, child);
      const score = overlap * 0.6 + sim * 0.4;
      if (score > bestScore) {
        bestScore = score;
        bestParent = candidate;
      }
    });

    const verbHint = hasVerbHint(child);
    const isLonger = child.tokens.length > (bestParent?.tokens.length || 0);
    if (bestParent && bestScore >= 0.25 && (verbHint || isLonger)) {
      detailNodes.push(child);
      parentMap.set(child.id, bestParent.id);
      edges.push({
        id: `auto_${bestParent.id}_${child.id}`,
        source: bestParent.id,
        target: child.id,
        label: "",
        data: { action_type: "click", label: "", user_confirmed: false },
        type: "bezier",
      });
    }
  });

  const detailSet = new Set(detailNodes.map((n) => n.id));
  const categoryNodes = nodeMeta.filter((n) => !detailSet.has(n.id));

  // Root selection from remaining categories
  const rootCandidates = categoryNodes.length ? categoryNodes : nodeMeta;
  rootCandidates.forEach((node) => {
    const hintScore = isRootHint(node) ? 1 : 0;
    const score = (centrality.get(node.id) || 0) + hintScore * 2;
    node.__rootScore = score;
  });
  const rootId =
    rootCandidates
      .slice()
      .sort((a, b) => (b.__rootScore || 0) - (a.__rootScore || 0))[0]?.id ||
    nodeMeta[0].id;

  // Connect root to top-level categories (excluding root itself)
  categoryNodes
    .filter((cat) => cat.id !== rootId)
    .forEach((cat) => {
      edges.push({
        id: `auto_${rootId}_${cat.id}`,
        source: rootId,
        target: cat.id,
        label: "",
        data: { action_type: "click", label: "", user_confirmed: false },
        type: "bezier",
      });
    });

  // If any detail node has no parent, attach to closest category/root
  nodeMeta.forEach((detail) => {
    if (!detailSet.has(detail.id) || parentMap.has(detail.id)) return;
    edges.push({
      id: `auto_${rootId}_${detail.id}`,
      source: rootId,
      target: detail.id,
      label: "",
      data: { action_type: "click", label: "", user_confirmed: false },
      type: "bezier",
    });
  });

  return edges;
};

const _autoLayout = (nodes, edges) => {
  if (!nodes.length) return nodes;
  const children = new Map();
  const parents = new Map();
  const indeg = new Map();
  nodes.forEach((n) => {
    children.set(n.id, []);
    parents.set(n.id, []);
    indeg.set(n.id, 0);
  });
  edges.forEach((e) => {
    if (children.has(e.source)) {
      children.get(e.source).push(e.target);
    }
    if (parents.has(e.target)) {
      parents.get(e.target).push(e.source);
    }
    if (indeg.has(e.target)) {
      indeg.set(e.target, (indeg.get(e.target) || 0) + 1);
    }
  });

  const roots = nodes.filter((n) => (indeg.get(n.id) || 0) === 0).map((n) => n.id);
  const rootId = roots[0] || nodes[0].id;
  const rootChildren = children.get(rootId) || [];

  // Layout: root (col 0), categories (col 1), details (col 2)
  const spacingX = 300;
  const spacingY = 230;
  const rootX = 80;
  const col1X = rootX + spacingX;
  const col2X = col1X + spacingX;

  const positions = new Map();
  if (rootChildren.length === 0) {
    nodes.forEach((node, idx) => {
      positions.set(node.id, { x: rootX, y: 120 + idx * spacingY });
    });
  } else {
    rootChildren.forEach((childId, idx) => {
      positions.set(childId, { x: col1X, y: 120 + idx * spacingY });
      const detailIds = children.get(childId) || [];
      detailIds.forEach((detailId, dIdx) => {
        positions.set(detailId, { x: col2X, y: 120 + idx * spacingY + dIdx * 180 });
      });
    });

    // Root centered between first and last category rows
    const minY = Math.min(...rootChildren.map((id) => positions.get(id).y));
    const maxY = Math.max(...rootChildren.map((id) => positions.get(id).y));
    const rootY = minY + (maxY - minY) / 2;
    positions.set(rootId, { x: rootX, y: rootY });
  }

  // Any remaining nodes (disconnected) fall below
  let spillIdx = 0;
  nodes.forEach((node) => {
    if (!positions.has(node.id)) {
      positions.set(node.id, { x: col1X, y: 120 + (rootChildren.length + spillIdx) * spacingY });
      spillIdx += 1;
    }
  });

  return nodes.map((node) => ({
    ...node,
    position: positions.get(node.id) || node.position || { x: rootX, y: 120 },
  }));
};

const KnowledgeGraph = () => {
  const navigate = useNavigate();
  const location = useLocation();
  const projectId = location.state?.projectId || localStorage.getItem("projectId");
  const projectName = location.state?.projectName || localStorage.getItem("activeProjectName");

  const [screens, setScreens] = useState([]);
  const [activeGraph, setActiveGraph] = useState(null);
  const [startScreenId, setStartScreenId] = useState("");
  const [selectedEdgeId, setSelectedEdgeId] = useState(null);
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(true);

  const [nodes, setNodes, onNodesChange] = useNodesState([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState([]);

  const headers = useMemo(() => {
    const token = localStorage.getItem("token");
    return token ? { Authorization: `Bearer ${token}` } : {};
  }, []);

  const screenMap = useMemo(() => {
    const map = new Map();
    screens.forEach((screen) => {
      map.set(screen.screen_id, screen);
    });
    return map;
  }, [screens]);

  const buildImageUrl = useCallback(
    (screenId) => {
      if (!screenId) return "";
      const base = API_BASE_URL.endsWith("/") ? API_BASE_URL.slice(0, -1) : API_BASE_URL;
      const query = projectId ? `?project_id=${projectId}` : "";
      return `${base}/graphs/screens/${screenId}/image${query}`;
    },
    [projectId]
  );

  const bootstrapGraph = useCallback(
    (screenRecords, graph) => {
      const nextNodes = [];
      const usedIds = new Set();
      const existingNodes = Array.isArray(graph?.nodes) ? graph.nodes : [];

      existingNodes.forEach((node, idx) => {
        const screenId = node.id;
        const screen = screenRecords.find((item) => item.screen_id === screenId);
        if (!screenId) return;
        usedIds.add(screenId);
        nextNodes.push({
          id: screenId,
          type: "screenNode",
          position: node.position || { x: node.x ?? 0, y: node.y ?? idx * 140 },
          data: {
            label: screen?.name || node.name || screenId,
            imageUrl: buildImageUrl(screenId),
            relativePath: screen?.relative_path || node.image_path,
          },
        });
      });

      const spacingX = 260;
      const spacingY = 180;
      screenRecords.forEach((screen, idx) => {
        if (usedIds.has(screen.screen_id)) return;
        nextNodes.push({
          id: screen.screen_id,
          type: "screenNode",
          position: { x: (idx % 4) * spacingX, y: Math.floor(idx / 4) * spacingY },
          data: {
            label: screen.name || screen.screen_id,
            imageUrl: buildImageUrl(screen.screen_id),
            relativePath: screen.relative_path,
          },
        });
      });

      let nextEdges = (graph?.edges || []).map((edge, idx) => ({
        id: edge.id || `edge_${idx}`,
        source: edge.from,
        target: edge.to,
        label: edge.label || "",
        data: {
          action_type: edge.action_type || "click",
          label: edge.label || "",
          user_confirmed: Boolean(edge.user_confirmed),
        },
        type: "bezier",
      }));

      const autoGeneratedEdges = !nextEdges.length;
      if (autoGeneratedEdges) {
        nextEdges = _inferEdgesFromNames(nextNodes);
      }

      const finalNodes = autoGeneratedEdges ? _autoLayout(nextNodes, nextEdges) : nextNodes;
      setNodes(finalNodes);
      setEdges(nextEdges);
      const fallbackStart = graph?.start_screen_id || (nextNodes[0] ? nextNodes[0].id : "");
      setStartScreenId(fallbackStart);
    },
    [buildImageUrl, setNodes, setEdges]
  );

  useEffect(() => {
    const load = async () => {
      if (!projectId) {
        toast.error("No active project selected.");
        return;
      }
      setLoading(true);
      try {
        const screenQuery = projectId ? `?project_id=${projectId}` : "";
        const screenRes = await fetch(`${API_BASE_URL}/graphs/screens${screenQuery}`, { headers });
        const screenData = await screenRes.json();
        const screenRecords = Array.isArray(screenData?.screens) ? screenData.screens : [];
        setScreens(screenRecords);

        const activeRes = await fetch(`${API_BASE_URL}/graphs/active${screenQuery}`, { headers });
        const activeData = await activeRes.json();
        setActiveGraph(activeData?.graph || null);
        bootstrapGraph(screenRecords, activeData?.graph || null);
      } catch (err) {
        toast.error(err.message || "Failed to load knowledge graph data");
      } finally {
        setLoading(false);
      }
    };

    load();
  }, [projectId, headers, bootstrapGraph]);

  const onConnect = useCallback(
    (connection) => {
      const newEdge = {
        ...connection,
        label: "",
        data: { action_type: "click", label: "", user_confirmed: false },
        type: "bezier",
      };
      setEdges((eds) => addEdge(newEdge, eds));
    },
    [setEdges]
  );

  const onEdgeClick = useCallback((_, edge) => {
    setSelectedEdgeId(edge.id);
  }, []);

  const selectedEdge = useMemo(
    () => edges.find((edge) => edge.id === selectedEdgeId) || null,
    [edges, selectedEdgeId]
  );

  const updateSelectedEdge = (patch) => {
    if (!selectedEdge) return;
    setEdges((eds) =>
      eds.map((edge) => {
        if (edge.id !== selectedEdge.id) return edge;
        const nextData = { ...(edge.data || {}), ...(patch.data || {}) };
        return {
          ...edge,
          label: patch.label ?? edge.label,
          data: nextData,
        };
      })
    );
  };

  const deleteSelectedEdge = () => {
    if (!selectedEdge) return;
    setEdges((eds) => eds.filter((edge) => edge.id !== selectedEdge.id));
    setSelectedEdgeId(null);
  };

  const handleSave = async () => {
    if (!projectId) {
      toast.error("No active project selected.");
      return;
    }
    if (!startScreenId) {
      toast.error("Please select a start screen.");
      return;
    }
    setSaving(true);
    try {
      const payload = {
        start_screen_id: startScreenId,
        nodes: nodes.map((node) => ({
          id: node.id,
          name: node.data?.label || node.id,
          image_path: node.data?.relativePath || "",
          position: node.position,
        })),
        edges: edges.map((edge) => ({
          id: edge.id,
          from: edge.source,
          to: edge.target,
          action_type: edge.data?.action_type || "click",
          label: edge.data?.label || edge.label || "",
          user_confirmed: Boolean(edge.data?.user_confirmed),
        })),
      };
      const response = await fetch(`${API_BASE_URL}/graphs?project_id=${projectId}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...headers },
        body: JSON.stringify(payload),
      });
      if (!response.ok) {
        const detail = await response.text();
        throw new Error(detail || "Failed to save graph");
      }
      toast.success("Knowledge graph saved.");
    } catch (err) {
      toast.error(err.message || "Failed to save graph.");
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return <div className={styles.loading}>Loading knowledge graph…</div>;
  }

  return (
    <div className={styles.graphPage}>
      <div className={styles.header}>
        <div>
          <h2>Knowledge Graph Editor</h2>
          <p>{projectName ? `Project: ${projectName}` : "Define your screen flow"}</p>
        </div>
        <div className={styles.headerActions}>
          <label>
            Start Screen
            <select value={startScreenId} onChange={(e) => setStartScreenId(e.target.value)}>
              <option value="">Select start screen</option>
              {screens.map((screen) => (
                <option key={screen.screen_id} value={screen.screen_id}>
                  {screen.name || screen.screen_id}
                </option>
              ))}
            </select>
          </label>
          <button type="button" onClick={handleSave} disabled={saving}>
            {saving ? "Saving..." : "Save Graph"}
          </button>
        </div>
      </div>

      <div className={styles.body}>
        <div className={styles.canvas}>
          <ReactFlow
            nodes={nodes}
            edges={edges}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            onEdgeClick={onEdgeClick}
            nodeTypes={nodeTypes}
            defaultEdgeOptions={{ type: "bezier" }}
            fitView
          >
            <Background />
            <MiniMap />
            <Controls />
          </ReactFlow>
        </div>

        <div className={styles.sidePanel}>
          <div className={styles.panelSection}>
            <h4>Edge Metadata</h4>
            {selectedEdge ? (
              <>
                <label>
                  Action Type
                  <select
                    value={selectedEdge.data?.action_type || "click"}
                    onChange={(e) => updateSelectedEdge({ data: { action_type: e.target.value } })}
                  >
                    {ACTION_TYPES.map((action) => (
                      <option key={action} value={action}>
                        {action}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Label
                  <input
                    type="text"
                    value={selectedEdge.data?.label || ""}
                    onChange={(e) => updateSelectedEdge({ label: e.target.value, data: { label: e.target.value } })}
                    placeholder="e.g. click Login"
                  />
                </label>
                <label className={styles.checkboxRow}>
                  <input
                    type="checkbox"
                    checked={Boolean(selectedEdge.data?.user_confirmed)}
                    onChange={(e) => updateSelectedEdge({ data: { user_confirmed: e.target.checked } })}
                  />
                  User Confirmed
                </label>
                <button type="button" className={styles.panelButton} onClick={deleteSelectedEdge}>
                  Delete Connection
                </button>
              </>
            ) : (
              <p>Select an edge to edit metadata.</p>
            )}
          </div>
          <div className={styles.panelSection}>
            <h4>Hints</h4>
            <p>Drag screens, connect nodes, and set action metadata. Only user-confirmed edges become the flow source of truth.</p>
          </div>
          <button type="button" className={styles.panelButton} onClick={() => navigate("/input/upload")}>
            Back to Uploads
          </button>
        </div>
      </div>
    </div>
  );
};

export default KnowledgeGraph;
