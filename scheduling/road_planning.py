from PyQt5.QtCore import QPointF
from PyQt5.QtGui import QColor, QPolygonF
from typing import List, Dict, Tuple, Optional, Protocol
from pathlib import Path
import json
import math
import heapq
import farm_inputs.farm_resources_config as farm_resources_config


class FieldPolygon(Protocol):
    points: List[QPointF]


class WarehousePoint:
    def __init__(self, point: QPointF, name: str = "Warehouse"):
        self.point = point
        self.name = name
        self.color = QColor(255, 100, 100, 150)

    def to_dict(self) -> Dict:
        return {
            'point': (self.point.x(), self.point.y()),
            'name': self.name,
            'color': self.color.name()
        }

    @staticmethod
    def from_dict(data: Dict) -> 'WarehousePoint':
        point = QPointF(data['point'][0], data['point'][1])
        warehouse = WarehousePoint(point, data.get('name', 'Warehouse'))
        if 'color' in data:
            warehouse.color = QColor(data['color'])
        return warehouse

class RoadPolyline:
    def __init__(self, points: List[QPointF], name: str = "Road"):
        self.points = points
        self.name = name
        self.color = QColor(100, 100, 255, 180)
        self.width = 4

    def to_dict(self) -> Dict:
        return {
            'points': [(p.x(), p.y()) for p in self.points],
            'name': self.name,
            'color': self.color.name(),
            'width': self.width
        }

    @staticmethod
    def from_dict(data: Dict) -> 'RoadPolyline':
        points = [QPointF(x, y) for x, y in data['points']]
        road = RoadPolyline(points, data.get('name', 'Road'))
        if 'color' in data:
            road.color = QColor(data['color'])
        if 'width' in data:
            road.width = data['width']
        return road

class RoadNetwork:
    def __init__(self):
        self.segments: List[RoadPolyline] = []
        self.merge_threshold = 10.0

    def add_segment(self, segment: RoadPolyline):
        self.segments.append(segment)

    def get_all_points(self) -> List[QPointF]:
        unique_points = []
        for segment in self.segments:
            for point in segment.points:
                nearby_point = self._get_nearby_point(unique_points, point)
                if nearby_point is None:
                    unique_points.append(point)

        return unique_points

    def _has_nearby_point(self, points: List[QPointF], target: QPointF) -> bool:
        for p in points:
            if self._distance(p, target) < self.merge_threshold:
                return True
        return False

    def _get_nearby_point(self, points: List[QPointF], target: QPointF) -> Optional[QPointF]:
        for p in points:
            if self._distance(p, target) < self.merge_threshold:
                return p
        return None

    def _distance(self, p1: QPointF, p2: QPointF) -> float:
        dx = p1.x() - p2.x()
        dy = p1.y() - p2.y()
        return math.sqrt(dx * dx + dy * dy)

    def to_dict(self) -> Dict:
        return {
            'segments': [seg.to_dict() for seg in self.segments],
            'merge_threshold': self.merge_threshold
        }

    @staticmethod
    def from_dict(data: Dict) -> 'RoadNetwork':
        network = RoadNetwork()
        network.merge_threshold = data.get('merge_threshold', 10.0)
        for seg_data in data.get('segments', []):
            network.add_segment(RoadPolyline.from_dict(seg_data))
        return network

class GraphNode:
    def __init__(self, node_id: str, position: QPointF, node_type: str):
        self.id = node_id
        self.position = position
        self.node_type = node_type
        self.metadata = {}

class GraphEdge:
    def __init__(self, from_node: str, to_node: str, distance: float,
                 path_points: List[QPointF] = None):

        self.from_node = from_node
        self.to_node = to_node
        self.distance = distance
        self.path_points = path_points if path_points is not None else []

class RoadGraph:
    def __init__(self):
        self.nodes: Dict[str, GraphNode] = {}
        self.edges: Dict[Tuple[str, str], GraphEdge] = {}
        self.adjacency: Dict[str, List[str]] = {}

    def add_node(self, node: GraphNode):
        self.nodes[node.id] = node
        if node.id not in self.adjacency:
            self.adjacency[node.id] = []

    def add_edge(self, edge: GraphEdge):
        key = (edge.from_node, edge.to_node)
        reverse_key = (edge.to_node, edge.from_node)

        self.edges[key] = edge
        if edge.from_node not in self.adjacency:
            self.adjacency[edge.from_node] = []
        self.adjacency[edge.from_node].append(edge.to_node)

        reverse_edge = GraphEdge(
            edge.to_node, edge.from_node, edge.distance,
            list(reversed(edge.path_points)) if edge.path_points else []
        )
        self.edges[reverse_key] = reverse_edge
        if edge.to_node not in self.adjacency:
            self.adjacency[edge.to_node] = []
        self.adjacency[edge.to_node].append(edge.from_node)

    def get_neighbors(self, node_id: str) -> List[str]:
        return self.adjacency.get(node_id, [])

    def get_edge(self, from_node: str, to_node: str) -> Optional[GraphEdge]:
        return self.edges.get((from_node, to_node))

    def remove_node(self, node_id: str):
        if node_id not in self.nodes:
            return

        edges_to_remove = [(f, t) for (f, t) in self.edges.keys() if f == node_id or t == node_id]
        for edge_key in edges_to_remove:
            del self.edges[edge_key]

        if node_id in self.adjacency:
            del self.adjacency[node_id]

        for neighbors in self.adjacency.values():
            if node_id in neighbors:
                neighbors.remove(node_id)

        del self.nodes[node_id]

