package com.farmmachine.client.ui.settings

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.LiveData
import androidx.lifecycle.MutableLiveData
import com.farmmachine.client.data.repository.SettingsRepository

class SettingsViewModel(application: Application) : AndroidViewModel(application) {

    private val settingsRepository = SettingsRepository(application)

    private val _machineId = MutableLiveData<String>()
    val machineId: LiveData<String> = _machineId

    private val _machineType = MutableLiveData<String>()
    val machineType: LiveData<String> = _machineType

    private val _serverUrl = MutableLiveData<String>()
    val serverUrl: LiveData<String> = _serverUrl

    private val _playbackMode = MutableLiveData<Boolean>()
    val playbackMode: LiveData<Boolean> = _playbackMode

    private val _playbackSpeed = MutableLiveData<Float>()
    val playbackSpeed: LiveData<Float> = _playbackSpeed


    private val _saveResult = MutableLiveData<Boolean>()
    val saveResult: LiveData<Boolean> = _saveResult

    init {
        loadSettings()
    }

    fun loadSettings() {
        _machineId.value = settingsRepository.getMachineId()
        _machineType.value = settingsRepository.getMachineType()
        _serverUrl.value = settingsRepository.getServerUrl()
        _playbackMode.value = settingsRepository.getPlaybackMode()
        _playbackSpeed.value = settingsRepository.getPlaybackSpeed()
    }

    fun saveMachineConfig(machineId: String, machineType: String, serverUrl: String) {
        if (machineId.isBlank() || machineType.isBlank()) {
            _saveResult.value = false
            return
        }

        if (serverUrl.isEmpty()) {
            _saveResult.value = false
            return
        }

        settingsRepository.saveMachineId(machineId)
        settingsRepository.saveMachineType(machineType)
        settingsRepository.saveServerUrl(serverUrl)

        _machineId.value = machineId
        _machineType.value = machineType
        _serverUrl.value = serverUrl

        _saveResult.value = true
    }

    fun savePlaybackMode(playbackMode: Boolean) {
        settingsRepository.savePlaybackMode(playbackMode)
        _playbackMode.value = playbackMode
    }

    fun savePlaybackSpeed(playbackSpeed: Float) {
        settingsRepository.savePlaybackSpeed(playbackSpeed)
        _playbackSpeed.value = playbackSpeed
    }

    fun isConfigured(): Boolean {
        return settingsRepository.isConfigured()
    }
}
