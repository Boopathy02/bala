from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class NavEdge:
    edge_id: str
    source: str
    target: str
    action_type: str
    label: str
    user_confirmed: bool


@dataclass
class NavBrain:
    nodes: Dict[str, Dict[str, Any]]
    edges: List[NavEdge]

    def adjacency(self) -> Dict[str, List[NavEdge]]:
        adj: Dict[str, List[NavEdge]] = {node_id: [] for node_id in self.nodes.keys()}
        for edge in self.edges:
            adj.setdefault(edge.source, []).append(edge)
        return adj


def build_navigation_brain(graph_payload: Dict[str, Any]) -> NavBrain:
    nodes = {}
    for node in graph_payload.get("nodes") or []:
        node_id = str(node.get("id") or "").strip()
        if not node_id:
            continue
        nodes[node_id] = {
            "id": node_id,
            "name": str(node.get("name") or node_id),
            "image_path": str(node.get("image_path") or ""),
        }

    edges: List[NavEdge] = []
    for edge in graph_payload.get("edges") or []:
        source = str(edge.get("from") or edge.get("source") or "").strip()
        target = str(edge.get("to") or edge.get("target") or "").strip()
        if not source or not target:
            continue
        edges.append(
            NavEdge(
                edge_id=str(edge.get("id") or f"{source}->{target}"),
                source=source,
                target=target,
                action_type=str(edge.get("action_type") or "click"),
                label=str(edge.get("label") or ""),
                user_confirmed=bool(edge.get("user_confirmed")),
            )
        )

    return NavBrain(nodes=nodes, edges=edges)


def _edge_cost(edge: NavEdge) -> Tuple[int, int]:
    # Prefer user-confirmed edges; then shorter path length.
    return (0 if edge.user_confirmed else 1, 1)


def find_path(
    brain: NavBrain,
    start_id: str,
    end_id: str,
) -> Optional[List[NavEdge]]:
    if start_id not in brain.nodes or end_id not in brain.nodes:
        return None

    adj = brain.adjacency()
    # Dijkstra with tuple cost (unconfirmed_count, path_len)
    import heapq

    heap: List[Tuple[Tuple[int, int], str]] = []
    heapq.heappush(heap, ((0, 0), start_id))
    best_cost: Dict[str, Tuple[int, int]] = {start_id: (0, 0)}
    prev: Dict[str, Tuple[str, NavEdge]] = {}

    while heap:
        cost, node_id = heapq.heappop(heap)
        if node_id == end_id:
            break
        if cost != best_cost.get(node_id):
            continue
        for edge in adj.get(node_id, []):
            edge_cost = _edge_cost(edge)
            next_cost = (cost[0] + edge_cost[0], cost[1] + edge_cost[1])
            if edge.target not in best_cost or next_cost < best_cost[edge.target]:
                best_cost[edge.target] = next_cost
                prev[edge.target] = (node_id, edge)
                heapq.heappush(heap, (next_cost, edge.target))

    if end_id not in prev and start_id != end_id:
        return None

    path_edges: List[NavEdge] = []
    current = end_id
    while current != start_id:
        step = prev.get(current)
        if not step:
            break
        _, edge = step
        path_edges.append(edge)
        current = edge.source
    path_edges.reverse()
    return path_edges


def build_plan(
    brain: NavBrain,
    start_id: str,
    end_id: str,
) -> Optional[Dict[str, Any]]:
    path = find_path(brain, start_id, end_id)
    if path is None:
        return None

    steps = []
    for edge in path:
        steps.append(
            {
                "from": edge.source,
                "to": edge.target,
                "action_type": edge.action_type,
                "label": edge.label,
                "user_confirmed": edge.user_confirmed,
                "from_name": brain.nodes.get(edge.source, {}).get("name"),
                "to_name": brain.nodes.get(edge.target, {}).get("name"),
            }
        )

    return {
        "start_id": start_id,
        "end_id": end_id,
        "steps": steps,
        "step_count": len(steps),
    }


def build_cached_brain(graph_payload: Dict[str, Any]) -> Dict[str, Any]:
    brain = build_navigation_brain(graph_payload)
    adjacency: Dict[str, List[str]] = {}
    for edge in brain.edges:
        adjacency.setdefault(edge.source, []).append(edge.target)

    start_id = graph_payload.get("start_screen_id")
    leaf_nodes = [node_id for node_id, outs in adjacency.items() if not outs]
    entry_nodes = [start_id] if start_id else []

    paths: Dict[str, List[Dict[str, Any]]] = {}
    if start_id:
        for target_id in brain.nodes.keys():
            if target_id == start_id:
                continue
            plan = build_plan(brain, start_id, target_id)
            if plan:
                paths[target_id] = plan.get("steps") or []

    return {
        "project_id": graph_payload.get("project_id"),
        "version": graph_payload.get("version"),
        "start_screen_id": start_id,
        "nodes": list(brain.nodes.values()),
        "edges": [
            {
                "id": edge.edge_id,
                "from": edge.source,
                "to": edge.target,
                "action_type": edge.action_type,
                "label": edge.label,
                "user_confirmed": edge.user_confirmed,
            }
            for edge in brain.edges
        ],
        "adjacency": adjacency,
        "entry_nodes": entry_nodes,
        "leaf_nodes": leaf_nodes,
        "paths_from_start": paths,
    }
