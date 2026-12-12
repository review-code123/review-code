package com.farmmachine.client.utils

object Constants {
    const val PREF_NAME = "farm_machine_prefs"
    const val KEY_MACHINE_ID = "machine_id"
    const val KEY_MACHINE_TYPE = "machine_type"
    const val KEY_SERVER_URL = "server_url"
    const val KEY_PLAYBACK_MODE = "playback_mode"
    const val KEY_PLAYBACK_SPEED = "playback_speed"

    const val DEFAULT_SERVER_URL = ""
    const val DEFAULT_PLAYBACK_SPEED = 1.0f
    const val MIN_PLAYBACK_SPEED = 0.1f
    const val MAX_PLAYBACK_SPEED = 10.0f
    const val DEFAULT_FUEL_CAPACITY = 100f
    const val DEFAULT_WORK_FUEL_RATE = 5f
    const val DEFAULT_ROAD_FUEL_RATE = 8f
    const val DEFAULT_ROAD_SPEED = 25f
    const val SAFE_FUEL_THRESHOLD = 20f
    const val FUEL_LOW_THRESHOLD = 20f
    const val FUEL_CONSUMPTION_RATE = 0.1f

    const val SERVICE_NOTIFICATION_ID = 1001
    const val SERVICE_CHANNEL_ID = "farm_machine_service"
    const val SERVICE_CHANNEL_NAME = "Farm Machine Client Service"

    const val LOCATION_UPDATE_INTERVAL = 1000L
    const val LOCATION_FASTEST_INTERVAL = 500L


    const val GPS_PATH_POINT_THRESHOLD = 15.0
    const val GPS_POSITION_CHECK_INTERVAL = 1000L


    private val TASK_TYPE_MAP = mapOf(
        "tillage" to "Tillage/Ridging",
        "fertilization" to "Fertilization",
        "sowing" to "Sowing",
        "transplanting" to "Transplanting",
        "spraying" to "Spraying",
        "harvesting" to "Harvesting",
        "transport" to "Transport"
    )

    fun translateTaskTypes(taskTypes: List<String>): String {
        return taskTypes.mapNotNull { TASK_TYPE_MAP[it] }.joinToString(", ")
    }
}