class ScaleCalculator:
    @staticmethod
    def calculate_pixel_area(points: List[QPointF]) -> float:
        n = len(points)
        if n < 3:
            return 0.0

        area = 0.0
        for i in range(n):
            j = (i + 1) % n
            area += points[i].x() * points[j].y()
            area -= points[j].x() * points[i].y()
        return abs(area) / 2.0

    @staticmethod
    def calculate_scale(pixel_area: float, actual_area_mu: float) -> float:
        if actual_area_mu <= 0:
            raise ValueError("实际面积必须大于0")

        actual_area_m2 = actual_area_mu * 666.67

        pixels_per_meter = math.sqrt(pixel_area / actual_area_m2)

        return pixels_per_meter

    @staticmethod
    def pixel_distance_to_meters(pixel_distance: float,
                                 pixels_per_meter: float) -> float:

        if pixels_per_meter <= 0:
            raise ValueError("比例尺必须大于0")
        return pixel_distance / pixels_per_meter

    @staticmethod
    def meters_to_pixel_distance(meters: float,
                                 pixels_per_meter: float) -> float:

        return meters * pixels_per_meter

class RoadGraphBuilder:
    def __init__(self, warehouse: 'WarehousePoint', road_network: 'RoadNetwork',
                 fields: Dict[int, 'FieldPolygon'], pixels_per_meter: float):
        self.warehouse = warehouse
        self.road_network = road_network
        self.fields = fields
        self.pixels_per_meter = pixels_per_meter
        self.graph = RoadGraph()
        self.point_to_node = {}

    def build_graph(self) -> RoadGraph:
        self._add_warehouse_node()

        self._add_road_junction_nodes()

        self._connect_nodes()

        self.validate_graph()

        return self.graph

    def _add_warehouse_node(self):
        node = GraphNode(
            "warehouse",
            self.warehouse.point,
            "warehouse"
        )
        self.graph.add_node(node)

    def _add_road_junction_nodes(self):
        all_points = self.road_network.get_all_points()
        node_count = 0

        for point in all_points:
            key = self._point_key(point)

            if key not in self.point_to_node:
                node = GraphNode(f"road_{node_count}", point, "road_junction")
                self.graph.add_node(node)
                self.point_to_node[key] = node.id
                node_count += 1
            else:
                pass

    def _point_key(self, point: QPointF) -> str:
        return f"{point.x():.2f},{point.y():.2f}"

    def _find_node_by_point(self, point: QPointF) -> Optional[str]:
        key = self._point_key(point)
        if key in self.point_to_node:
            return self.point_to_node[key]

        for existing_point_key, node_id in self.point_to_node.items():
            existing_node = self.graph.nodes[node_id]
            if self._distance(point, existing_node.position) < self.road_network.merge_threshold:
                return node_id

        return None

    def _add_field_entry_nodes(self):
        for field_id, field in self.fields.items():
            entry_point, segment_idx = self._find_field_entry(field)

            if entry_point is not None:
                node = GraphNode(
                    f"field_{field_id}_entry",
                    entry_point,
                    "field_entry"
                )
                node.metadata['field_id'] = field_id
                node.metadata['road_segment'] = segment_idx
                self.graph.add_node(node)
            else:
                pass

    def _find_field_entry(self, field) -> Tuple[Optional[QPointF], int]:
        polygon = QPolygonF(field.points)
        min_distance = float('inf')
        best_entry = None
        best_segment = -1

        segment_index = 0
        for segment in self.road_network.segments:
            for i in range(len(segment.points) - 1):
                road_start = segment.points[i]
                road_end = segment.points[i + 1]

                intersections = self._line_polygon_intersections(
                    road_start, road_end, polygon
                )

                if intersections:
                    for intersection in intersections:
                        dist = self._distance(intersection, road_start)
                        if dist < min_distance:
                            min_distance = dist
                            best_entry = intersection
                            best_segment = segment_index

            segment_index += 1

        return best_entry, best_segment

    def _connect_nodes(self):
        edge_count = 0

        for segment in self.road_network.segments:
            for i in range(len(segment.points) - 1):
                from_point = segment.points[i]
                to_point = segment.points[i + 1]

                from_node_id = self._find_node_by_point(from_point)
                to_node_id = self._find_node_by_point(to_point)

                if from_node_id and to_node_id:
                    if (from_node_id, to_node_id) not in self.graph.edges:
                        pixel_dist = self._distance(from_point, to_point)
                        meter_dist = ScaleCalculator.pixel_distance_to_meters(
                            pixel_dist, self.pixels_per_meter
                        )

                        edge = GraphEdge(from_node_id, to_node_id, meter_dist, [from_point, to_point])
                        self.graph.add_edge(edge)
                        edge_count += 1

        warehouse_pos = self.graph.nodes["warehouse"].position
        closest_road_id, closest_dist = self._find_closest_road_node(warehouse_pos)

        if closest_road_id:
            meter_dist = ScaleCalculator.pixel_distance_to_meters(
                closest_dist, self.pixels_per_meter
            )
            edge = GraphEdge(
                "warehouse", closest_road_id, meter_dist,
                path_points=[warehouse_pos, self.graph.nodes[closest_road_id].position]
            )
            self.graph.add_edge(edge)

    def validate_graph(self) -> bool:
        isolated_nodes = []

        for node_id, node in self.graph.nodes.items():
            neighbors = self.graph.get_neighbors(node_id)
            if len(neighbors) == 0:
                isolated_nodes.append((node_id, node.position))

        if isolated_nodes:
            for node_id, pos in isolated_nodes:
                print(f"  - {node_id} at ({pos.x():.2f}, {pos.y():.2f})")
            return False
        else:
            return True

    def _find_closest_road_node(self, pos: QPointF) -> Tuple[Optional[str], float]:
        min_dist = float('inf')
        closest_id = None

        for node_id, node in self.graph.nodes.items():
            if node.node_type == "road_junction":
                dist = self._distance(pos, node.position)
                if dist < min_dist:
                    min_dist = dist
                    closest_id = node_id

        return closest_id, min_dist

    @staticmethod
    def _distance(p1: QPointF, p2: QPointF) -> float:
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        return math.sqrt(dx * dx + dy * dy)

    @staticmethod
    def _line_polygon_intersections(p1: QPointF, p2: QPointF,
                                    polygon: QPolygonF) -> List[QPointF]:

        intersections = []
        n = len(polygon)

        for i in range(n):
            p3 = polygon[i]
            p4 = polygon[(i + 1) % n]

            intersection = RoadGraphBuilder._line_intersection(p1, p2, p3, p4)
            if intersection is not None:
                intersections.append(intersection)

        return intersections

    @staticmethod
    def _line_intersection(p1: QPointF, p2: QPointF,
                          p3: QPointF, p4: QPointF) -> Optional[QPointF]:

        x1, y1 = p1.x(), p1.y()
        x2, y2 = p2.x(), p2.y()
        x3, y3 = p3.x(), p3.y()
        x4, y4 = p4.x(), p4.y()

        denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)

        if abs(denom) < 1e-10:
            return None

        t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / denom
        u = -((x1 - x2) * (y1 - y3) - (y1 - y2) * (x1 - x3)) / denom

        if 0 <= t <= 1 and 0 <= u <= 1:
            ix = x1 + t * (x2 - x1)
            iy = y1 + t * (y2 - y1)
            return QPointF(ix, iy)

        return None

