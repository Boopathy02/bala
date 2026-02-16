from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from services.navigation_brain import NavBrain, build_plan

_INTENT_KEYWORDS = {
    "add",
    "create",
    "new",
    "apply",
    "application",
    "signup",
    "register",
    "checkout",
}


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _is_intent_target(name: str) -> bool:
    tokens = _normalize(name).split()
    return any(token in _INTENT_KEYWORDS for token in tokens)


def generate_journeys(
    brain: NavBrain,
    start_screen_id: Optional[str],
) -> Dict[str, Any]:
    if not start_screen_id or start_screen_id not in brain.nodes:
        return {
            "start_screen_id": start_screen_id,
            "journeys": [],
            "count": 0,
        }

    journeys: List[Dict[str, Any]] = []
    for node_id, node in brain.nodes.items():
        if node_id == start_screen_id:
            continue
        name = node.get("name") or node_id
        if not _is_intent_target(name):
            continue
        plan = build_plan(brain, start_screen_id, node_id)
        if not plan:
            continue
        journeys.append(
            {
                "journey_id": f"{start_screen_id}->{node_id}",
                "target_id": node_id,
                "target_name": name,
                "steps": plan.get("steps") or [],
                "step_count": plan.get("step_count") or 0,
            }
        )

    return {
        "start_screen_id": start_screen_id,
        "journeys": journeys,
        "count": len(journeys),
    }
