package com.farmmachine.client.ui.map

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.Color
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.location.LocationManager
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.core.content.ContextCompat
import androidx.fragment.app.Fragment
import androidx.lifecycle.ViewModelProvider
import com.amap.api.maps.AMap
import com.amap.api.maps.CameraUpdateFactory
import com.amap.api.maps.MapView
import com.amap.api.maps.model.*
import com.farmmachine.client.R
import com.farmmachine.client.data.model.PathPoint
import com.farmmachine.client.data.model.Position
import com.farmmachine.client.utils.MapUtils
import com.farmmachine.client.utils.PermissionHelper
import com.google.android.material.floatingactionbutton.FloatingActionButton
import kotlin.math.abs

class MapFragment : Fragment() {

    private lateinit var viewModel: MapViewModel
    private lateinit var mapView: MapView
    private var aMap: AMap? = null

    private lateinit var cardGpsInfo: com.google.android.material.card.MaterialCardView
    private lateinit var tvCoordinates: TextView
    private lateinit var tvPathInfo: TextView
    private lateinit var tvTaskProgress: TextView
    private lateinit var progressBarTask: ProgressBar
    private lateinit var fabLocation: FloatingActionButton
    private lateinit var fabMapType: FloatingActionButton
    private lateinit var fabFitBounds: FloatingActionButton
    private lateinit var fabToggleGps: FloatingActionButton
    private lateinit var fabTogglePoi: FloatingActionButton
    private lateinit var fabRotateMode: FloatingActionButton

    private var currentMarker: Marker? = null
    private var pathPolyline: Polyline? = null
    private val pathMarkers = mutableListOf<Marker>()

    private var isSatelliteMap = true
    private var currentPathPoints: List<PathPoint> = emptyList()
    private var currentPosition: Position? = null
    private var isWaitingForLocation = true
    private var isFirstLocation = true
    private var isGpsInfoVisible = true
    private var isPoiVisible = true
    private var isRotateMode = false

    private var sensorManager: SensorManager? = null
    private var rotationSensor: Sensor? = null
    private var currentBearing = 0f
    private var rotationReliable = true

    private val sensorEventListener = object : SensorEventListener {
        override fun onSensorChanged(event: SensorEvent?) {
            if (event?.sensor?.type == Sensor.TYPE_ROTATION_VECTOR && isRotateMode && rotationReliable) {

                val rotationMatrix = FloatArray(9)
                val orientationAngles = FloatArray(3)

                SensorManager.getRotationMatrixFromVector(rotationMatrix, event.values)
                SensorManager.getOrientation(rotationMatrix, orientationAngles)

                val azimuth = Math.toDegrees(orientationAngles[0].toDouble()).toFloat()

                updateMapBearing(azimuth)
            }
        }

        override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {
            if (sensor?.type == Sensor.TYPE_ROTATION_VECTOR) {
                rotationReliable = accuracy != SensorManager.SENSOR_STATUS_UNRELIABLE
            }
        }
    }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View? {
        val view = inflater.inflate(R.layout.fragment_map, container, false)

        mapView = view.findViewById(R.id.map_view)
        mapView.onCreate(savedInstanceState)

        return view
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)

        viewModel = ViewModelProvider(this)[MapViewModel::class.java]

        cardGpsInfo = view.findViewById(R.id.card_gps_info)
        tvCoordinates = view.findViewById(R.id.tv_coordinates)
        tvPathInfo = view.findViewById(R.id.tv_path_info)
        tvTaskProgress = view.findViewById(R.id.tv_task_progress)
        progressBarTask = view.findViewById(R.id.progress_bar_task)
        fabLocation = view.findViewById(R.id.fab_location)
        fabMapType = view.findViewById(R.id.fab_map_type)
        fabFitBounds = view.findViewById(R.id.fab_fit_bounds)
        fabToggleGps = view.findViewById(R.id.fab_toggle_gps)
        fabTogglePoi = view.findViewById(R.id.fab_toggle_poi)
        fabRotateMode = view.findViewById(R.id.fab_rotate_mode)

        sensorManager = requireContext().getSystemService(Context.SENSOR_SERVICE) as? SensorManager
        rotationSensor = sensorManager?.getDefaultSensor(Sensor.TYPE_ROTATION_VECTOR)

        checkLocationPermissionAndGPS()

        initMap()

        setupButtons()

