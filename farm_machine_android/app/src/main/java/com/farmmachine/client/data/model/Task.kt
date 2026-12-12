package com.farmmachine.client.data.model






data class Task(
    val taskId: String,
    val plotId: Int,
    val taskType: List<String>,
    val plotArea: Float,
    val plotPosition: Position,
    val pathPoints: List<PathPoint> = emptyList(),
    val roadSegmentCount: Int = 0,
    val workSegmentCount: Int = 0,
    val initialCompletedProgress: Float = 0f,
    val startTime: Long = System.currentTimeMillis(),
    var progress: Float = 0f,
    val machineParams: MachineParams? = null
)