class PathPlanner:
    def __init__(self, graph: RoadGraph, pixels_per_meter: Optional[float] = None):
        self.graph = graph
        self.pixels_per_meter = pixels_per_meter
        self.path_cache = {}
        self.cache_hits = 0
        self.cache_misses = 0

    def _heuristic_distance(self, from_node: str, to_node: str) -> float:
        if not self.pixels_per_meter or self.pixels_per_meter <= 0:
            return 0.0

        from_graph_node = self.graph.nodes.get(from_node)
        to_graph_node = self.graph.nodes.get(to_node)
        if not from_graph_node or not to_graph_node:
            return 0.0

        dx = from_graph_node.position.x() - to_graph_node.position.x()
        dy = from_graph_node.position.y() - to_graph_node.position.y()
        pixel_distance = math.sqrt(dx * dx + dy * dy)
        return ScaleCalculator.pixel_distance_to_meters(pixel_distance, self.pixels_per_meter)

    def find_shortest_path(self, from_node: str, to_node: str,
                           use_cache: bool = True) -> Optional[Dict]:

        cache_key = (from_node, to_node)
        if use_cache and cache_key in self.path_cache:
            self.cache_hits += 1
            return self.path_cache[cache_key]

        if use_cache:
            self.cache_misses += 1

        if from_node not in self.graph.nodes or to_node not in self.graph.nodes:
            return None

        distances = {node_id: float('inf') for node_id in self.graph.nodes}
        distances[from_node] = 0
        previous = {node_id: None for node_id in self.graph.nodes}

        pq = [(self._heuristic_distance(from_node, to_node), 0, from_node)]
        visited = set()

        while pq:
            _, current_dist, current_node = heapq.heappop(pq)

            if current_node in visited:
                continue
            visited.add(current_node)

            if current_node == to_node:
                break

            for neighbor in self.graph.get_neighbors(current_node):
                if neighbor in visited:
                    continue

                edge = self.graph.get_edge(current_node, neighbor)
                if edge is None:
                    continue

                new_dist = current_dist + edge.distance

                if new_dist < distances[neighbor]:
                    distances[neighbor] = new_dist
                    previous[neighbor] = current_node
                    priority = new_dist + self._heuristic_distance(neighbor, to_node)
                    heapq.heappush(pq, (priority, new_dist, neighbor))

        if distances[to_node] == float('inf'):
            return None

        path_nodes = []
        current = to_node
        while current is not None:
            path_nodes.append(current)
            current = previous[current]
        path_nodes.reverse()

        path_points = []
        for i in range(len(path_nodes) - 1):
            from_id = path_nodes[i]
            to_id = path_nodes[i + 1]
            edge = self.graph.get_edge(from_id, to_id)

            if edge is None:
                continue

            if i == 0:
                path_points.extend(edge.path_points)
            else:
                path_points.extend(edge.path_points[1:])

        result = {
            'distance': distances[to_node],
            'nodes': path_nodes,
            'path_points': path_points
        }

        if use_cache:
            self.path_cache[cache_key] = result

        return result

    def find_a_star_path(self, from_node: str, to_node: str,
                         use_cache: bool = True) -> Optional[Dict]:
        return self.find_shortest_path(from_node, to_node, use_cache=use_cache)

    def precompute_all_paths(self):
        important_nodes = ["warehouse"]
        for node_id, node in self.graph.nodes.items():
            if node.node_type == "field_entry":
                important_nodes.append(node_id)

        path_count = 0
        for i, from_node in enumerate(important_nodes):
            for to_node in important_nodes[i+1:]:
                result = self.find_shortest_path(from_node, to_node)
                if result:
                    path_count += 1

    def get_cache_stats(self) -> Dict:
        total = self.cache_hits + self.cache_misses
        hit_rate = self.cache_hits / total if total > 0 else 0

        return {
            'cache_size': len(self.path_cache),
            'hits': self.cache_hits,
            'misses': self.cache_misses,
            'hit_rate': hit_rate
        }

    def find_path_with_dynamic_entry(self, from_position: QPointF, field_id: int,
                                     entry_manager: 'FieldEntryManager') -> Optional[Dict]:

        entry_point = entry_manager.get_or_compute_entry(field_id, from_position)
        if not entry_point:
            return None

        start_node_id = entry_manager._find_closest_road_node(from_position)
        if not start_node_id:
            return None

        temp_node_id = f"temp_entry_{field_id}_{id(entry_point)}"
        temp_node = GraphNode(temp_node_id, entry_point, "temp_entry")
        temp_node.metadata['field_id'] = field_id

        self.graph.add_node(temp_node)

        closest_road_id = entry_manager._find_closest_road_node(entry_point)
        if closest_road_id:
            dist = entry_manager._distance(entry_point, self.graph.nodes[closest_road_id].position)
            meter_dist = ScaleCalculator.pixel_distance_to_meters(dist, entry_manager.pixels_per_meter)
            edge = GraphEdge(
                temp_node_id, closest_road_id, meter_dist,
                [entry_point, self.graph.nodes[closest_road_id].position]
            )
            self.graph.add_edge(edge)

        path = self.find_shortest_path(start_node_id, temp_node_id)

        self.graph.remove_node(temp_node_id)

        if path:
            path['entry_point'] = entry_point

        return path

    def find_path_from_field_exit(self, field_id: int, from_position: QPointF,
                                  to_position: QPointF,
                                  entry_manager: 'FieldEntryManager') -> Optional[Dict]:

        exit_point = entry_manager.get_or_compute_exit(field_id, from_position)
        if not exit_point:
            return None

        end_node_id = entry_manager._find_closest_road_node(to_position)
        if not end_node_id:
            return None

        temp_node_id = f"temp_exit_{field_id}_{id(exit_point)}"
        temp_node = GraphNode(temp_node_id, exit_point, "temp_exit")
        temp_node.metadata['field_id'] = field_id

        self.graph.add_node(temp_node)

        closest_road_id = entry_manager._find_closest_road_node(exit_point)
        if closest_road_id:
            dist = entry_manager._distance(exit_point, self.graph.nodes[closest_road_id].position)
            meter_dist = ScaleCalculator.pixel_distance_to_meters(dist, entry_manager.pixels_per_meter)
            edge = GraphEdge(
                temp_node_id, closest_road_id, meter_dist,
                [exit_point, self.graph.nodes[closest_road_id].position]
            )
            self.graph.add_edge(edge)

        path = self.find_shortest_path(temp_node_id, end_node_id)

        self.graph.remove_node(temp_node_id)

        if path:
            path['exit_point'] = exit_point

        return path