        observeViewModel()
    }

    private fun checkLocationPermissionAndGPS() {
        val hasPermission = PermissionHelper.hasLocationPermission(requireContext())
        val isGPSEnabled = isGPSEnabled()

        if (!hasPermission) {
            android.util.Log.w("MapFragment", "位置权限未授予")
            Toast.makeText(requireContext(), "Location permission is required to show the current position", Toast.LENGTH_LONG).show()
        }

        if (!isGPSEnabled) {
            android.util.Log.w("MapFragment", "GPS未开启")
            Toast.makeText(requireContext(), "GPS is disabled. Current position cannot be obtained.", Toast.LENGTH_LONG).show()
        }
    }

    private fun isGPSEnabled(): Boolean {
        val locationManager = requireContext().getSystemService(Context.LOCATION_SERVICE) as? LocationManager
        return locationManager?.isProviderEnabled(LocationManager.GPS_PROVIDER) == true ||
                locationManager?.isProviderEnabled(LocationManager.NETWORK_PROVIDER) == true
    }

    private fun initMap() {
        aMap = mapView.map

        aMap?.let { map ->

            val uiSettings = map.uiSettings
            uiSettings.isZoomControlsEnabled = false
            uiSettings.isCompassEnabled = true
            uiSettings.isScaleControlsEnabled = true
            uiSettings.isMyLocationButtonEnabled = false

            map.mapType = AMap.MAP_TYPE_SATELLITE

            map.moveCamera(CameraUpdateFactory.newLatLngZoom(
                LatLng(35.0, 105.0), 4f
            ))

            try {
                map.isMyLocationEnabled = true
                map.myLocationStyle = MyLocationStyle().apply {
                    myLocationType(MyLocationStyle.LOCATION_TYPE_LOCATION_ROTATE_NO_CENTER)
                    strokeColor(Color.argb(0, 0, 0, 0))
                    radiusFillColor(Color.argb(0, 0, 0, 0))
                }
            } catch (e: Exception) {
                android.util.Log.e("MapFragment", "启用定位图层失败", e)
            }

            map.setOnMapLoadedListener {

                if (currentPathPoints.isNotEmpty()) {
                    updatePathOnMap(currentPathPoints)
                }

                currentPosition?.let { pos ->
                    if (pos.isValid()) {
                        updateCurrentPositionMarker(pos)
                    }
                }
            }

        } ?: run {
            android.util.Log.e("MapFragment", "地图实例为null")
            Toast.makeText(requireContext(), "Map initialization failed", Toast.LENGTH_SHORT).show()
        }
    }

    private fun setupButtons() {

        fabLocation.setOnClickListener {
            locateToCurrentPosition()
        }

        fabMapType.setOnClickListener {
            toggleMapType()
        }

        fabFitBounds.setOnClickListener {
            fitPathBounds()
        }

        fabToggleGps.setOnClickListener {
            toggleGpsInfo()
        }

        fabTogglePoi.setOnClickListener {
            togglePoiDisplay()
        }

        fabRotateMode.setOnClickListener {
            toggleRotateMode()
        }
    }

    private fun observeViewModel() {

        viewModel.routePlayback.observe(viewLifecycleOwner) {
            updateCoordinates()
            currentPosition?.let { position -> updateCurrentPositionMarker(position) }
        }

        viewModel.longitude.observe(viewLifecycleOwner) { _ ->
            updateCoordinates()
        }

        viewModel.latitude.observe(viewLifecycleOwner) { _ ->
            updateCoordinates()
        }

        viewModel.currentPosition.observe(viewLifecycleOwner) { position ->
            currentPosition = position

            if (position.isValid()) {
                isWaitingForLocation = false
                updateCurrentPositionMarker(position)

                if (isFirstLocation) {
                    isFirstLocation = false
                    aMap?.let { map ->
                        try {
                            map.animateCamera(CameraUpdateFactory.newLatLngZoom(
                                MapUtils.positionToLatLng(position), 16f
                            ))
                        } catch (e: Exception) {
                            android.util.Log.e("MapFragment", "首次定位移动地图失败", e)
                        }
                    }
                }
            } else {
                isWaitingForLocation = true
                isFirstLocation = true
                currentMarker?.remove()
                currentMarker = null
                tvCoordinates.text = "Waiting for position"
            }
        }

        viewModel.pathPoints.observe(viewLifecycleOwner) { pathPoints ->
            currentPathPoints = pathPoints

            updatePathOnMap(pathPoints)
            if (pathPoints.isEmpty()) progressBarTask.progress = 0
            updatePathInfo(pathPoints)
        }

        viewModel.taskProgress.observe(viewLifecycleOwner) { progress ->

            if (currentPathPoints.isNotEmpty()) {
                progressBarTask.progress = progress.toInt()
                updatePathInfoWithProgress(progress)
            }
        }
    }

    private fun updateCoordinates() {
        if (viewModel.currentPosition.value?.isValid() != true) {
            tvCoordinates.text = "Waiting for position"
            return
        }
        val longitude = viewModel.longitude.value ?: 0.0
        val latitude = viewModel.latitude.value ?: 0.0
        val source = if (viewModel.routePlayback.value == true) "Route playback" else "GPS"
        tvCoordinates.text = "$source: (${MapUtils.formatCoordinate(longitude)}, ${MapUtils.formatCoordinate(latitude)})"
    }

    private fun updateCurrentPositionMarker(position: Position) {
        if (!position.isValid()) return

        aMap?.let { map ->
            try {
                val latLng = MapUtils.positionToLatLng(position)

                currentMarker?.remove()

                currentMarker = map.addMarker(MarkerOptions().apply {
                    position(latLng)
                    title(if (viewModel.routePlayback.value == true) "Route playback" else "GPS position")
                    icon(BitmapDescriptorFactory.defaultMarker(BitmapDescriptorFactory.HUE_AZURE))
                })
            } catch (e: Exception) {
                android.util.Log.e("MapFragment", "更新位置标记错误", e)
            }
        }
    }

    private fun updatePathOnMap(pathPoints: List<PathPoint>) {
        aMap?.let { map ->
            try {

                pathPolyline?.remove()
                pathMarkers.forEach { it.remove() }
                pathMarkers.clear()

                if (pathPoints.isEmpty()) {
                    pathPolyline = null
                    return
                }

                val latLngs = MapUtils.pathPointsToLatLngs(pathPoints)

                pathPolyline = map.addPolyline(PolylineOptions().apply {
                    addAll(latLngs)
                    width(10f)
                    color(Color.BLUE)
                })

                if (pathPoints.isNotEmpty()) {
                    val startPoint = pathPoints.first()
                    val startMarker = map.addMarker(MarkerOptions().apply {
                        position(MapUtils.pathPointToLatLng(startPoint))
                        title("Start")
                        icon(BitmapDescriptorFactory.defaultMarker(BitmapDescriptorFactory.HUE_GREEN))
                    })
                    pathMarkers.add(startMarker)
                }

                if (pathPoints.size > 1) {
                    val endPoint = pathPoints.last()
                    val endMarker = map.addMarker(MarkerOptions().apply {
                        position(MapUtils.pathPointToLatLng(endPoint))
                        title("End")
                        icon(BitmapDescriptorFactory.defaultMarker(BitmapDescriptorFactory.HUE_RED))
                    })
                    pathMarkers.add(endMarker)
                }

                fitPathBounds()
            } catch (e: Exception) {
                android.util.Log.e("MapFragment", "更新路径错误", e)
                Toast.makeText(requireContext(), "Failed to draw route: ${e.message}", Toast.LENGTH_SHORT).show()
            }
        } ?: run {
            android.util.Log.e("MapFragment", "地图实例为null，无法更新路径")
        }
    }

    private fun updatePathInfo(pathPoints: List<PathPoint>) {
        if (pathPoints.isEmpty()) {
            tvPathInfo.text = getString(R.string.no_path)
            tvTaskProgress.visibility = View.GONE
            progressBarTask.visibility = View.GONE
        } else {
            val distance = MapUtils.calculatePathLength(pathPoints)
            tvPathInfo.text = "Route Points: ${pathPoints.size}, Total Length: ${MapUtils.formatDistance(distance)}"
            tvTaskProgress.text = "Task Progress: 0.0%"
            tvTaskProgress.visibility = View.VISIBLE
            progressBarTask.visibility = View.VISIBLE
        }
    }

    private fun updatePathInfoWithProgress(progress: Float) {

        if (currentPathPoints.isEmpty()) {
            return
        }

        tvTaskProgress.text = "Task Progress: ${String.format("%.1f", progress)}%"

    }

    private fun locateToCurrentPosition() {
        currentPosition?.let { position ->
            if (position.isValid()) {
                aMap?.let { map ->
                    try {
                        map.animateCamera(CameraUpdateFactory.newLatLngZoom(
                            MapUtils.positionToLatLng(position), 16f
                        ))
                        Toast.makeText(requireContext(), "Located current position", Toast.LENGTH_SHORT).show()
                    } catch (e: Exception) {
                        android.util.Log.e("MapFragment", "定位到当前位置错误", e)
                        Toast.makeText(requireContext(), "Location failed", Toast.LENGTH_SHORT).show()
                    }
                } ?: run {
                    Toast.makeText(requireContext(), "Map is not initialized", Toast.LENGTH_SHORT).show()
                }
            } else {

                if (isWaitingForLocation) {
                    Toast.makeText(requireContext(), "Getting GPS location. Please wait...", Toast.LENGTH_LONG).show()
                } else {
                    Toast.makeText(requireContext(), "Current position is invalid. Please check whether GPS is enabled.", Toast.LENGTH_LONG).show()
                }
            }
        } ?: run {
            Toast.makeText(requireContext(), "Getting GPS location. Please wait...", Toast.LENGTH_LONG).show()
        }
    }

    private fun toggleMapType() {
        aMap?.let { map ->
            try {
                isSatelliteMap = !isSatelliteMap
                map.mapType = if (isSatelliteMap) {
                    AMap.MAP_TYPE_SATELLITE
                } else {
                    AMap.MAP_TYPE_NORMAL
                }

                val typeName = if (isSatelliteMap) "Satellite Map" else "Standard Map"
                Toast.makeText(requireContext(), "Switched to $typeName", Toast.LENGTH_SHORT).show()
            } catch (e: Exception) {
                android.util.Log.e("MapFragment", "切换地图类型错误", e)
                Toast.makeText(requireContext(), "Failed to switch map type", Toast.LENGTH_SHORT).show()
            }
        } ?: run {
            Toast.makeText(requireContext(), "Map is not initialized", Toast.LENGTH_SHORT).show()
        }
    }

    private fun fitPathBounds() {
        aMap?.let { map ->
            try {
                val bounds = MapUtils.calculateBoundsWithPosition(currentPathPoints, currentPosition)
                bounds?.let {
                    map.animateCamera(CameraUpdateFactory.newLatLngBounds(it, 100))
                } ?: run {
                    Toast.makeText(requireContext(), "No route data", Toast.LENGTH_SHORT).show()
                }
            } catch (e: Exception) {
                android.util.Log.e("MapFragment", "适应路径范围错误", e)
                Toast.makeText(requireContext(), "Failed to adjust view", Toast.LENGTH_SHORT).show()
            }
        } ?: run {
            Toast.makeText(requireContext(), "Map is not initialized", Toast.LENGTH_SHORT).show()
        }
    }

    private fun toggleGpsInfo() {
        isGpsInfoVisible = !isGpsInfoVisible

        if (isGpsInfoVisible) {

            cardGpsInfo.visibility = View.VISIBLE
            fabToggleGps.setImageResource(android.R.drawable.ic_menu_view)
            Toast.makeText(requireContext(), "Coordinates shown", Toast.LENGTH_SHORT).show()
        } else {

            cardGpsInfo.visibility = View.GONE
            fabToggleGps.setImageResource(android.R.drawable.ic_menu_close_clear_cancel)
            Toast.makeText(requireContext(), "Coordinates hidden", Toast.LENGTH_SHORT).show()
        }
    }

    private fun togglePoiDisplay() {
        aMap?.let { map ->
            try {
                isPoiVisible = !isPoiVisible

                map.showMapText(isPoiVisible)

                if (isPoiVisible) {
                    fabTogglePoi.setImageResource(android.R.drawable.ic_menu_info_details)
                    Toast.makeText(requireContext(), "POI names shown", Toast.LENGTH_SHORT).show()
                } else {
                    fabTogglePoi.setImageResource(android.R.drawable.ic_menu_close_clear_cancel)
                    Toast.makeText(requireContext(), "POI names hidden", Toast.LENGTH_SHORT).show()
                }

            } catch (e: Exception) {
                android.util.Log.e("MapFragment", "切换地点名称显示错误", e)
                Toast.makeText(requireContext(), "Failed to toggle POI names", Toast.LENGTH_SHORT).show()
            }
        } ?: run {
            Toast.makeText(requireContext(), "Map is not initialized", Toast.LENGTH_SHORT).show()
        }
    }

    private fun updateLocationStyle(rotateIcon: Boolean) {
        aMap?.let { map ->
            try {

                map.isMyLocationEnabled = false

                map.myLocationStyle = MyLocationStyle().apply {
                    if (rotateIcon) {

                        myLocationType(MyLocationStyle.LOCATION_TYPE_LOCATION_ROTATE_NO_CENTER)
                    } else {

                        myLocationType(MyLocationStyle.LOCATION_TYPE_FOLLOW_NO_CENTER)
                    }
                    strokeColor(Color.argb(0, 0, 0, 0))
                    radiusFillColor(Color.argb(0, 0, 0, 0))
                }

                map.isMyLocationEnabled = true

            } catch (e: Exception) {
                android.util.Log.e("MapFragment", "更新定位图层样式错误", e)
            }
        }
    }

    private fun toggleRotateMode() {
        isRotateMode = !isRotateMode

        if (isRotateMode) {

            rotationSensor?.let { sensor ->

                resetMapBearing()

                updateLocationStyle(false)

                sensorManager?.registerListener(
                    sensorEventListener,
                    sensor,
                    SensorManager.SENSOR_DELAY_UI
                )
                fabRotateMode.setImageResource(android.R.drawable.ic_menu_rotate)
                Toast.makeText(requireContext(), "Map rotation mode enabled", Toast.LENGTH_SHORT).show()
            } ?: run {
                isRotateMode = false
                Toast.makeText(requireContext(), "This device does not support the rotation sensor", Toast.LENGTH_SHORT).show()
                android.util.Log.w("MapFragment", "设备不支持旋转传感器")
            }
        } else {

            sensorManager?.unregisterListener(sensorEventListener)

            resetMapBearing()

            updateLocationStyle(true)
            fabRotateMode.setImageResource(android.R.drawable.ic_menu_compass)
            Toast.makeText(requireContext(), "Map rotation mode disabled", Toast.LENGTH_SHORT).show()
        }
    }

    private fun updateMapBearing(bearing: Float) {
        val map = aMap ?: return
        try {

            val angleDiff = abs(bearing - currentBearing)
            if (angleDiff > 1f) {
                currentBearing = bearing
                map.animateCamera(CameraUpdateFactory.changeBearing(bearing))
            }
        } catch (e: Exception) {
            android.util.Log.e("MapFragment", "更新地图旋转角度错误", e)
        }
    }

    private fun resetMapBearing() {
        aMap?.let { map ->
            try {
                currentBearing = 0f
                map.animateCamera(CameraUpdateFactory.changeBearing(0f))
            } catch (e: Exception) {
                android.util.Log.e("MapFragment", "重置地图旋转角度错误", e)
            }
        }
    }

    override fun onResume() {
        super.onResume()
        try {
            mapView.onResume()

            if (isRotateMode) {
                rotationSensor?.let { sensor ->
                    sensorManager?.registerListener(
                        sensorEventListener,
                        sensor,
                        SensorManager.SENSOR_DELAY_UI
                    )
                }
            }
        } catch (e: Exception) {
            android.util.Log.e("MapFragment", "onResume错误", e)
        }
    }

    override fun onPause() {
        super.onPause()
        try {
            mapView.onPause()

            sensorManager?.unregisterListener(sensorEventListener)
        } catch (e: Exception) {
            android.util.Log.e("MapFragment", "onPause错误", e)
        }
    }

    override fun onDestroyView() {
        super.onDestroyView()
        try {

            sensorManager?.unregisterListener(sensorEventListener)

            currentMarker?.remove()
            currentMarker = null

            pathPolyline?.remove()
            pathPolyline = null

            pathMarkers.forEach { it.remove() }
            pathMarkers.clear()

            aMap?.clear()
            aMap = null

        } catch (e: Exception) {
            android.util.Log.e("MapFragment", "onDestroyView清理错误", e)
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        try {
            mapView.onDestroy()
        } catch (e: Exception) {
            android.util.Log.e("MapFragment", "onDestroy错误", e)
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        try {
            mapView.onSaveInstanceState(outState)
        } catch (e: Exception) {
            android.util.Log.e("MapFragment", "onSaveInstanceState错误", e)
        }
    }

    override fun onLowMemory() {
        super.onLowMemory()
        try {
            mapView.onLowMemory()
        } catch (e: Exception) {
            android.util.Log.e("MapFragment", "onLowMemory错误", e)
        }
    }
}
