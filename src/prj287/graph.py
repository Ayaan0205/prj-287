"""Time-expanded railway graph and directed physical routing."""

from __future__ import annotations

import heapq
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from prj287.models import OperationKind, RailwayInstance, Section, Station


@dataclass(frozen=True)
class DirectedEdge:
    section_id: str
    from_station: str
    to_station: str
    travel_hours: int
    distance_km: float


@dataclass(frozen=True)
class TimeExpandedArc:
    kind: OperationKind
    from_station: str
    to_station: str
    start_hour: int
    end_hour: int


class TimeExpandedGraph:
    """Directed railway network + time-expanded location/time nodes and valid arcs."""

    def __init__(self, instance: RailwayInstance) -> None:
        self.instance = instance
        self.stations: Dict[str, Station] = {s.station_id: s for s in instance.stations}
        self.adj: Dict[str, List[DirectedEdge]] = {s.station_id: [] for s in instance.stations}
        self.edge_lookup: Dict[Tuple[str, str], DirectedEdge] = {}

        for sec in instance.sections:
            self._add_directed_edge(sec, sec.from_station, sec.to_station)
            if sec.bidirectional:
                self._add_directed_edge(sec, sec.to_station, sec.from_station)

        self.time_points: List[int] = list(
            range(0, instance.horizon_hours + 1, instance.time_bucket_hours)
        )
        self.nodes: List[Tuple[str, int]] = [
            (sid, t) for sid in self.stations for t in self.time_points
        ]
        self.arcs: List[TimeExpandedArc] = self._build_time_expanded_arcs()
        self._shortest_paths: Dict[Tuple[str, str], Tuple[int, List[DirectedEdge]]] = {}
        self._precompute_all_pairs_shortest_paths()

    def _add_directed_edge(self, sec: Section, u: str, v: str) -> None:
        if u not in self.stations or v not in self.stations:
            raise ValueError(f"Section {sec.section_id} references unknown station ({u} -> {v})")
        if sec.travel_hours <= 0 or sec.travel_hours % self.instance.time_bucket_hours != 0:
            raise ValueError(
                f"Section {sec.section_id} travel_hours={sec.travel_hours} must be a positive "
                f"multiple of time_bucket_hours={self.instance.time_bucket_hours}"
            )
        edge = DirectedEdge(
            section_id=sec.section_id,
            from_station=u,
            to_station=v,
            travel_hours=sec.travel_hours,
            distance_km=sec.distance_km,
        )
        # Keep fastest directed section if parallel edges exist
        existing = self.edge_lookup.get((u, v))
        if existing is None or edge.travel_hours < existing.travel_hours:
            self.edge_lookup[(u, v)] = edge
        self.adj[u].append(edge)

    def _build_time_expanded_arcs(self) -> List[TimeExpandedArc]:
        arcs: List[TimeExpandedArc] = []
        dt = self.instance.time_bucket_hours
        H = self.instance.horizon_hours
        for sid in self.stations:
            for t in self.time_points:
                if t + dt <= H:
                    arcs.append(TimeExpandedArc(OperationKind.WAIT, sid, sid, t, t + dt))
                if t + self.instance.load_hours <= H:
                    arcs.append(
                        TimeExpandedArc(
                            OperationKind.LOAD, sid, sid, t, t + self.instance.load_hours
                        )
                    )
                if t + self.instance.unload_hours <= H:
                    arcs.append(
                        TimeExpandedArc(
                            OperationKind.UNLOAD, sid, sid, t, t + self.instance.unload_hours
                        )
                    )
                for edge in self.adj[sid]:
                    if t + edge.travel_hours <= H:
                        arcs.append(
                            TimeExpandedArc(
                                OperationKind.EMPTY_MOVE,
                                edge.from_station,
                                edge.to_station,
                                t,
                                t + edge.travel_hours,
                            )
                        )
                        arcs.append(
                            TimeExpandedArc(
                                OperationKind.LOADED_MOVE,
                                edge.from_station,
                                edge.to_station,
                                t,
                                t + edge.travel_hours,
                            )
                        )
        return arcs

    def _precompute_all_pairs_shortest_paths(self) -> None:
        for src in self.stations:
            dist: Dict[str, int] = {src: 0}
            prev: Dict[str, Tuple[str, DirectedEdge]] = {}
            pq: List[Tuple[int, str]] = [(0, src)]
            while pq:
                d_u, u = heapq.heappop(pq)
                if d_u > dist.get(u, 10**9):
                    continue
                for edge in self.adj[u]:
                    v = edge.to_station
                    nd = d_u + edge.travel_hours
                    if nd < dist.get(v, 10**9):
                        dist[v] = nd
                        prev[v] = (u, edge)
                        heapq.heappush(pq, (nd, v))
            for dst, total_h in dist.items():
                path: List[DirectedEdge] = []
                cur = dst
                while cur != src:
                    p_u, edge = prev[cur]
                    path.append(edge)
                    cur = p_u
                path.reverse()
                self._shortest_paths[(src, dst)] = (total_h, path)

    def has_directed_edge(self, u: str, v: str) -> bool:
        return (u, v) in self.edge_lookup

    def get_directed_edge(self, u: str, v: str) -> Optional[DirectedEdge]:
        return self.edge_lookup.get((u, v))

    def shortest_travel_hours(self, src: str, dst: str) -> Optional[int]:
        res = self._shortest_paths.get((src, dst))
        return None if res is None else res[0]

    def shortest_path_edges(self, src: str, dst: str) -> Optional[List[DirectedEdge]]:
        res = self._shortest_paths.get((src, dst))
        return None if res is None else list(res[1])

    def is_strongly_connected(self) -> bool:
        n = len(self.stations)
        return len(self._shortest_paths) == n * n
