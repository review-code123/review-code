package com.farmmachine.client.data.repository

import android.content.Context
import com.farmmachine.client.data.local.PreferencesManager

class SettingsRepository(context: Context) {

    private val prefsManager = PreferencesManager(context)

    fun saveMachineId(machineId: String) {
        prefsManager.saveMachineId(machineId)
    }

    fun getMachineId(): String {
        return prefsManager.getMachineId()
    }

    fun saveMachineType(machineType: String) {
        prefsManager.saveMachineType(machineType)
    }

    fun getMachineType(): String {
        return prefsManager.getMachineType()
    }

    fun saveServerUrl(serverUrl: String) {
        prefsManager.saveServerUrl(serverUrl)
    }

    fun getServerUrl(): String {
        return prefsManager.getServerUrl()
    }

    fun savePlaybackMode(isPlayback: Boolean) {
        prefsManager.savePlaybackMode(isPlayback)
    }

    fun getPlaybackMode(): Boolean {
        return prefsManager.getPlaybackMode()
    }

    fun savePlaybackSpeed(speed: Float) {
        prefsManager.savePlaybackSpeed(speed)
    }

    fun getPlaybackSpeed(): Float {
        return prefsManager.getPlaybackSpeed()
    }

    fun clearAll() {
        prefsManager.clear()
    }

    fun isConfigured(): Boolean {
        return getMachineId().isNotBlank() && getMachineType().isNotBlank() && getServerUrl().isNotBlank()
    }
}
