package com.farmmachine.client.service

import com.farmmachine.client.data.model.*
import com.farmmachine.client.utils.Constants
import kotlin.coroutines.coroutineContext
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.*
import kotlin.math.*

class StateManager {

    private val scope = CoroutineScope(Dispatchers.Default + SupervisorJob())


    private val _machineState = MutableStateFlow(
        MachineState(
            status = MachineStatus.OFFLINE,
            fuelLevel = 100f,
            position = Position(0.0, 0.0, 0f),
            currentTask = null
        )
    )
    val machineState: StateFlow<MachineState> = _machineState.asStateFlow()

    private val _currentTask = MutableStateFlow<Task?>(null)
    val currentTask: StateFlow<Task?> = _currentTask.asStateFlow()

    private val _pathPoints = MutableStateFlow<List<PathPoint>>(emptyList())
    val pathPoints: StateFlow<List<PathPoint>> = _pathPoints.asStateFlow()

    private val _taskProgress = MutableStateFlow(0f)
    val taskProgress: StateFlow<Float> = _taskProgress.asStateFlow()


    private val _machineParams = MutableStateFlow<MachineParams?>(null)
    val machineParams: StateFlow<MachineParams?> = _machineParams.asStateFlow()


    data class ProgressUpdate(
        val progressPercent: Float,
        val currentPoint: Int,
        val totalPoints: Int,
        val taskId: String,
        val plotId: Int,
        val taskType: List<String>,
        val status: String,
        val position: Position,
        val isTerminal: Boolean = false
    )
    private val _progressUpdated = MutableSharedFlow<ProgressUpdate>(extraBufferCapacity = 16)
    val progressUpdated: SharedFlow<ProgressUpdate> = _progressUpdated.asSharedFlow()

    data class TaskCompletionSnapshot(
        val taskId: String,
        val plotId: Int,
        val taskType: List<String>,
        val progressPercent: Float,
        val currentPoint: Int,
        val totalPoints: Int,
        val status: String,
        val position: Position
    )
    private val _taskCompleted = MutableSharedFlow<TaskCompletionSnapshot>(extraBufferCapacity = 4)
    val taskCompleted: SharedFlow<TaskCompletionSnapshot> = _taskCompleted.asSharedFlow()


    data class RefuelComplete(
        val fuelLevel: Float,
        val lastWorkPosition: Position?
    )
    private val _refuelCompleted = MutableStateFlow<RefuelComplete?>(null)
    val refuelCompleted: StateFlow<RefuelComplete?> = _refuelCompleted.asStateFlow()


    private var fuelConsumptionJob: Job? = null
    private var pathExecutionJob: Job? = null
    private var currentPathIndex = 0
    private var roadSegmentCount = 0
    private var workSegmentCount = 0
    private var initialCompletedProgress = 0f
    private var frozenTaskProgress = 0f
    private var speedMultiplier = 1.0f
    private var isReturningToDepot = false
    private var lastWorkPosition: Position? = null
    private var isPlaybackMode = false
    @Volatile var hasFuelReading = false
        private set

    fun updatePosition(longitude: Double, latitude: Double, accuracy: Float) {
        val currentState = _machineState.value
        _machineState.value = currentState.copy(
            position = Position(longitude, latitude, accuracy)
        )
    }

    fun updateFuelLevel(level: Float) {
        if (!level.isFinite() || level !in 0f..100f) return
        _machineState.value = _machineState.value.copy(fuelLevel = level)
        hasFuelReading = true
        if (!isPlaybackMode && _machineState.value.status == MachineStatus.REFUELING) {
            finishRefueling(level)
        }
    }

    fun setPathPoints(pathPoints: List<PathPoint>) {
        _pathPoints.value = pathPoints
        resetTaskProgressMetadata()
    }

    fun startTask(task: Task) {
        _currentTask.value = task
        _pathPoints.value = task.pathPoints
        _machineParams.value = task.machineParams
        currentPathIndex = 0
        roadSegmentCount = task.roadSegmentCount.coerceAtLeast(0)
        workSegmentCount = task.workSegmentCount.coerceAtLeast(0)
        initialCompletedProgress = task.initialCompletedProgress.coerceIn(0f, 100f)
        frozenTaskProgress = initialCompletedProgress


        updateStatus(MachineStatus.WORKING)
        emitProgressUpdate(task.pathPoints)


        startFuelConsumption()


        startPathExecution()

    }

