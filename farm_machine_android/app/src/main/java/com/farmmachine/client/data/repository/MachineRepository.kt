package com.farmmachine.client.data.repository

import com.farmmachine.client.service.StateManager
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow

object MachineRepository {
    data class Session(val state: StateManager, val routePlayback: Boolean)

    private val active = MutableStateFlow<Session?>(null)
    val session = active.asStateFlow()

    fun attach(state: StateManager, routePlayback: Boolean) {
        active.value = Session(state, routePlayback)
    }

    fun detach(state: StateManager) {
        val current = active.value ?: return
        if (current.state === state) active.compareAndSet(current, null)
    }
}
