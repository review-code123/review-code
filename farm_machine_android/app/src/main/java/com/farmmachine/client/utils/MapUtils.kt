package com.farmmachine.client.utils

import com.amap.api.maps.model.LatLng
import com.amap.api.maps.model.LatLngBounds
import com.farmmachine.client.data.model.PathPoint
import com.farmmachine.client.data.model.Position





object MapUtils {





    fun positionToLatLng(position: Position): LatLng {

        val (gcjLon, gcjLat) = CoordinateConverter.wgs84ToGcj02(
            position.longitude,
            position.latitude
        )
        return LatLng(gcjLat, gcjLon)
    }





    fun pathPointToLatLng(pathPoint: PathPoint): LatLng {

        val (gcjLon, gcjLat) = CoordinateConverter.wgs84ToGcj02(
            pathPoint.longitude,
            pathPoint.latitude
        )
        return LatLng(gcjLat, gcjLon)
    }




    fun pathPointsToLatLngs(pathPoints: List<PathPoint>): List<LatLng> {
        return pathPoints.map { pathPointToLatLng(it) }
    }





    fun calculateBounds(pathPoints: List<PathPoint>): LatLngBounds? {
        if (pathPoints.isEmpty()) return null

        val builder = LatLngBounds.Builder()
        pathPoints.forEach { point ->
            builder.include(pathPointToLatLng(point))
        }
        return builder.build()
    }




    fun calculateBoundsWithPosition(
        pathPoints: List<PathPoint>,
        currentPosition: Position?
    ): LatLngBounds? {
        if (pathPoints.isEmpty() && currentPosition == null) return null

        val builder = LatLngBounds.Builder()


        pathPoints.forEach { point ->
            builder.include(pathPointToLatLng(point))
        }


        currentPosition?.let {
            if (it.isValid()) {
                builder.include(positionToLatLng(it))
            }
        }

        return builder.build()
    }





    fun calculateDistance(lat1: Double, lon1: Double, lat2: Double, lon2: Double): Double {
        val earthRadius = 6371000.0

        val dLat = Math.toRadians(lat2 - lat1)
        val dLon = Math.toRadians(lon2 - lon1)

        val a = Math.sin(dLat / 2) * Math.sin(dLat / 2) +
                Math.cos(Math.toRadians(lat1)) * Math.cos(Math.toRadians(lat2)) *
                Math.sin(dLon / 2) * Math.sin(dLon / 2)

        val c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a))

        return earthRadius * c
    }




    fun calculatePathLength(pathPoints: List<PathPoint>): Double {
        if (pathPoints.size < 2) return 0.0

        var totalDistance = 0.0
        for (i in 0 until pathPoints.size - 1) {
            val p1 = pathPoints[i]
            val p2 = pathPoints[i + 1]
            totalDistance += calculateDistance(p1.latitude, p1.longitude, p2.latitude, p2.longitude)
        }

        return totalDistance
    }




    fun formatDistance(meters: Double): String {
        return when {
            meters < 1000 -> String.format("%.0f m", meters)
            else -> String.format("%.2f km", meters / 1000)
        }
    }




    fun formatCoordinate(value: Double): String {
        return String.format("%.6f", value)
    }
}
