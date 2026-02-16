from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional


@dataclass
class GraphEdge:
    edge_id: str
    source: str
    target: str
    action_type: str
    label: str
    user_confirmed: bool


@dataclass
class GraphNode:
    node_id: str
    name: str
    image_path: str


@dataclass
class GraphModel:
    nodes: Dict[str, GraphNode]
    edges: List[GraphEdge]
    start_node_id: Optional[str]

    def adjacency(self) -> Dict[str, List[GraphEdge]]:
        adj: Dict[str, List[GraphEdge]] = {node_id: [] for node_id in self.nodes.keys()}
        for edge in self.edges:
            adj.setdefault(edge.source, []).append(edge)
        return adj


def build_graph(payload: Dict[str, Any]) -> GraphModel:
    nodes: Dict[str, GraphNode] = {}
    for node in payload.get("nodes") or []:
        node_id = str(node.get("id") or "").strip()
        if not node_id:
            continue
        nodes[node_id] = GraphNode(
            node_id=node_id,
            name=str(node.get("name") or node_id),
            image_path=str(node.get("image_path") or ""),
        )

    edges: List[GraphEdge] = []
    for edge in payload.get("edges") or []:
        source = str(edge.get("from") or edge.get("source") or "").strip()
        target = str(edge.get("to") or edge.get("target") or "").strip()
        if not source or not target:
            continue
        edges.append(
            GraphEdge(
                edge_id=str(edge.get("id") or f"{source}->{target}"),
                source=source,
                target=target,
                action_type=str(edge.get("action_type") or "click"),
                label=str(edge.get("label") or ""),
                user_confirmed=bool(edge.get("user_confirmed")),
            )
        )

    start_node = payload.get("start_screen_id") or payload.get("start_node_id")
    start_node = str(start_node).strip() if start_node else None
    return GraphModel(nodes=nodes, edges=edges, start_node_id=start_node)


def reachable_nodes(graph: GraphModel) -> List[str]:
    if not graph.start_node_id or graph.start_node_id not in graph.nodes:
        return []
    adj = graph.adjacency()
    seen = set()
    queue = [graph.start_node_id]
    while queue:
        node_id = queue.pop(0)
        if node_id in seen:
            continue
        seen.add(node_id)
        for edge in adj.get(node_id, []):
            if edge.target not in seen:
                queue.append(edge.target)
    return list(seen)


def unreachable_nodes(graph: GraphModel) -> List[str]:
    reachable = set(reachable_nodes(graph))
    return [node_id for node_id in graph.nodes.keys() if node_id not in reachable]


def dead_ends(graph: GraphModel) -> List[str]:
    if not graph.start_node_id:
        return []
    reachable = set(reachable_nodes(graph))
    adj = graph.adjacency()
    return [node_id for node_id in reachable if not adj.get(node_id)]


def shortest_paths(graph: GraphModel) -> Dict[str, List[str]]:
    if not graph.start_node_id or graph.start_node_id not in graph.nodes:
        return {}
    adj = graph.adjacency()
    prev: Dict[str, Optional[str]] = {graph.start_node_id: None}
    queue = [graph.start_node_id]
    while queue:
        node_id = queue.pop(0)
        for edge in adj.get(node_id, []):
            if edge.target not in prev:
                prev[edge.target] = node_id
                queue.append(edge.target)

    paths: Dict[str, List[str]] = {}
    for node_id in prev:
        path = []
        current = node_id
        while current is not None:
            path.append(current)
            current = prev.get(current)
        paths[node_id] = list(reversed(path))
    return paths


def enumerate_paths(
    graph: GraphModel,
    max_depth: int = 20,
    max_paths: int = 200,
) -> List[List[GraphEdge]]:
    if not graph.start_node_id or graph.start_node_id not in graph.nodes:
        return []
    adj = graph.adjacency()
    paths: List[List[GraphEdge]] = []

    def _dfs(node_id: str, path_edges: List[GraphEdge], visited: set[str]) -> None:
        if len(paths) >= max_paths:
            return
        if len(path_edges) >= max_depth or not adj.get(node_id):
            paths.append(list(path_edges))
            return
        for edge in adj.get(node_id, []):
            if edge.target in visited:
                continue
            visited.add(edge.target)
            path_edges.append(edge)
            _dfs(edge.target, path_edges, visited)
            path_edges.pop()
            visited.remove(edge.target)

    _dfs(graph.start_node_id, [], {graph.start_node_id})
    return paths


def detect_cycles(graph: GraphModel, max_cycles: int = 20) -> List[List[str]]:
    adj = graph.adjacency()
    cycles: List[List[str]] = []
    visited: set[str] = set()
    stack: List[str] = []
    on_stack: set[str] = set()

    def _visit(node_id: str):
        if len(cycles) >= max_cycles:
            return
        visited.add(node_id)
        on_stack.add(node_id)
        stack.append(node_id)
        for edge in adj.get(node_id, []):
            if edge.target not in visited:
                _visit(edge.target)
            elif edge.target in on_stack:
                idx = stack.index(edge.target)
                cycle = stack[idx:] + [edge.target]
                if cycle not in cycles:
                    cycles.append(cycle)
            if len(cycles) >= max_cycles:
                break
        stack.pop()
        on_stack.remove(node_id)

    for node_id in graph.nodes.keys():
        if node_id not in visited:
            _visit(node_id)
        if len(cycles) >= max_cycles:
            break

    return cycles


def affected_paths(
    graph: GraphModel,
    node_ids: Optional[Iterable[str]] = None,
    edge_ids: Optional[Iterable[str]] = None,
    max_depth: int = 20,
    max_paths: int = 200,
) -> List[List[GraphEdge]]:
    node_set = {str(n) for n in (node_ids or []) if str(n).strip()}
    edge_set = {str(e) for e in (edge_ids or []) if str(e).strip()}
    if not node_set and not edge_set:
        return []
    paths = enumerate_paths(graph, max_depth=max_depth, max_paths=max_paths)
    affected: List[List[GraphEdge]] = []
    for path in paths:
        if edge_set and any(edge.edge_id in edge_set for edge in path):
            affected.append(path)
            continue
        if node_set and any(edge.source in node_set or edge.target in node_set for edge in path):
            affected.append(path)
    return affected
