package com.farmmachine.client.utils

import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt











object CoordinateConverter {


    private const val A = 6378245.0
    private const val EE = 0.00669342162296594323





    private fun isInChina(longitude: Double, latitude: Double): Boolean {
        return longitude in 72.004..137.8347 && latitude in 0.8293..55.8271
    }




    private fun transformLatitude(x: Double, y: Double): Double {
        var ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * sqrt(abs(x))
        ret += (20.0 * sin(6.0 * x * Math.PI) + 20.0 * sin(2.0 * x * Math.PI)) * 2.0 / 3.0
        ret += (20.0 * sin(y * Math.PI) + 40.0 * sin(y / 3.0 * Math.PI)) * 2.0 / 3.0
        ret += (160.0 * sin(y / 12.0 * Math.PI) + 320.0 * sin(y * Math.PI / 30.0)) * 2.0 / 3.0
        return ret
    }




    private fun transformLongitude(x: Double, y: Double): Double {
        var ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * sqrt(abs(x))
        ret += (20.0 * sin(6.0 * x * Math.PI) + 20.0 * sin(2.0 * x * Math.PI)) * 2.0 / 3.0
        ret += (20.0 * sin(x * Math.PI) + 40.0 * sin(x / 3.0 * Math.PI)) * 2.0 / 3.0
        ret += (150.0 * sin(x / 12.0 * Math.PI) + 300.0 * sin(x / 30.0 * Math.PI)) * 2.0 / 3.0
        return ret
    }








    fun wgs84ToGcj02(wgsLongitude: Double, wgsLatitude: Double): Pair<Double, Double> {

        if (!isInChina(wgsLongitude, wgsLatitude)) {
            return Pair(wgsLongitude, wgsLatitude)
        }

        var dLat = transformLatitude(wgsLongitude - 105.0, wgsLatitude - 35.0)
        var dLon = transformLongitude(wgsLongitude - 105.0, wgsLatitude - 35.0)

        val radLat = wgsLatitude / 180.0 * Math.PI
        var magic = sin(radLat)
        magic = 1 - EE * magic * magic
        val sqrtMagic = sqrt(magic)

        dLat = (dLat * 180.0) / ((A * (1 - EE)) / (magic * sqrtMagic) * Math.PI)
        dLon = (dLon * 180.0) / (A / sqrtMagic * cos(radLat) * Math.PI)

        val gcjLongitude = wgsLongitude + dLon
        val gcjLatitude = wgsLatitude + dLat

        return Pair(gcjLongitude, gcjLatitude)
    }









    fun gcj02ToWgs84(gcjLongitude: Double, gcjLatitude: Double): Pair<Double, Double> {

        if (!isInChina(gcjLongitude, gcjLatitude)) {
            return Pair(gcjLongitude, gcjLatitude)
        }


        var wgsLongitude = gcjLongitude
        var wgsLatitude = gcjLatitude


        for (i in 0 until 10) {
            val (tempGcjLon, tempGcjLat) = wgs84ToGcj02(wgsLongitude, wgsLatitude)
            val dLon = tempGcjLon - gcjLongitude
            val dLat = tempGcjLat - gcjLatitude

            wgsLongitude -= dLon
            wgsLatitude -= dLat


            if (abs(dLon) < 1e-9 && abs(dLat) < 1e-9) {
                break
            }
        }

        return Pair(wgsLongitude, wgsLatitude)
    }





    fun calculateDistance(lon1: Double, lat1: Double, lon2: Double, lat2: Double): Double {
        val earthRadius = 6371000.0

        val dLat = Math.toRadians(lat2 - lat1)
        val dLon = Math.toRadians(lon2 - lon1)

        val a = sin(dLat / 2) * sin(dLat / 2) +
                cos(Math.toRadians(lat1)) * cos(Math.toRadians(lat2)) *
                sin(dLon / 2) * sin(dLon / 2)

        val c = 2 * kotlin.math.atan2(sqrt(a), sqrt(1 - a))

        return earthRadius * c
    }
}
