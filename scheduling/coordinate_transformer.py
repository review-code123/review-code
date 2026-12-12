import numpy as np
import math
from typing import List, Tuple, Dict, Optional
import json


class CoordinateTransformer:
    def __init__(self):
        self.calibration_points = []
        self.transform_matrix = None
        self.inverse_matrix = None
        self.scale_info = {}
        self.is_calibrated = False

    def calibrate_from_five_points(self, calibration_points: List[Dict]) -> Dict:
        if len(calibration_points) < 3:
            raise ValueError("至少需要3个标定点，建议使用5个点以提高精度")

        self.calibration_points = calibration_points

        pixel_coords = np.array([p['pixel'] for p in calibration_points])
        gps_coords = np.array([p['gps'] for p in calibration_points])


        n = len(calibration_points)
        A = np.zeros((n, 3))
        A[:, 0] = 1
        A[:, 1] = pixel_coords[:, 0]
        A[:, 2] = pixel_coords[:, 1]

        lon_params, _, _, _ = np.linalg.lstsq(A, gps_coords[:, 0], rcond=None)
        lat_params, _, _, _ = np.linalg.lstsq(A, gps_coords[:, 1], rcond=None)

        self.transform_matrix = np.array([lon_params, lat_params])

        B = np.zeros((n, 3))
        B[:, 0] = 1
        B[:, 1] = gps_coords[:, 0]
        B[:, 2] = gps_coords[:, 1]

        x_params, _, _, _ = np.linalg.lstsq(B, pixel_coords[:, 0], rcond=None)
        y_params, _, _, _ = np.linalg.lstsq(B, pixel_coords[:, 1], rcond=None)

        self.inverse_matrix = np.array([x_params, y_params])

        self._calculate_scale_info()

        accuracy_info = self._evaluate_accuracy()

        self.is_calibrated = True

        return {
            'success': True,
            'scale_info': self.scale_info,
            'accuracy': accuracy_info
        }

    def _calculate_scale_info(self):
        if len(self.calibration_points) < 2:
            return

        scales_x = []
        scales_y = []

        for i in range(len(self.calibration_points) - 1):
            p1 = self.calibration_points[i]
            p2 = self.calibration_points[i + 1]

            pixel_dist = math.sqrt(
                (p2['pixel'][0] - p1['pixel'][0])**2 +
                (p2['pixel'][1] - p1['pixel'][1])**2
            )

            gps_dist = self._haversine_distance(
                p1['gps'][1], p1['gps'][0],
                p2['gps'][1], p2['gps'][0]
            )

            if pixel_dist > 0:
                scale = pixel_dist / gps_dist
                scales_x.append(scale)
                scales_y.append(scale)

        if scales_x:
            self.scale_info = {
                'pixels_per_meter': np.mean(scales_x + scales_y),
                'meters_per_pixel': 1.0 / np.mean(scales_x + scales_y) if np.mean(scales_x + scales_y) > 0 else 0
            }
        else:
            self.scale_info = {
                'pixels_per_meter': 0,
                'meters_per_pixel': 0
            }

    def _haversine_distance(self, lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        R = 6371000

        lat1_rad = math.radians(lat1)
        lat2_rad = math.radians(lat2)
        delta_lat = math.radians(lat2 - lat1)
        delta_lon = math.radians(lon2 - lon1)

        a = math.sin(delta_lat/2)**2 + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(delta_lon/2)**2
        c = 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))

        return R * c

    def _evaluate_accuracy(self) -> Dict:
        if not self.calibration_points or self.transform_matrix is None:
            return {}

        errors = []

        for i, point in enumerate(self.calibration_points):
            predicted_gps = self.pixel_to_gps(point['pixel'][0], point['pixel'][1])
            actual_gps = point['gps']

            error = self._haversine_distance(
                actual_gps[1], actual_gps[0],
                predicted_gps[1], predicted_gps[0]
            )
            errors.append(error)

        result = {
            'mean_error_meters': np.mean(errors),
            'max_error_meters': np.max(errors),
            'min_error_meters': np.min(errors),
            'std_error_meters': np.std(errors)
        }

        return result

    def pixel_to_gps(self, x: float, y: float) -> Tuple[float, float]:
        if self.transform_matrix is None:
            raise ValueError("坐标转换器尚未标定，请先调用 calibrate_from_five_points()")

        lon = self.transform_matrix[0, 0] + self.transform_matrix[0, 1] * x + self.transform_matrix[0, 2] * y
        lat = self.transform_matrix[1, 0] + self.transform_matrix[1, 1] * x + self.transform_matrix[1, 2] * y

        return (lon, lat)

    def gps_to_pixel(self, lon: float, lat: float) -> Tuple[float, float]:
        if self.inverse_matrix is None:
            raise ValueError("坐标转换器尚未标定，请先调用 calibrate_from_five_points()")

        x = self.inverse_matrix[0, 0] + self.inverse_matrix[0, 1] * lon + self.inverse_matrix[0, 2] * lat
        y = self.inverse_matrix[1, 0] + self.inverse_matrix[1, 1] * lon + self.inverse_matrix[1, 2] * lat

        return (x, y)

    def calculate_area_hectares(self, gps_points: List[Tuple[float, float]]) -> float:
        if len(gps_points) < 3:
            return 0.0

        ref_lon, ref_lat = gps_points[0]

        meter_points = []
        for lon, lat in gps_points:
            dx = self._haversine_distance(ref_lat, ref_lon, ref_lat, lon)
            dy = self._haversine_distance(ref_lat, ref_lon, lat, ref_lon)

            if lon < ref_lon:
                dx = -dx
            if lat < ref_lat:
                dy = -dy

            meter_points.append((dx, dy))

        area_m2 = 0.0
        n = len(meter_points)

        for i in range(n):
            j = (i + 1) % n
            area_m2 += meter_points[i][0] * meter_points[j][1]
            area_m2 -= meter_points[j][0] * meter_points[i][1]

        area_m2 = abs(area_m2) / 2.0

        area_hectares = area_m2 / 10000.0

        return area_hectares

    def calculate_area_mu(self, gps_points: List[Tuple[float, float]]) -> float:
        area_hectares = self.calculate_area_hectares(gps_points)

        return area_hectares * 15.0

    def to_dict(self) -> Dict:
        return {
            'calibration_points': self.calibration_points,
            'transform_matrix': self.transform_matrix.tolist() if self.transform_matrix is not None else None,
            'inverse_matrix': self.inverse_matrix.tolist() if self.inverse_matrix is not None else None,
            'scale_info': self.scale_info,
            'is_calibrated': self.is_calibrated
        }

    def from_dict(self, data: Dict):
        self.calibration_points = data.get('calibration_points', [])

        transform_matrix = data.get('transform_matrix')
        self.transform_matrix = np.array(transform_matrix) if transform_matrix is not None else None

        inverse_matrix = data.get('inverse_matrix')
        self.inverse_matrix = np.array(inverse_matrix) if inverse_matrix is not None else None

        self.scale_info = data.get('scale_info', {})
        self.is_calibrated = data.get('is_calibrated', False)

    def save_to_file(self, filepath: str):
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    def load_from_file(self, filepath: str):
        with open(filepath, 'r', encoding='utf-8') as f:
            data = json.load(f)
            self.from_dict(data)

def generate_five_calibration_points(image_width: int, image_height: int) -> List[Dict]:
    margin_x = image_width * 0.05
    margin_y = image_height * 0.05

    points = [
        {
            'pixel': [margin_x, margin_y],
            'gps': [0.0, 0.0],
            'name': 'Top-Left Point'
        },
        {
            'pixel': [image_width - margin_x, margin_y],
            'gps': [0.0, 0.0],
            'name': 'Top-Right Point'
        },
        {
            'pixel': [margin_x, image_height - margin_y],
            'gps': [0.0, 0.0],
            'name': 'Bottom-Left Point'
        },
        {
            'pixel': [image_width - margin_x, image_height - margin_y],
            'gps': [0.0, 0.0],
            'name': 'Bottom-Right Point'
        },
        {
            'pixel': [image_width / 2, image_height / 2],
            'gps': [0.0, 0.0],
            'name': 'Center Point'
        }
    ]

    return points
