package com.farmmachine.client.service

import androidx.lifecycle.LiveData
import androidx.lifecycle.MutableLiveData





object ConnectionStateManager {

    private val _isConnected = MutableLiveData<Boolean>(false)
    val isConnected: LiveData<Boolean> = _isConnected




    fun setConnected(connected: Boolean) {
        _isConnected.postValue(connected)
    }




    fun isCurrentlyConnected(): Boolean {
        return _isConnected.value ?: false
    }
}