_ROAD_DISTANCE_CONTEXT_CACHE = {}


def _default_field_marking_config_path() -> Path:
    return Path(__file__).resolve().with_name("field_marking_config.json")

def _to_qpoint(position) -> Optional[QPointF]:
    if position is None:
        return None
    if isinstance(position, QPointF):
        return position
    if callable(getattr(position, "x", None)) and callable(getattr(position, "y", None)):
        return QPointF(float(position.x()), float(position.y()))
    if isinstance(position, (list, tuple)) and len(position) >= 2:
        return QPointF(float(position[0]), float(position[1]))
    return None

def _point_distance(p1: QPointF, p2: QPointF) -> float:
    dx = p2.x() - p1.x()
    dy = p2.y() - p1.y()
    return math.sqrt(dx * dx + dy * dy)

def _point_to_segment_closest_point(point: QPointF, start: QPointF, end: QPointF) -> QPointF:
    dx = end.x() - start.x()
    dy = end.y() - start.y()
    length_sq = dx * dx + dy * dy

    if length_sq <= 1e-12:
        return QPointF(start.x(), start.y())

    t = ((point.x() - start.x()) * dx + (point.y() - start.y()) * dy) / length_sq
    t = max(0.0, min(1.0, t))
    return QPointF(start.x() + t * dx, start.y() + t * dy)

def _find_closest_point_on_road_network(
    road_network: RoadNetwork,
    target_point: QPointF
) -> Tuple[Optional[QPointF], Optional[Dict], float]:
    min_dist = float("inf")
    best_road_point = None
    best_segment_info = None

    for road_index, segment in enumerate(road_network.segments):
        for segment_index in range(len(segment.points) - 1):
            start = segment.points[segment_index]
            end = segment.points[segment_index + 1]
            road_point = _point_to_segment_closest_point(target_point, start, end)
            dist = _point_distance(target_point, road_point)

            if dist < min_dist:
                min_dist = dist
                best_road_point = road_point
                best_segment_info = {
                    "segment": segment,
                    "segment_index": segment_index,
                    "segment_key": (road_index, segment_index),
                    "point": road_point,
                }

    return best_road_point, best_segment_info, min_dist

