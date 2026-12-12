package com.farmmachine.client.network

import com.farmmachine.client.data.model.Message
import com.farmmachine.client.data.model.MachineStatus
import com.farmmachine.client.data.model.MessageType
import com.google.gson.Gson
import java.util.*





object MessageProtocol {

    private val gson = Gson()





    fun createRegisterMessage(
        machineId: String,
        machineType: String,
        longitude: Double,
        latitude: Double
    ): String {
        val message = Message(
            msgType = MessageType.MACHINE_REGISTER,
            msgId = UUID.randomUUID().toString(),
            timestamp = System.currentTimeMillis(),
            data = mapOf(
                "machine_id" to machineId,
                "machine_type" to machineType,
                "position" to mapOf(
                    "x" to longitude,
                    "y" to latitude
                )
            )
        )
        return gson.toJson(message)
    }





    fun createStatusUpdateMessage(
        machineId: String,
        status: String,
        fuelLevel: Float,
        longitude: Double,
        latitude: Double,
        accuracy: Float
    ): String {
        val message = Message(
            msgType = MessageType.MACHINE_STATUS_UPDATE,
            msgId = UUID.randomUUID().toString(),
            timestamp = System.currentTimeMillis(),
            data = mapOf(
                "machine_id" to machineId,
                "status" to status,
                "fuel_level" to fuelLevel,
                "position" to mapOf(
                    "x" to longitude,
                    "y" to latitude,
                    "accuracy" to accuracy
                )
            )
        )
        return gson.toJson(message)
    }




    fun createHeartbeatMessage(machineId: String): String {
        val message = Message(
            msgType = MessageType.MACHINE_HEARTBEAT,
            msgId = UUID.randomUUID().toString(),
            timestamp = System.currentTimeMillis(),
            data = mapOf("machine_id" to machineId)
        )
        return gson.toJson(message)
    }




    fun createTaskCompleteMessage(
        machineId: String,
        taskId: String,
        plotId: Int,
        taskType: List<String>,
        progress: Float = 100f,
        currentPathPoint: Int = 0,
        totalPathPoints: Int = 0,
        status: String = MachineStatus.WORKING.value
    ): String {
        val message = Message(
            msgType = MessageType.MACHINE_TASK_COMPLETE,
            msgId = UUID.randomUUID().toString(),
            timestamp = System.currentTimeMillis(),
            data = mapOf(
                "machine_id" to machineId,
                "task_id" to taskId,
                "plot_id" to plotId,
                "field_id" to plotId,
                "task_type" to taskType,
                "progress" to progress,
                "current_path_point" to currentPathPoint,
                "total_path_points" to totalPathPoints,
                "status" to status
            )
        )
        return gson.toJson(message)
    }




    fun createFuelLowMessage(machineId: String, fuelLevel: Float): String {
        val message = Message(
            msgType = MessageType.MACHINE_FUEL_LOW,
            msgId = UUID.randomUUID().toString(),
            timestamp = System.currentTimeMillis(),
            data = mapOf(
                "machine_id" to machineId,
                "fuel_level" to fuelLevel
            )
        )
        return gson.toJson(message)
    }





    fun createRefuelCompleteMessage(
        machineId: String,
        fuelLevel: Float,
        lastWorkPosition: Map<String, Double>?
    ): String {
        val data = mutableMapOf<String, Any>(
            "machine_id" to machineId,
            "fuel_level" to fuelLevel
        )


        if (lastWorkPosition != null) {
            data["last_work_position"] = lastWorkPosition
        }

        val message = Message(
            msgType = MessageType.MACHINE_REFUEL_COMPLETE,
            msgId = UUID.randomUUID().toString(),
            timestamp = System.currentTimeMillis(),
            data = data
        )
        return gson.toJson(message)
    }





    fun createProgressUpdateMessage(
        machineId: String,
        progress: Float,
        currentPathPoint: Int,
        totalPathPoints: Int,
        currentTaskId: String,
        currentPlotId: Int,
        status: String
    ): String {
        val message = Message(
            msgType = MessageType.MACHINE_PROGRESS_UPDATE,
            msgId = UUID.randomUUID().toString(),
            timestamp = System.currentTimeMillis(),
            data = mapOf(
                "machine_id" to machineId,
                "progress" to progress,
                "current_path_point" to currentPathPoint,
                "total_path_points" to totalPathPoints,
                "current_task_id" to currentTaskId,
                "current_plot_id" to currentPlotId,
                "status" to status
            )
        )
        return gson.toJson(message)
    }




    fun parseMessage(json: String): Message? {
        return try {
            gson.fromJson(json, Message::class.java)
        } catch (e: Exception) {
            null
        }
    }
}