    fun pauseTask() {
        updateStatus(MachineStatus.IDLE)
        stopFuelConsumption()
        pathExecutionJob?.cancel()
    }

    fun resumeTask() {
        if (_currentTask.value != null) {
            updateStatus(MachineStatus.WORKING)
            startFuelConsumption()
            startPathExecution()
        }
    }

    fun completeTask() {
        stopFuelConsumption()
        pathExecutionJob?.cancel()
        updateStatus(MachineStatus.IDLE)
        _currentTask.value = null
        _pathPoints.value = emptyList()
        resetTaskProgressMetadata()
        frozenTaskProgress = 0f
        _taskProgress.value = 0f
        currentPathIndex = 0
    }

    fun goToRefuel(refuelStation: Position, returnPath: List<PathPoint>? = null) {


        if (_machineState.value.status == MachineStatus.WORKING) {
            lastWorkPosition = _machineState.value.position
            frozenTaskProgress = _taskProgress.value.coerceIn(0f, 100f)


            pathExecutionJob?.cancel()

            _currentTask.value?.let { task ->
                _currentTask.value = task.copy(taskType = emptyList())
            }
            resetTaskProgressMetadata()
            _taskProgress.value = frozenTaskProgress
        }


        stopFuelConsumption()
        pathExecutionJob?.cancel()


        updateStatus(MachineStatus.GOING_TO_REFUEL)
        isReturningToDepot = true


        val refuelPath = if (returnPath != null && returnPath.isNotEmpty()) {
            returnPath
        } else {

            val currentPos = _machineState.value.position
            android.util.Log.w("StateManager", "⚠️ [使用简单路径] 未收到完整路径，使用两点直线路径")
            listOf(
                PathPoint(0, currentPos.longitude, currentPos.latitude),
                PathPoint(1, refuelStation.longitude, refuelStation.latitude)
            )
        }

        _pathPoints.value = refuelPath
        currentPathIndex = 0

        startPathExecution()
    }

    fun startRefueling() {
        updateStatus(MachineStatus.REFUELING)
        pathExecutionJob?.cancel()
        _refuelCompleted.value = null
        if (isPlaybackMode) {
            scope.launch {
                delay(10_000)
                if (_machineState.value.status == MachineStatus.REFUELING) {
                    updateFuelLevel(100f)
                    finishRefueling(100f)
                }
            }
        }
    }

    private fun finishRefueling(level: Float) {
        _refuelCompleted.value = RefuelComplete(level, lastWorkPosition)
        _currentTask.value?.let { task ->
            _currentTask.value = task.copy(taskType = emptyList())
        }
        updateStatus(MachineStatus.IDLE)
        isReturningToDepot = false
    }

    fun setSpeedMultiplier(multiplier: Float) {
        speedMultiplier = multiplier.coerceIn(0.1f, 10f)
    }

    fun setPlaybackMode(enabled: Boolean) {
        isPlaybackMode = enabled
        hasFuelReading = enabled
    }

    fun setOffline() {
        updateStatus(MachineStatus.OFFLINE)
    }

    fun setIdle() {
        if (_currentTask.value == null) {
            updateStatus(MachineStatus.IDLE)
        }
    }

    private fun updateStatus(status: MachineStatus) {
        _machineState.value = _machineState.value.copy(status = status)
    }

    private fun startFuelConsumption() {
        fuelConsumptionJob?.cancel()
        fuelConsumptionJob = scope.launch {
            while (isActive) {
                delay(1000)

                val currentState = _machineState.value
                if (currentState.status == MachineStatus.WORKING) {

                    if (isPlaybackMode) {
                        val newFuelLevel = (currentState.fuelLevel - Constants.FUEL_CONSUMPTION_RATE)
                            .coerceAtLeast(0f)

                        _machineState.value = currentState.copy(fuelLevel = newFuelLevel)


                        if (newFuelLevel <= Constants.FUEL_LOW_THRESHOLD) {

                            android.util.Log.w("StateManager", "⚠️ [油量不足] 当前油量: ${newFuelLevel}%")
                            break
                        }
                    } else {

                        if (currentState.fuelLevel <= Constants.FUEL_LOW_THRESHOLD) {
                            android.util.Log.w("StateManager", "⚠️ [油量不足] 当前油量: ${currentState.fuelLevel}%")
                            break
                        }
                    }
                }
            }
        }
    }

