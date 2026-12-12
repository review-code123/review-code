package com.farmmachine.client

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.os.Build
import com.amap.api.maps.MapsInitializer
import com.farmmachine.client.utils.Constants

class FarmMachineApplication : Application() {

    override fun onCreate() {
        super.onCreate()

        try {

            MapsInitializer.updatePrivacyShow(this, true, true)

            MapsInitializer.updatePrivacyAgree(this, true)
        } catch (e: Exception) {
            android.util.Log.e("FarmMachineApp", "高德地图隐私合规设置失败", e)
        }

        createNotificationChannel()
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                Constants.SERVICE_CHANNEL_ID,
                Constants.SERVICE_CHANNEL_NAME,
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Farm Machine Client background service notification"
            }

            val notificationManager = getSystemService(NotificationManager::class.java)
            notificationManager.createNotificationChannel(channel)
        }
    }
}