def _find_graph_node_by_position(
    graph: RoadGraph,
    position: QPointF,
    threshold: float
) -> Optional[str]:
    closest_node_id = None
    min_dist = float("inf")

    for node_id, node in graph.nodes.items():
        if node.node_type not in ("road_junction", "warehouse"):
            continue
        dist = _point_distance(position, node.position)
        if dist < min_dist:
            min_dist = dist
            closest_node_id = node_id

    if closest_node_id and min_dist <= threshold:
        return closest_node_id
    return None

def _find_nearest_graph_node(graph: RoadGraph, position: QPointF) -> Optional[str]:
    closest_node_id = None
    min_dist = float("inf")

    for node_id, node in graph.nodes.items():
        if node.node_type not in ("road_junction", "warehouse"):
            continue
        dist = _point_distance(position, node.position)
        if dist < min_dist:
            min_dist = dist
            closest_node_id = node_id

    return closest_node_id

def _add_edge_by_positions(
    graph: RoadGraph,
    from_node_id: str,
    to_node_id: str,
    pixels_per_meter: float
):
    if from_node_id == to_node_id or (from_node_id, to_node_id) in graph.edges:
        return

    from_position = graph.nodes[from_node_id].position
    to_position = graph.nodes[to_node_id].position
    pixel_distance = _point_distance(from_position, to_position)
    meter_distance = ScaleCalculator.pixel_distance_to_meters(pixel_distance, pixels_per_meter)
    graph.add_edge(GraphEdge(from_node_id, to_node_id, meter_distance, [from_position, to_position]))

def _connect_same_segment_temp_snaps(graph: RoadGraph, pixels_per_meter: float):
    temp_snaps = [
        (node_id, node)
        for node_id, node in graph.nodes.items()
        if node.node_type == "temp_road_snap" and "segment_key" in node.metadata
    ]

    for i in range(len(temp_snaps)):
        from_id, from_node = temp_snaps[i]
        for to_id, to_node in temp_snaps[i + 1:]:
            if from_node.metadata.get("segment_key") == to_node.metadata.get("segment_key"):
                _add_edge_by_positions(graph, from_id, to_id, pixels_per_meter)

def _add_temporary_access_node(
    graph: RoadGraph,
    road_network: RoadNetwork,
    position,
    node_id: str,
    pixels_per_meter: float
) -> List[str]:
    point = _to_qpoint(position)
    if point is None:
        return []

    added_nodes = []
    access_node = GraphNode(node_id, point, "temp_position")
    graph.add_node(access_node)
    added_nodes.append(node_id)

    road_point, segment_info, _ = _find_closest_point_on_road_network(road_network, point)
    if road_point is None or segment_info is None:
        nearest_node_id = _find_nearest_graph_node(graph, point)
        if nearest_node_id:
            _add_edge_by_positions(graph, node_id, nearest_node_id, pixels_per_meter)
        return added_nodes

    threshold = max(road_network.merge_threshold, 1.0)
    existing_road_node_id = _find_graph_node_by_position(graph, road_point, threshold)
    if existing_road_node_id:
        _add_edge_by_positions(graph, node_id, existing_road_node_id, pixels_per_meter)
        return added_nodes

    snap_node_id = f"{node_id}_snap"
    snap_node = GraphNode(snap_node_id, road_point, "temp_road_snap")
    snap_node.metadata["segment_key"] = segment_info["segment_key"]
    graph.add_node(snap_node)
    added_nodes.append(snap_node_id)

    _add_edge_by_positions(graph, node_id, snap_node_id, pixels_per_meter)

    segment = segment_info["segment"]
    segment_index = segment_info["segment_index"]
    endpoint_nodes = []
    for endpoint in (segment.points[segment_index], segment.points[segment_index + 1]):
        endpoint_node_id = _find_graph_node_by_position(graph, endpoint, threshold)
        if endpoint_node_id:
            endpoint_nodes.append(endpoint_node_id)
            _add_edge_by_positions(graph, snap_node_id, endpoint_node_id, pixels_per_meter)

    if not endpoint_nodes:
        nearest_node_id = _find_nearest_graph_node(graph, road_point)
        if nearest_node_id:
            _add_edge_by_positions(graph, snap_node_id, nearest_node_id, pixels_per_meter)

    _connect_same_segment_temp_snaps(graph, pixels_per_meter)
    return added_nodes

def _get_pixels_per_meter(config: Dict) -> float:
    scale_config = config.get("scale_config") or {}
    pixels_per_meter = scale_config.get("pixels_per_meter")
    if not pixels_per_meter:
        gps_calibration = config.get("gps_calibration") or {}
        scale_info = gps_calibration.get("scale_info") or {}
        pixels_per_meter = scale_info.get("pixels_per_meter")
    return float(pixels_per_meter or 1.0)