    private fun stopFuelConsumption() {
        fuelConsumptionJob?.cancel()
        fuelConsumptionJob = null
    }

    private fun resetTaskProgressMetadata() {
        roadSegmentCount = 0
        workSegmentCount = 0
        initialCompletedProgress = 0f
    }

    private fun hasTaskProgressContext(): Boolean {
        val currentTask = _currentTask.value ?: return false
        return currentTask.taskType.any { it.isNotBlank() }
    }

    private fun shouldReportTaskProgress(points: List<PathPoint>): Boolean {
        if (_machineState.value.status != MachineStatus.WORKING) {
            return false
        }
        if (!hasTaskProgressContext()) {
            return false
        }
        if (hasValidWorkProgressMetadata(points)) {
            return currentPathIndex > roadSegmentCount
        }
        return true
    }

    private fun hasValidWorkProgressMetadata(points: List<PathPoint>): Boolean {
        val totalSegments = points.size - 1
        if (totalSegments < 0) {
            return false
        }
        if (roadSegmentCount < 0 || workSegmentCount <= 0) {
            return false
        }
        if (roadSegmentCount + workSegmentCount != totalSegments) {
            return false
        }
        return initialCompletedProgress in 0f..100f
    }

    private fun computeProgressPercent(points: List<PathPoint>): Float {
        val totalSegments = (points.size - 1).coerceAtLeast(0)

        if (hasValidWorkProgressMetadata(points)) {
            val completedWorkSegments = (currentPathIndex - roadSegmentCount).coerceIn(0, workSegmentCount)
            val sessionWorkProgress = completedWorkSegments.toFloat() / workSegmentCount.toFloat()
            return (
                initialCompletedProgress +
                    (100f - initialCompletedProgress) * sessionWorkProgress
                ).coerceIn(0f, 100f)
        }

        if (totalSegments <= 0) {
            return if (points.isNotEmpty() && currentPathIndex >= totalSegments) 100f else 0f
        }

        return ((currentPathIndex.toFloat() / totalSegments.toFloat()) * 100f).coerceIn(0f, 100f)
    }

    private fun emitProgressUpdate(points: List<PathPoint>) {
        if (_machineState.value.status != MachineStatus.WORKING || !hasTaskProgressContext()) {
            _taskProgress.value = frozenTaskProgress.coerceIn(0f, 100f)
            return
        }

        val progressPercent = if (points.isEmpty()) {
            initialCompletedProgress.coerceIn(0f, 100f)
        } else {
            computeProgressPercent(points)
        }
        _taskProgress.value = progressPercent
        frozenTaskProgress = progressPercent

        if (!shouldReportTaskProgress(points)) {
            return
        }

        buildProgressUpdate(
            progressPercent = progressPercent,
            currentPoint = currentPathIndex,
            totalPoints = points.size
        )?.let { _progressUpdated.tryEmit(it) }
    }

    private fun buildProgressUpdate(
        progressPercent: Float,
        currentPoint: Int,
        totalPoints: Int,
        task: Task? = _currentTask.value,
        status: MachineStatus = _machineState.value.status,
        position: Position = _machineState.value.position,
        isTerminal: Boolean = false
    ): ProgressUpdate? {
        val currentTask = task ?: return null
        val taskTypes = currentTask.taskType.filter { it.isNotBlank() }
        if (taskTypes.isEmpty()) {
            return null
        }

        return ProgressUpdate(
            progressPercent = progressPercent.coerceIn(0f, 100f),
            currentPoint = currentPoint.coerceAtLeast(0),
            totalPoints = totalPoints.coerceAtLeast(0),
            taskId = currentTask.taskId,
            plotId = currentTask.plotId,
            taskType = taskTypes,
            status = status.value,
            position = position,
            isTerminal = isTerminal
        )
    }

