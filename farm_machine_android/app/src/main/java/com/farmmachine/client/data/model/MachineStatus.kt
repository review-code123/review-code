package com.farmmachine.client.data.model




enum class MachineStatus(val value: String, val displayName: String) {
    IDLE("空闲", "Idle"),
    ASSIGNED_WAITING("已分配等待", "Assigned - Waiting"),
    WORKING("作业中", "Working"),
    GOING_TO_REFUEL("前往加油", "Going to Refuel"),
    REFUELING("加油中", "Refueling"),
    RETURNING("返回中", "Returning"),
    MOVING("移动中", "Moving"),
    PAUSED("暂停", "Paused"),
    FAULT("故障", "Fault"),
    OFFLINE("离线", "Offline");

    companion object {
        fun fromValue(value: String): MachineStatus {
            return values().find { it.value == value } ?: OFFLINE
        }
    }
}




data class MachineState(
    val status: MachineStatus = MachineStatus.OFFLINE,
    val fuelLevel: Float = 100f,
    val position: Position = Position(),
    val currentTask: Task? = null
)




data class Position(
    val longitude: Double = 0.0,
    val latitude: Double = 0.0,
    val accuracy: Float = 0f
) {







    fun isValid(): Boolean {

        if (longitude == 0.0 && latitude == 0.0) return false


        if (longitude < -180.0 || longitude > 180.0) return false
        if (latitude < -90.0 || latitude > 90.0) return false

        return true
    }
}
