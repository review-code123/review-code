package com.farmmachine.client.service

import android.content.Context
import android.location.Location
import android.util.Log
import com.amap.api.location.AMapLocation
import com.amap.api.location.AMapLocationClient
import com.amap.api.location.AMapLocationClientOption
import com.amap.api.location.AMapLocationListener
import com.farmmachine.client.utils.CoordinateConverter
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow





class AMapLocationService(private val context: Context) {

    private var locationClient: AMapLocationClient? = null
    private var isStarted = false




    fun getLocationUpdates(): Flow<Location> = callbackFlow {

        try {

            locationClient = AMapLocationClient(context.applicationContext)


            val option = AMapLocationClientOption().apply {

                locationMode = AMapLocationClientOption.AMapLocationMode.Hight_Accuracy


                interval = 1000


                isNeedAddress = false


                isOnceLocation = false


                isMockEnable = false




                httpTimeOut = 30000


                isLocationCacheEnable = false
            }

            locationClient?.setLocationOption(option)


            val locationListener = AMapLocationListener { aMapLocation ->
                if (aMapLocation != null) {
                    when (aMapLocation.errorCode) {
                        0 -> {



                            val location = convertToLocation(aMapLocation)
                            trySend(location)
                        }
                        else -> {

                            Log.e(
                                TAG,
                                "❌ 定位失败: 错误码=${aMapLocation.errorCode}, " +
                                        "错误信息=${aMapLocation.errorInfo}"
                            )
                        }
                    }
                } else {
                    Log.e(TAG, "❌ 定位结果为null")
                }
            }

            locationClient?.setLocationListener(locationListener)


            locationClient?.startLocation()
            isStarted = true

        } catch (e: Exception) {
            Log.e(TAG, "❌ 初始化高德定位服务失败", e)
            close(e)
        }

        awaitClose {
            stopLocation()
        }
    }




    private fun stopLocation() {
        if (isStarted) {
            locationClient?.stopLocation()
            locationClient?.onDestroy()
            locationClient = null
            isStarted = false
        }
    }





    private fun convertToLocation(aMapLocation: AMapLocation): Location {

        val (wgsLongitude, wgsLatitude) = CoordinateConverter.gcj02ToWgs84(
            aMapLocation.longitude,
            aMapLocation.latitude
        )


        return Location("amap").apply {

            latitude = wgsLatitude
            longitude = wgsLongitude
            accuracy = aMapLocation.accuracy
            altitude = aMapLocation.altitude
            bearing = aMapLocation.bearing
            speed = aMapLocation.speed
            time = aMapLocation.time
        }
    }




    private fun getLocationTypeString(locationType: Int): String {
        return when (locationType) {
            AMapLocation.LOCATION_TYPE_GPS -> "GPS"
            AMapLocation.LOCATION_TYPE_SAME_REQ -> "前次定位结果"
            AMapLocation.LOCATION_TYPE_FIX_CACHE -> "缓存"
            AMapLocation.LOCATION_TYPE_WIFI -> "WIFI"
            AMapLocation.LOCATION_TYPE_CELL -> "基站"
            AMapLocation.LOCATION_TYPE_AMAP -> "高德"
            AMapLocation.LOCATION_TYPE_OFFLINE -> "离线"
            else -> "未知($locationType)"
        }
    }

    companion object {
        private const val TAG = "AMapLocationService"
    }
}
