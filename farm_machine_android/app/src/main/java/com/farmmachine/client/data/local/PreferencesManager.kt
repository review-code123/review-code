package com.farmmachine.client.data.local

import android.content.Context
import android.content.SharedPreferences
import com.farmmachine.client.utils.Constants

class PreferencesManager(context: Context) {

    private val prefs: SharedPreferences = context.getSharedPreferences(
        Constants.PREF_NAME,
        Context.MODE_PRIVATE
    )

    fun saveMachineId(machineId: String) {
        prefs.edit().putString(Constants.KEY_MACHINE_ID, machineId).apply()
    }

    fun getMachineId(): String {
        return prefs.getString(Constants.KEY_MACHINE_ID, "") ?: ""
    }

    fun saveMachineType(machineType: String) {
        prefs.edit().putString(Constants.KEY_MACHINE_TYPE, machineType).apply()
    }

    fun getMachineType(): String {
        return prefs.getString(Constants.KEY_MACHINE_TYPE, "") ?: ""
    }

    fun saveServerUrl(serverUrl: String) {
        prefs.edit().putString(Constants.KEY_SERVER_URL, serverUrl).apply()
    }

    fun getServerUrl(): String {
        return prefs.getString(Constants.KEY_SERVER_URL, Constants.DEFAULT_SERVER_URL)
            ?: Constants.DEFAULT_SERVER_URL
    }

    fun savePlaybackMode(isPlayback: Boolean) {
        prefs.edit().putBoolean(Constants.KEY_PLAYBACK_MODE, isPlayback).apply()
    }

    fun getPlaybackMode(): Boolean {
        return prefs.getBoolean(Constants.KEY_PLAYBACK_MODE, false)
    }

    fun savePlaybackSpeed(speed: Float) {
        prefs.edit().putFloat(Constants.KEY_PLAYBACK_SPEED, speed).apply()
    }

    fun getPlaybackSpeed(): Float {
        return prefs.getFloat(Constants.KEY_PLAYBACK_SPEED, Constants.DEFAULT_PLAYBACK_SPEED)
    }

    fun clear() {
        prefs.edit().clear().apply()
    }
}