def get_road_distance_context(config_path=None) -> Optional[Tuple[RoadGraph, PathPlanner, RoadNetwork, float]]:
    config_file = Path(config_path) if config_path else _default_field_marking_config_path()
    if not config_file.exists():
        return None

    cache_key = (str(config_file.resolve()), config_file.stat().st_mtime)
    cached = _ROAD_DISTANCE_CONTEXT_CACHE.get(cache_key)
    if cached is not None:
        return cached

    with config_file.open("r", encoding="utf-8") as f:
        config = json.load(f)

    warehouse_data = config.get("warehouse")
    road_network_data = config.get("road_network")
    if not warehouse_data or not road_network_data:
        return None

    pixels_per_meter = _get_pixels_per_meter(config)
    if pixels_per_meter <= 0:
        return None

    warehouse = WarehousePoint.from_dict(warehouse_data)
    road_network = RoadNetwork.from_dict(road_network_data)
    builder = RoadGraphBuilder(warehouse, road_network, {}, pixels_per_meter)
    road_graph = builder.build_graph()
    path_planner = PathPlanner(road_graph, pixels_per_meter=pixels_per_meter)

    context = (road_graph, path_planner, road_network, pixels_per_meter)
    _ROAD_DISTANCE_CONTEXT_CACHE.clear()
    _ROAD_DISTANCE_CONTEXT_CACHE[cache_key] = context
    return context

def calculate_a_star_road_distance(from_position, to_position, config_path=None) -> Optional[float]:
    context = get_road_distance_context(config_path)
    if context is None:
        return None

    road_graph, path_planner, road_network, pixels_per_meter = context
    start_node_id = f"temp_start_{id(from_position)}"
    end_node_id = f"temp_end_{id(to_position)}"
    temp_nodes = []

    try:
        temp_nodes.extend(_add_temporary_access_node(
            road_graph, road_network, from_position, start_node_id, pixels_per_meter
        ))
        temp_nodes.extend(_add_temporary_access_node(
            road_graph, road_network, to_position, end_node_id, pixels_per_meter
        ))

        if start_node_id not in road_graph.nodes or end_node_id not in road_graph.nodes:
            return None

        path = path_planner.find_a_star_path(start_node_id, end_node_id, use_cache=False)
        if not path:
            return None
        return path["distance"]
    finally:
        for node_id in reversed(temp_nodes):
            road_graph.remove_node(node_id)

class TravelTimeCalculator:
    @staticmethod
    def calculate_travel_time(distance_meters: float, road_speed_kmh: float) -> float:
        if road_speed_kmh <= 0:
            return 0.0

        distance_km = distance_meters / 1000.0
        time_hours = distance_km / road_speed_kmh

        return time_hours

    @staticmethod
    def get_machine_road_speed(machine_type: str) -> float:
        mapping = {
            '旋耕起垄施肥播种一体机': 'cfs_machine',
            '旋耕起垄施肥一体机': 'cf_machine',
            '旋耕起垄机': 'cultivator_machine',
            '施肥机': 'fertilizer_machine',
            '施肥播种一体机': 'fs_machine',
            '带存储装置收获机': 'harvester_machine',
            '收获机': 'harvester_n_machine',
            '播种机': 'seeder_machine',
            '运输车': 'transport_vehicle',
        }

        config_key = machine_type

        if machine_type in mapping:
            config_key = mapping[machine_type]

        config = farm_resources_config.MACHINE_CAPACITY_CONFIG.get(config_key, {})
        road_speed = config.get('road_speed', 25.0)

        return road_speed

