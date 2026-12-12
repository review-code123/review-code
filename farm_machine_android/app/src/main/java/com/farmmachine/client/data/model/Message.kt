package com.farmmachine.client.data.model

import com.google.gson.annotations.SerializedName




data class Message(
    @SerializedName("msg_type")
    val msgType: String,

    @SerializedName("msg_id")
    val msgId: String = java.util.UUID.randomUUID().toString(),

    val timestamp: Long = System.currentTimeMillis() / 1000,

    val data: Map<String, Any> = emptyMap()
)




object MessageType {

    const val MACHINE_REGISTER = "machine_register"
    const val MACHINE_STATUS_UPDATE = "machine_status_update"
    const val MACHINE_HEARTBEAT = "machine_heartbeat"
    const val MACHINE_TASK_COMPLETE = "machine_task_complete"
    const val MACHINE_FUEL_LOW = "machine_fuel_low"
    const val MACHINE_REFUEL_COMPLETE = "machine_refuel_complete"
    const val MACHINE_PROGRESS_UPDATE = "machine_progress_update"


    const val COMMAND_GOTO_PLOT = "command_goto_plot"
    const val COMMAND_RETURN_REFUEL = "command_return_refuel"
    const val COMMAND_PAUSE = "command_pause"
    const val COMMAND_RESUME = "command_resume"
    const val COMMAND_SHUTDOWN = "command_shutdown"
    const val ACK = "ack"
}
