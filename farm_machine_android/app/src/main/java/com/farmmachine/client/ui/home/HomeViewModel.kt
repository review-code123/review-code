package com.farmmachine.client.ui.home

import android.app.Application
import android.content.Context
import android.content.Intent
import androidx.core.content.ContextCompat
import kotlinx.coroutines.Job
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.LiveData
import androidx.lifecycle.MutableLiveData
import androidx.lifecycle.viewModelScope
import com.farmmachine.client.data.local.PreferencesManager
import com.farmmachine.client.service.ConnectionStateManager
import com.farmmachine.client.service.FarmMachineService
import com.farmmachine.client.service.StateManager
import com.farmmachine.client.utils.Constants
import kotlinx.coroutines.launch

class HomeViewModel(application: Application) : AndroidViewModel(application) {

    private val prefsManager = PreferencesManager(application)


    private var farmMachineService: FarmMachineService? = null
    private var stateManager: StateManager? = null


    val isConnected: LiveData<Boolean> = ConnectionStateManager.isConnected
    private var observation: Job? = null

    private val _connectionError = MutableLiveData<String?>()
    val connectionError: LiveData<String?> = _connectionError

    private val _machineStatus = MutableLiveData<String>("Offline")
    val machineStatus: LiveData<String> = _machineStatus

    private val _fuelLevel = MutableLiveData<Float>(-1f)
    val fuelLevel: LiveData<Float> = _fuelLevel

    private val _isPlaybackMode = MutableLiveData<Boolean>(false)
    val isPlaybackMode: LiveData<Boolean> = _isPlaybackMode

    private val _currentTaskDescription = MutableLiveData<String>("No Task")
    val currentTaskDescription: LiveData<String> = _currentTaskDescription

    private val _machineParamsDescription = MutableLiveData<String>("No Parameters")
    val machineParamsDescription: LiveData<String> = _machineParamsDescription

    fun connect(context: Context): Boolean {
        if (prefsManager.getMachineId().isBlank() || prefsManager.getMachineType().isBlank() ||
            prefsManager.getServerUrl().isBlank()) {
            _connectionError.value = "Set the machine ID, type and server address before connecting."
            return false
        }
        _connectionError.value = null
        val service = Intent(context, FarmMachineService::class.java)
        ContextCompat.startForegroundService(context, service)
        return true
    }

    fun onServiceConnected(service: FarmMachineService) {
        observation?.cancel()
        farmMachineService = service
        stateManager = service.getStateManager()
        _isPlaybackMode.value = service.routePlayback
        val manager = service.getStateManager()
        observation = viewModelScope.launch {
            launch {
                service.connectionError.collect { error -> _connectionError.postValue(error) }
            }
            launch {
                manager.machineState.collect { state ->
                    _machineStatus.postValue(state.status.displayName)

                    _fuelLevel.postValue(if (manager.hasFuelReading) state.fuelLevel else -1f)
                }
            }

            launch {

                manager.currentTask.collect { task ->
                    val description = task?.let {

                        val taskTypesInChinese = Constants.translateTaskTypes(it.taskType)

                        "$taskTypesInChinese - Plot ${it.plotId}"
                    } ?: "No Task"
                    _currentTaskDescription.postValue(description)
                }
            }

            launch {

                manager.machineParams.collect { params ->
                    val description = if (params != null) {
                        val relevantParams = params.getRelevantParams()
                        if (relevantParams.isEmpty()) {
                            "No Parameters"
                        } else {
                            relevantParams.joinToString("\n") { "${it.first}: ${it.second}" }
                        }
                    } else {
                        "No Parameters"
                    }
                    _machineParamsDescription.postValue(description)
                }
            }
        }
    }

    fun detachService() {
        observation?.cancel()
        observation = null
        farmMachineService = null
        stateManager = null
        _isPlaybackMode.value = false
        _fuelLevel.value = -1f
        _machineStatus.value = "Offline"
        _currentTaskDescription.value = "No Task"
        _machineParamsDescription.value = "No Parameters"
        ConnectionStateManager.setConnected(false)
    }

    fun disconnect() {
        farmMachineService?.getWebSocketClient()?.disconnect()
        detachService()
    }

    fun recordDeviceFuel(level: Float) {
        val service = farmMachineService ?: return
        service.recordDeviceFuel(level)
        _fuelLevel.value = level
    }

    fun updatePlaybackFuelLevel(level: Float) {
        if (_isPlaybackMode.value == true) {


            stateManager?.updateFuelLevel(level)
        }
    }
}