class FieldEntryManager:
    def __init__(self, road_graph: RoadGraph, road_network: RoadNetwork,
                 fields: Dict[int, 'FieldPolygon'], pixels_per_meter: float,
                 path_planner: PathPlanner):

        self.road_graph = road_graph
        self.road_network = road_network
        self.fields = fields
        self.pixels_per_meter = pixels_per_meter
        self.path_planner = path_planner

        self.field_entries: Dict[int, QPointF] = {}
        self.field_exits: Dict[int, QPointF] = {}

    def get_or_compute_entry(self, field_id: int, machine_position: QPointF,
                            visualization_widget=None, start_progress: float = 0.0,
                            work_start_point=None) -> Optional[tuple]:

        if work_start_point is not None:
            if field_id not in self.fields:
                return None

            if not isinstance(work_start_point, QPointF):
                work_start_point = QPointF(work_start_point[0], work_start_point[1])

            field = self.fields[field_id]
            road_point, road_segment_info = self._find_closest_point_on_road(work_start_point)
            if not road_point:
                return None

            entry_point = self._find_boundary_intersection(road_point, work_start_point, field)
            if entry_point is None:
                entry_point = work_start_point

            return (entry_point, road_point, work_start_point, road_segment_info)

        if start_progress > 0.0:
            if field_id not in self.fields:
                return None

            if not visualization_widget:
                return None

            field = self.fields[field_id]

            work_path = visualization_widget.generate_field_work_path_from_progress(
                field_id,
                start_progress=start_progress,
                work_width=10.0
            )

            if not work_path or len(work_path) == 0:
                return None

            work_start_point = work_path[0]

            road_point, road_segment_info = self._find_closest_point_on_road(work_start_point)

            entry_point = self._find_boundary_intersection(road_point, work_start_point, field)

            if entry_point is None:
                entry_point = work_start_point

            return (entry_point, road_point, work_start_point, road_segment_info)

        if field_id in self.field_entries:
            cached_entry = self.field_entries[field_id]

            if visualization_widget:
                work_path = visualization_widget.generate_field_work_path(field_id, work_width=10.0)
                if work_path and len(work_path) > 0:
                    work_start = work_path[0]
                    road_point, road_segment_info = self._find_closest_point_on_road(work_start)
                    return (cached_entry, road_point, work_start, road_segment_info)

            return (cached_entry, cached_entry, cached_entry, None)

        if field_id not in self.fields:
            return None

        if not visualization_widget:
            return None

        field = self.fields[field_id]

        work_path = visualization_widget.generate_field_work_path(field_id, work_width=10.0)
        if not work_path or len(work_path) == 0:
            return None

        work_start_point = work_path[0]

        road_point, road_segment_info = self._find_closest_point_on_road(work_start_point)
        if not road_point:
            return None

        entry_point = self._find_boundary_intersection(road_point, work_start_point, field)

        self.field_entries[field_id] = entry_point

        return (entry_point, road_point, work_start_point, road_segment_info)

    def get_or_compute_exit(self, field_id: int, machine_position: QPointF) -> Optional[QPointF]:
        if field_id not in self.fields:
            return None

        field = self.fields[field_id]

        candidates = self._find_all_field_road_closest_points(field)

        if not candidates:
            if field_id in self.field_entries:
                return self.field_entries[field_id]
            return None

        exit_points = [point for point, dist in candidates]
        best_exit = self._find_closest_by_euclidean(machine_position, exit_points)

        if best_exit:
            self.field_exits[field_id] = best_exit
            return best_exit

        if field_id in self.field_entries:
            return self.field_entries[field_id]
        return None

    def reset_field_entry(self, field_id: int):
        if field_id in self.field_entries:
            del self.field_entries[field_id]
        if field_id in self.field_exits:
            del self.field_exits[field_id]

    def reset_all_entries(self):
        self.field_entries.clear()
        self.field_exits.clear()

    def _find_all_field_road_intersections(self, field: 'FieldPolygon') -> List[QPointF]:
        polygon = QPolygonF(field.points)
        intersections = []
        seen_points = set()

        for segment in self.road_network.segments:
            for i in range(len(segment.points) - 1):
                road_start = segment.points[i]
                road_end = segment.points[i + 1]

                segment_intersections = RoadGraphBuilder._line_polygon_intersections(
                    road_start, road_end, polygon
                )

                for pt in segment_intersections:
                    key = (round(pt.x(), 2), round(pt.y(), 2))
                    if key not in seen_points:
                        seen_points.add(key)
                        intersections.append(pt)

        return intersections

    def _find_closest_intersection(self, machine_position: QPointF,
                                   intersections: List[QPointF]) -> Optional[QPointF]:

        if not intersections:
            return None

        start_node_id = self._find_closest_road_node(machine_position)
        if not start_node_id:
            return self._find_closest_by_euclidean(machine_position, intersections)

        min_distance = float('inf')
        best_intersection = None

        for intersection in intersections:
            temp_node_id = f"temp_entry_{id(intersection)}"
            temp_node = GraphNode(temp_node_id, intersection, "temp_entry")

            self.road_graph.add_node(temp_node)

            closest_road_id = self._find_closest_road_node(intersection)
            if closest_road_id:
                dist = self._distance(intersection, self.road_graph.nodes[closest_road_id].position)
                meter_dist = ScaleCalculator.pixel_distance_to_meters(dist, self.pixels_per_meter)
                edge = GraphEdge(
                    temp_node_id, closest_road_id, meter_dist,
                    [intersection, self.road_graph.nodes[closest_road_id].position]
                )
                self.road_graph.add_edge(edge)

            path = self.path_planner.find_shortest_path(start_node_id, temp_node_id)

            if path and path['distance'] < min_distance:
                min_distance = path['distance']
                best_intersection = intersection

            self.road_graph.remove_node(temp_node_id)

        return best_intersection

    def _find_closest_road_node(self, position: QPointF) -> Optional[str]:
        min_dist = float('inf')
        closest_id = None

        for node_id, node in self.road_graph.nodes.items():
            if node.node_type in ["road_junction", "warehouse"]:
                dist = self._distance(position, node.position)
                if dist < min_dist:
                    min_dist = dist
                    closest_id = node_id

        return closest_id

    def _find_node_by_position(self, position: QPointF, road_graph: RoadGraph,
                              threshold: float = None) -> Optional[str]:

        if threshold is None:
            threshold = self.road_network.merge_threshold

        min_dist = float('inf')
        closest_node_id = None

        for node_id, node in road_graph.nodes.items():
            if node.node_type in ["road_junction", "warehouse"]:
                dist = self._distance(position, node.position)
                if dist < min_dist:
                    min_dist = dist
                    closest_node_id = node_id

        if closest_node_id and min_dist < threshold:
            return closest_node_id
        else:
            return None

    def get_segment_endpoint_nodes(self, segment_info: Dict, road_graph: RoadGraph) -> Tuple[Optional[str], Optional[str]]:
        if not segment_info:
            return None, None

        segment = segment_info['segment']
        seg_idx = segment_info['segment_index']

        point_1 = segment.points[seg_idx]
        point_2 = segment.points[seg_idx + 1]

        node_id_1 = self._find_node_by_position(point_1, road_graph, threshold=None)
        node_id_2 = self._find_node_by_position(point_2, road_graph, threshold=None)

        if node_id_1 and node_id_2:
            pass

        elif node_id_1 or node_id_2:
            pass

        else:
            pass

        return node_id_1, node_id_2

    def _find_closest_by_euclidean(self, position: QPointF,
                                   points: List[QPointF]) -> Optional[QPointF]:

        if not points:
            return None

        min_dist = float('inf')
        closest_point = None

        for pt in points:
            dist = self._distance(position, pt)
            if dist < min_dist:
                min_dist = dist
                closest_point = pt

        return closest_point

    @staticmethod
    def _distance(p1: QPointF, p2: QPointF) -> float:
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        return math.sqrt(dx * dx + dy * dy)

    def _find_closest_point_on_road(self, target_point: QPointF) -> Tuple[QPointF, Optional[Dict]]:
        min_dist = float('inf')
        best_road_point = None
        best_segment_info = None

        for segment in self.road_network.segments:
            for i in range(len(segment.points) - 1):
                seg_start = segment.points[i]
                seg_end = segment.points[i + 1]

                closest_point = self._point_to_segment_closest_point(
                    target_point, seg_start, seg_end
                )

                dist = self._distance(target_point, closest_point)
                if dist < min_dist:
                    min_dist = dist
                    best_road_point = closest_point
                    best_segment_info = {
                        'segment': segment,
                        'segment_index': i,
                        'point': closest_point
                    }

        return best_road_point, best_segment_info

    def _find_boundary_intersection(self, road_point: QPointF,
                                   work_start: QPointF,
                                   field: 'FieldPolygon') -> QPointF:

        polygon = QPolygonF(field.points)

        intersections = RoadGraphBuilder._line_polygon_intersections(
            road_point, work_start, polygon
        )

        if not intersections:
            return self._find_closest_boundary_point(work_start, field)

        return min(intersections, key=lambda p: self._distance(p, work_start))

    def _find_closest_boundary_point(self, target_point: QPointF, field: 'FieldPolygon') -> QPointF:
        min_dist = float('inf')
        closest_point = target_point

        n = len(field.points)
        for i in range(n):
            edge_start = field.points[i]
            edge_end = field.points[(i + 1) % n]

            nearest_on_edge = self._point_to_segment_closest_point(
                target_point, edge_start, edge_end
            )

            dist = self._distance(target_point, nearest_on_edge)

            if dist < min_dist:
                min_dist = dist
                closest_point = nearest_on_edge

        return closest_point

    @staticmethod
    def _point_to_segment_closest_point(p: QPointF, seg_start: QPointF, seg_end: QPointF) -> QPointF:
        AB_x = seg_end.x() - seg_start.x()
        AB_y = seg_end.y() - seg_start.y()

        AP_x = p.x() - seg_start.x()
        AP_y = p.y() - seg_start.y()

        AB_squared = AB_x * AB_x + AB_y * AB_y

        if AB_squared < 1e-10:
            return QPointF(seg_start)

        t = (AP_x * AB_x + AP_y * AB_y) / AB_squared

        t = max(0.0, min(1.0, t))

        closest_x = seg_start.x() + t * AB_x
        closest_y = seg_start.y() + t * AB_y

        return QPointF(closest_x, closest_y)

    def _segment_to_segment_closest_points(self, field_start: QPointF, field_end: QPointF,
                                          road_start: QPointF, road_end: QPointF) -> Tuple[QPointF, QPointF, float]:

        candidates = []

        road_closest_1 = self._point_to_segment_closest_point(field_start, road_start, road_end)
        dist_1 = self._distance(field_start, road_closest_1)
        candidates.append((field_start, road_closest_1, dist_1))

        road_closest_2 = self._point_to_segment_closest_point(field_end, road_start, road_end)
        dist_2 = self._distance(field_end, road_closest_2)
        candidates.append((field_end, road_closest_2, dist_2))

        field_closest_3 = self._point_to_segment_closest_point(road_start, field_start, field_end)
        dist_3 = self._distance(field_closest_3, road_start)
        candidates.append((field_closest_3, road_start, dist_3))

        field_closest_4 = self._point_to_segment_closest_point(road_end, field_start, field_end)
        dist_4 = self._distance(field_closest_4, road_end)
        candidates.append((field_closest_4, road_end, dist_4))

        return min(candidates, key=lambda x: x[2])

    def _find_all_field_road_closest_points(self, field: 'FieldPolygon') -> List[Tuple[QPointF, float]]:
        candidates = []

        n = len(field.points)
        for i in range(n):
            field_start = field.points[i]
            field_end = field.points[(i + 1) % n]

            min_dist = float('inf')
            best_field_point = None

            for segment in self.road_network.segments:
                for j in range(len(segment.points) - 1):
                    road_start = segment.points[j]
                    road_end = segment.points[j + 1]

                    field_point, road_point, dist = self._segment_to_segment_closest_points(
                        field_start, field_end, road_start, road_end
                    )

                    if dist < min_dist:
                        min_dist = dist
                        best_field_point = field_point

            if best_field_point:
                candidates.append((best_field_point, min_dist))

        candidates.sort(key=lambda x: x[1])

        unique_candidates = []
        for point, dist in candidates:
            is_duplicate = False
            for existing_point, _ in unique_candidates:
                if self._distance(point, existing_point) < 5.0:
                    is_duplicate = True
                    break
            if not is_duplicate:
                unique_candidates.append((point, dist))

        return unique_candidates