    private fun emitTaskCompletionSnapshot(points: List<PathPoint>) {
        val currentTask = _currentTask.value ?: return
        val taskTypes = currentTask.taskType.filter { it.isNotBlank() }
        if (taskTypes.isEmpty()) {
            return
        }

        val finalPoint = when {
            points.isEmpty() -> 0
            currentPathIndex >= points.size -> points.size - 1
            else -> currentPathIndex
        }
        val totalPoints = points.size
        val position = _machineState.value.position

        _taskProgress.value = 100f
        frozenTaskProgress = 100f

        buildProgressUpdate(
            progressPercent = 100f,
            currentPoint = finalPoint,
            totalPoints = totalPoints,
            task = currentTask,
            status = MachineStatus.WORKING,
            position = position,
            isTerminal = true
        )?.let { _progressUpdated.tryEmit(it) }

        _taskCompleted.tryEmit(
            TaskCompletionSnapshot(
                taskId = currentTask.taskId,
                plotId = currentTask.plotId,
                taskType = taskTypes,
                progressPercent = 100f,
                currentPoint = finalPoint,
                totalPoints = totalPoints,
                status = MachineStatus.WORKING.value,
                position = position
            )
        )
    }

    private fun startPathExecution() {
        pathExecutionJob?.cancel()
        pathExecutionJob = scope.launch {
            val points = _pathPoints.value
            if (points.isEmpty()) return@launch

            if (isPlaybackMode) {

                executeRoutePlayback(points)
            } else {

                executeRealGPSPath(points)
            }
        }
    }

    private suspend fun executeRoutePlayback(points: List<PathPoint>) {
        while (coroutineContext.isActive && currentPathIndex < points.size - 1) {
            val startPoint = points[currentPathIndex]
            val endPoint = points[currentPathIndex + 1]


            moveToPoint(startPoint, endPoint)

            currentPathIndex++


            emitProgressUpdate(points)

        }


        handlePathCompletion()
    }

    private suspend fun executeRealGPSPath(points: List<PathPoint>) {

        while (coroutineContext.isActive && currentPathIndex < points.size - 1) {
            val targetPoint = points[currentPathIndex + 1]
            val currentPos = _machineState.value.position


            if (!currentPos.isValid()) {
                android.util.Log.w("StateManager", "⚠️ [GPS跟踪] 当前GPS位置无效，等待有效位置...")
                delay(Constants.GPS_POSITION_CHECK_INTERVAL)
                continue
            }


            val distanceToTarget = calculateDistance(
                currentPos.latitude, currentPos.longitude,
                targetPoint.latitude, targetPoint.longitude
            )

            if (distanceToTarget <= Constants.GPS_PATH_POINT_THRESHOLD) {
                currentPathIndex++


                emitProgressUpdate(points)
            }


            delay(Constants.GPS_POSITION_CHECK_INTERVAL)
        }


        handlePathCompletion()
    }

    private fun handlePathCompletion() {
        if (currentPathIndex >= _pathPoints.value.size - 1) {
            when (_machineState.value.status) {
                MachineStatus.WORKING -> {

                    emitTaskCompletionSnapshot(_pathPoints.value)
                    completeTask()
                }
                MachineStatus.GOING_TO_REFUEL -> {

                    startRefueling()
                }
                else -> return
            }
        }
    }

    private suspend fun moveToPoint(start: PathPoint, end: PathPoint) {
        val distance = calculateDistance(
            start.latitude, start.longitude,
            end.latitude, end.longitude
        )

        val baseSpeed = 5.0
        val actualSpeed = baseSpeed * speedMultiplier
        val moveDuration = ((distance / actualSpeed) * 1000).toLong()


        val steps = (moveDuration / 100).coerceAtLeast(1)
        val stepDuration = moveDuration / steps


        for (i in 0 until steps) {
            if (!coroutineContext.isActive) break

            val progress = (i + 1).toFloat() / steps
            val currentLat = start.latitude + (end.latitude - start.latitude) * progress
            val currentLon = start.longitude + (end.longitude - start.longitude) * progress

            updatePosition(currentLon, currentLat, 5f)

            delay(stepDuration)
        }


        updatePosition(end.longitude, end.latitude, 5f)
    }

    private fun calculateDistance(lat1: Double, lon1: Double, lat2: Double, lon2: Double): Double {
        val R = 6371000.0
        val dLat = Math.toRadians(lat2 - lat1)
        val dLon = Math.toRadians(lon2 - lon1)
        val a = sin(dLat / 2) * sin(dLat / 2) +
                cos(Math.toRadians(lat1)) * cos(Math.toRadians(lat2)) *
                sin(dLon / 2) * sin(dLon / 2)
        val c = 2 * atan2(sqrt(a), sqrt(1 - a))
        return R * c
    }

    fun cleanup() {
        fuelConsumptionJob?.cancel()
        pathExecutionJob?.cancel()
        scope.cancel()
    }
}
