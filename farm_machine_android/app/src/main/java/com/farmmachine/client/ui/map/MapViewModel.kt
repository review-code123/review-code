package com.farmmachine.client.ui.map

import androidx.lifecycle.LiveData
import androidx.lifecycle.MutableLiveData
import androidx.lifecycle.ViewModel
import androidx.lifecycle.map
import androidx.lifecycle.viewModelScope
import com.farmmachine.client.data.model.PathPoint
import com.farmmachine.client.data.model.Position
import com.farmmachine.client.data.repository.MachineRepository
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

class MapViewModel : ViewModel() {
    private val _routePlayback = MutableLiveData(false)
    val routePlayback: LiveData<Boolean> = _routePlayback

    private val _currentPosition = MutableLiveData(Position(0.0, 0.0, 0f))
    val currentPosition: LiveData<Position> = _currentPosition

    private val _pathPoints = MutableLiveData<List<PathPoint>>(emptyList())
    val pathPoints: LiveData<List<PathPoint>> = _pathPoints

    private val _taskProgress = MutableLiveData(0f)
    val taskProgress: LiveData<Float> = _taskProgress

    val longitude: LiveData<Double> = currentPosition.map { it.longitude }
    val latitude: LiveData<Double> = currentPosition.map { it.latitude }

    init {
        viewModelScope.launch {
            MachineRepository.session.collectLatest { session ->
                _currentPosition.value = Position(0.0, 0.0, 0f)
                _pathPoints.value = emptyList()
                _taskProgress.value = 0f
                _routePlayback.value = session?.routePlayback ?: false
                if (session == null) return@collectLatest

                coroutineScope {
                    launch {
                        session.state.machineState.collect { _currentPosition.value = it.position }
                    }
                    launch {
                        session.state.pathPoints.collect { _pathPoints.value = it }
                    }
                    launch {
                        session.state.taskProgress.collect { _taskProgress.value = it }
                    }
                }
            }
        }
    }
}
