"""Small, expiring transition graph for ranking *current* capabilities.

This module is independent of mobile devices. Vertices and edges are opaque
identifiers supplied by an adapter. A graph prediction never proves success
or supplies a tool argument. Keep no page objects, content or coordinates.
"""

from __future__ import annotations

import time
from collections import OrderedDict, deque
from dataclasses import dataclass


@dataclass(frozen=True)
class Transition:
    target: str
    features: frozenset[str]
    at: float


class Graph:
    """One execution owner's working set. Callers serialize mutations."""

    def __init__(self, *, ttl=600, limit=96, clock=time.monotonic):
        self.clock = clock
        self.limit = limit
        self.ttl = ttl
        self.edges = OrderedDict()

    def expire(self):
        now = self.clock()
        for k, edge in list(self.edges.items()):
            if not 0 <= now - edge.at < self.ttl:
                del self.edges[k]

    def clear(self):
        self.edges.clear()

    def record(self, origin, action, target, features):
        if not origin or not action or not target or target == origin:
            return
        # Keep only the latest corroborated view, never the union of sightings
        # from two distinct visits. Co-occurrence has to be observed.
        self.expire()
        key = (origin, action)
        self.edges[key] = Transition(target, frozenset(sorted(features)[:64]), self.clock())
        self.edges.move_to_end(key)
        while len(self.edges) > self.limit:
            self.edges.popitem(last=False)

    def contradicts(self, origin, action, target, observed, probed):
        """A prior route changed, or a specifically rechecked feature disappeared."""
        self.expire()
        edge = self.edges.get((origin, action))
        if not edge:
            return False
        if edge.target == target and not ((edge.features & set(probed)) - set(observed)):
            return False
        del self.edges[origin, action]
        return True

    def first(self, origin, allowed, required, *, depth=4):
        """Only a unique, currently offered first hop on shortest supported paths."""
        if not required or not allowed or depth < 1:
            return None
        self.expire()
        outgoing = {}
        for (src, act), entry in self.edges.items():
            outgoing.setdefault(src, []).append((act, entry))
        # Distinct first-hop labels must survive a merge so ties cannot create
        # arbitrary clicks. Each (root action, destination) is expanded once.
        queue = deque([(origin, None, 0)])
        seen = set()
        best = set()
        bound = depth
        while queue:
            node, first, distance = queue.popleft()
            if distance >= bound:
                continue
            for action, edge in outgoing.get(node, ()):
                if first is None and action not in allowed:
                    continue
                prefix = first or action
                if edge.target == origin:
                    continue
                if set(required) <= edge.features:
                    bound = distance + 1
                    best.add(prefix)
                marker = (prefix, edge.target)
                if marker not in seen:
                    seen.add(marker)
                    queue.append((edge.target, prefix, distance + 1))
        return next(iter(best)) if len(best) == 1 else None
