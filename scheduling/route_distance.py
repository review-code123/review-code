from typing import Callable, Optional, Tuple
import json
import math
from functools import lru_cache
from pathlib import Path


Position = Optional[Tuple[float, float]]
FallbackDistance = Callable[[Position, Position], float]


def field_centers():
    path = Path(__file__).resolve().with_name("field_marking_config.json")
    if not path.is_file():
        return {}
    fields = json.loads(path.read_text(encoding="utf-8-sig")).get("fields", [])
    return {int(f["field_id"]): tuple(sum(coords) / len(coords) for coords in zip(*f["points"]))
            for f in fields if f.get("field_id") and f.get("points")}


def configured_origin(position=None):
    """Convert a device fix to map pixels, or use the registered depot for initial planning."""
    path = Path(__file__).resolve().with_name("field_marking_config.json")
    if not path.is_file():
        return None
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    if position:
        from scheduling.coordinate_transformer import CoordinateTransformer
        transformer = CoordinateTransformer()
        transformer.from_dict(config.get("gps_calibration") or {})
        lon = position.get("longitude", position.get("x"))
        lat = position.get("latitude", position.get("y"))
        if not transformer.is_calibrated or lon is None or lat is None:
            return None
        lon, lat = float(lon), float(lat)
        if not (-180 <= lon <= 180 and -90 <= lat <= 90 and (lon or lat)):
            return None
        return transformer.gps_to_pixel(lon, lat)
    point = (config.get("warehouse") or {}).get("point")
    return tuple(point) if point and len(point) == 2 else None


@lru_cache(maxsize=4)
def _map_scale(path, modified):
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    scale = (config.get("scale_config") or {}).get("pixels_per_meter")
    if not scale:
        gps = config.get("gps_calibration") or {}
        scale = (gps.get("scale_info") or {}).get("pixels_per_meter")
    return float(scale) if scale and math.isfinite(float(scale)) and float(scale) > 0 else None


def calculate_route_distance(
    machine_position: Position,
    plot_position: Position,
    fallback_distance_func: FallbackDistance
) -> Tuple[float, str]:
    if machine_position is None or plot_position is None:
        return 0.0, "missing_position"

    try:
        from scheduling.road_planning import calculate_a_star_road_distance

        road_distance = calculate_a_star_road_distance(machine_position, plot_position)
        if road_distance is not None and road_distance >= 0:
            return road_distance, "a_star_road"
    except Exception as exc:
        print(f"[WARN] A* road distance unavailable, fallback to Euclidean distance: {exc}")

    path = Path(__file__).resolve().with_name("field_marking_config.json")
    if path.is_file():
        scale = _map_scale(path, path.stat().st_mtime_ns)
        if scale:
            return math.dist(machine_position, plot_position) / scale, "euclidean_fallback"
    return fallback_distance_func(machine_position, plot_position), "euclidean_fallback"
