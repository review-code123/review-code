from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                             QLineEdit, QPushButton, QGroupBox, QFormLayout,
                             QMessageBox, QTextEdit)
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QDoubleValidator
from typing import List, Dict


_CALIBRATION_POINT_LABELS = {
    "左上角": "Top-Left Point",
    "右上角": "Top-Right Point",
    "左下角": "Bottom-Left Point",
    "右下角": "Bottom-Right Point",
    "中心点": "Center Point",
}


def _display_calibration_point_name(name: str) -> str:
    return _CALIBRATION_POINT_LABELS.get(name, name)

class GPSCalibrationDialog(QDialog):
    def __init__(self, calibration_points: List[Dict], parent=None):
        super().__init__(parent)
        self.calibration_points = calibration_points
        self.input_widgets = []
        self.result = None

        self.setWindowTitle("GPS Coordinate Calibration")
        self.setModal(True)
        self.setMinimumWidth(600)

        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout()


        for i, point in enumerate(self.calibration_points):
            group_box = self._create_point_input_group(i, point)
            layout.addWidget(group_box)

        button_layout = QHBoxLayout()

        self.calibrate_button = QPushButton("Start Marking")
        self.calibrate_button.clicked.connect(self.on_calibrate)

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)

        button_layout.addStretch()
        button_layout.addWidget(self.calibrate_button)
        button_layout.addWidget(self.cancel_button)

        layout.addLayout(button_layout)

        self.result_text = QTextEdit()
        self.result_text.setReadOnly(True)
        self.result_text.setMaximumHeight(150)
        self.result_text.setVisible(False)
        layout.addWidget(self.result_text)

        self.setLayout(layout)

    def _create_point_input_group(self, index: int, point: Dict) -> QGroupBox:
        group_box = QGroupBox(_display_calibration_point_name(point['name']))

        form_layout = QFormLayout()

        lon_input = QLineEdit()

        lon_validator = QDoubleValidator(-180.0, 180.0, 6)
        lon_input.setValidator(lon_validator)

        if point['gps'][0] != 0.0:
            lon_input.setText(str(point['gps'][0]))

        lat_input = QLineEdit()

        lat_validator = QDoubleValidator(-90.0, 90.0, 6)
        lat_input.setValidator(lat_validator)

        if point['gps'][1] != 0.0:
            lat_input.setText(str(point['gps'][1]))

        form_layout.addRow("Longitude:", lon_input)
        form_layout.addRow("Latitude:", lat_input)

        group_box.setLayout(form_layout)

        self.input_widgets.append({
            'index': index,
            'lon_input': lon_input,
            'lat_input': lat_input
        })

        return group_box

    def on_calibrate(self):
        try:
            gps_coords = self._collect_gps_coordinates()
        except ValueError as e:
            QMessageBox.warning(self, "Input Error", str(e))
            return

        for i, gps in enumerate(gps_coords):
            self.calibration_points[i]['gps'] = gps

        self.result = self.calibration_points
        self.show_success_message()

    def _collect_gps_coordinates(self) -> List[List[float]]:
        gps_coords = []

        for widget_info in self.input_widgets:
            lon_text = widget_info['lon_input'].text().strip()
            lat_text = widget_info['lat_input'].text().strip()

            if not lon_text or not lat_text:
                point_name = self.calibration_points[widget_info['index']]['name']
                raise ValueError(f"{_display_calibration_point_name(point_name)} longitude and latitude cannot be empty")

            try:
                lon = float(lon_text)
                lat = float(lat_text)
            except ValueError:
                point_name = self.calibration_points[widget_info['index']]['name']
                raise ValueError(f"{_display_calibration_point_name(point_name)} longitude or latitude format is invalid")

            if not (-180 <= lon <= 180):
                point_name = self.calibration_points[widget_info['index']]['name']
                raise ValueError(f"{_display_calibration_point_name(point_name)} longitude is out of range (-180 ~ 180)")

            if not (-90 <= lat <= 90):
                point_name = self.calibration_points[widget_info['index']]['name']
                raise ValueError(f"{_display_calibration_point_name(point_name)} latitude is out of range (-90 ~ 90)")

            gps_coords.append([lon, lat])

        if len(set(map(tuple, gps_coords))) < len(gps_coords):
            raise ValueError("Duplicate GPS coordinates detected. Check the input.")

        return gps_coords

    def show_success_message(self):
        from scheduling.coordinate_transformer import CoordinateTransformer

        transformer = CoordinateTransformer()

        try:
            result = transformer.calibrate_from_five_points(self.calibration_points)

            result_text = "GPS calibration successful.\n\n"
            result_text += "Scale Information:\n"
            result_text += f"  Meters per pixel: {result['scale_info']['meters_per_pixel']:.4f} m\n"
            result_text += f"  Pixels per meter: {result['scale_info']['pixels_per_meter']:.4f} px\n\n"

            result_text += "Accuracy Assessment:\n"
            result_text += f"  Average error: {result['accuracy']['mean_error_meters']:.2f} m\n"
            result_text += f"  Maximum error: {result['accuracy']['max_error_meters']:.2f} m\n"
            result_text += f"  Minimum error: {result['accuracy']['min_error_meters']:.2f} m\n"
            result_text += f"  Standard deviation: {result['accuracy']['std_error_meters']:.2f} m\n"

            self.result_text.setText(result_text)
            self.result_text.setVisible(True)

            self.calibrate_button.setText("OK")
            self.calibrate_button.clicked.disconnect()
            self.calibrate_button.clicked.connect(self.accept)

            self.adjustSize()

        except Exception as e:
            import traceback
            traceback.print_exc()
            QMessageBox.critical(self, "Calibration Failed", f"An error occurred during calibration：\n{str(e)}")

    def get_calibration_result(self) -> List[Dict]:
        return self.result
