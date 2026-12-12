package com.farmmachine.client.service

import android.app.*
import android.content.Context
import android.content.Intent
import android.os.Binder
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import androidx.core.app.NotificationCompat
import com.farmmachine.client.MainActivity
import com.farmmachine.client.R
import com.farmmachine.client.data.local.PreferencesManager
import com.farmmachine.client.data.repository.MachineRepository
import com.farmmachine.client.data.model.*
import com.farmmachine.client.network.WebSocketClient
import com.farmmachine.client.utils.Constants
import com.google.gson.Gson
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import androidx.core.content.ContextCompat
import java.util.*

class FarmMachineService : Service() {

    private val binder = LocalBinder()
    private val scope = CoroutineScope(Dispatchers.Default + SupervisorJob())
    private val gson = Gson()

    private lateinit var prefsManager: PreferencesManager
    private lateinit var webSocketClient: WebSocketClient
    private lateinit var locationService: AMapLocationService
    private lateinit var stateManager: StateManager
    private lateinit var wakeLock: PowerManager.WakeLock

    var routePlayback = false
        private set
    private val errors = MutableStateFlow<String?>(null)
    val connectionError: StateFlow<String?> = errors
    private var registration: Job? = null
    @Volatile private var registered = false
    @Volatile private var pendingRegistrationId: String? = null

    private var machineId: String = ""
    private var machineType: String = ""
    private var lastStatusUpdateTime = 0L
    private val statusUpdateInterval = 1000L

    inner class LocalBinder : Binder() {
        fun getService(): FarmMachineService = this@FarmMachineService
    }

    override fun onCreate() {
        super.onCreate()

        prefsManager = PreferencesManager(this)
        locationService = AMapLocationService(this)
        stateManager = StateManager()

        machineId = prefsManager.getMachineId()
        machineType = prefsManager.getMachineType()
        val serverUrl = prefsManager.getServerUrl()
        routePlayback = prefsManager.getPlaybackMode()
        stateManager.setPlaybackMode(routePlayback)
        if (routePlayback) {
            stateManager.setSpeedMultiplier(prefsManager.getPlaybackSpeed())
        }

        webSocketClient = WebSocketClient(serverUrl, machineId)
        setupWebSocketCallbacks()

        val powerManager = getSystemService(Context.POWER_SERVICE) as PowerManager
        wakeLock = powerManager.newWakeLock(
            PowerManager.PARTIAL_WAKE_LOCK,
            "FarmMachine::WakeLock"
        )

        startForeground(NOTIFICATION_ID, createNotification())

        MachineRepository.attach(stateManager, routePlayback)
        startLocationUpdates()
        startStateMonitoring()
        connectWebSocket()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder {
        return binder
    }

    override fun onDestroy() {
        super.onDestroy()

        registration?.cancel()
        registered = false
        MachineRepository.detach(stateManager)
        ConnectionStateManager.setConnected(false)
        webSocketClient.disconnect()
        stateManager.cleanup()
        scope.cancel()

        if (wakeLock.isHeld) {
            wakeLock.release()
        }
    }

    private fun createNotification(): Notification {
        val intent = Intent(this, MainActivity::class.java)
        val pendingIntent = PendingIntent.getActivity(
            this, 0, intent,
            PendingIntent.FLAG_IMMUTABLE
        )

        return NotificationCompat.Builder(this, Constants.SERVICE_CHANNEL_ID)
            .setContentTitle(getString(R.string.service_running))
            .setContentText(getString(R.string.service_description))
            .setSmallIcon(R.drawable.ic_launcher_foreground)
            .setContentIntent(pendingIntent)
            .setOngoing(true)
            .build()
    }

    private fun setupWebSocketCallbacks() {

        webSocketClient.onConnected = {
            registration?.cancel()
            registered = false
            pendingRegistrationId = null
            if (stateManager.currentTask.value == null) stateManager.setIdle()
            registration = scope.launch {
                val initial = withTimeoutOrNull(15_000) {
                    stateManager.machineState.first { it.position.isValid() }
                }
                if (initial == null) {
                    errors.value = "Waiting for a valid position. Check GPS and location permission."
                }
                val position = (initial ?: stateManager.machineState.first { it.position.isValid() }).position
                if (!isActive || !webSocketClient.isConnected()) return@launch
                val data = mapOf(
                    "machine_id" to machineId,
                    "machine_type" to machineType,
                    "position" to mapOf("x" to position.longitude, "y" to position.latitude)
                )
                val request = Message(msgType = MessageType.MACHINE_REGISTER, data = data)
                pendingRegistrationId = request.msgId
                if (!sendReport(request)) {
                    errors.value = "Machine registration could not be sent."
                    markDisconnected()
                    return@launch
                }
                delay(15_000)
                if (pendingRegistrationId == request.msgId) {
                    errors.value = "Machine registration timed out."
                    markDisconnected()
                }
            }
        }

        webSocketClient.onDisconnected = { markDisconnected() }
        webSocketClient.onMessageReceived = { message -> handleMessage(message) }
        webSocketClient.onError = { error ->
            errors.value = "Connection error: $error"
            markDisconnected()
        }
    }

    private fun markDisconnected() {
        pendingRegistrationId = null
        registered = false
        registration?.cancel()
        ConnectionStateManager.setConnected(false)
        if (stateManager.currentTask.value == null) stateManager.setOffline()
    }

    private fun connectWebSocket() {
        scope.launch {
            try {
                webSocketClient.connect()
            } catch (e: IllegalArgumentException) {
                errors.value = "Check the WebSocket server address."
                markDisconnected()
            }
        }
    }

    private fun sendReport(message: Message): Boolean {
        if (!registered && message.msgType != MessageType.MACHINE_REGISTER) return false
        val origin = if (routePlayback) "route_playback" else "device_tracking"
        val data = message.data.toMutableMap()
        data["execution_mode"] = origin
        if (stateManager.hasFuelReading && ("fuel_level" in data || message.msgType == MessageType.MACHINE_REGISTER)) {
            data.putIfAbsent("fuel_level", stateManager.machineState.value.fuelLevel)
            data["fuel_unit"] = "percent"
        } else {
            data.remove("fuel_level")
        }
        return webSocketClient.sendMessage(message.copy(data = data))
    }

    private fun startLocationUpdates() {

        val hasPermission = ContextCompat.checkSelfPermission(this, android.Manifest.permission.ACCESS_FINE_LOCATION) ==
            android.content.pm.PackageManager.PERMISSION_GRANTED

        if (!hasPermission) {
            Log.e(TAG, "❌ 位置权限未授予，无法启动位置更新")
            return
        }

        scope.launch {
            try {
                locationService.getLocationUpdates().collectLatest { location ->

                    val currentStatus = stateManager.machineState.value.status

                    if (routePlayback &&
                        currentStatus != MachineStatus.IDLE &&
                        currentStatus != MachineStatus.OFFLINE) {
                        return@collectLatest
                    }

                    stateManager.updatePosition(
                        location.longitude,
                        location.latitude,
                        location.accuracy
                    )

                    sendStatusUpdate()
                }
                Log.w(TAG, "⚠️ 位置更新流已结束")
            } catch (e: Exception) {
                Log.e(TAG, "❌ 位置更新异常: ${e.message}", e)
            }
        }
    }

    private fun startStateMonitoring() {

        scope.launch {
            stateManager.machineState.collect { state ->

                if (state.fuelLevel <= Constants.FUEL_LOW_THRESHOLD &&
                    state.status == MachineStatus.WORKING) {
                    sendFuelLowMessage()
                }

                val currentTime = System.currentTimeMillis()
                val timeSinceLastUpdate = currentTime - lastStatusUpdateTime

                if (timeSinceLastUpdate >= statusUpdateInterval) {
                    sendStatusUpdate()
                    lastStatusUpdateTime = currentTime
                }

                updateNotification(state)
            }
        }

        scope.launch {
            stateManager.progressUpdated.collect { progressUpdate ->
                if (!progressUpdate.isTerminal) {
                    sendProgressUpdate(progressUpdate)
                }
            }
        }

        scope.launch {
            stateManager.taskCompleted.collect { completionSnapshot ->
                sendProgressUpdate(
                    StateManager.ProgressUpdate(
                        progressPercent = completionSnapshot.progressPercent,
                        currentPoint = completionSnapshot.currentPoint,
                        totalPoints = completionSnapshot.totalPoints,
                        taskId = completionSnapshot.taskId,
                        plotId = completionSnapshot.plotId,
                        taskType = completionSnapshot.taskType,
                        status = completionSnapshot.status,
                        position = completionSnapshot.position,
                        isTerminal = true
                    )
                )
                sendTaskCompleteMessage(completionSnapshot)
            }
        }

        scope.launch {
            stateManager.refuelCompleted.collect { refuelComplete ->
                if (refuelComplete != null) {
                    sendRefuelCompleteMessage(refuelComplete)
                }
            }
        }
    }

    private fun handleMessage(message: Message) {
        try {

            if (message.msgType == MessageType.ACK) {
                val pending = pendingRegistrationId ?: return
                if (message.data["original_msg_id"] != pending) return
                pendingRegistrationId = null
                if (message.data["success"] == true) {
                    registered = true
                    errors.value = null
                    ConnectionStateManager.setConnected(true)
                    sendStatusUpdate()
                } else {
                    errors.value = message.data["message"]?.toString() ?: "Registration rejected."
                    markDisconnected()
                }
                return
            }
            if (!registered) return
            when (message.msgType) {
                MessageType.COMMAND_GOTO_PLOT -> handleGotoPlotCommand(message)
                MessageType.COMMAND_RETURN_REFUEL -> handleReturnRefuelCommand(message)
                MessageType.COMMAND_PAUSE -> handlePauseCommand()
                MessageType.COMMAND_RESUME -> handleResumeCommand()
                MessageType.COMMAND_SHUTDOWN -> handleShutdownCommand()
                else -> Log.w(TAG, "Unknown message type: ${message.msgType}")
            }
        } catch (e: Exception) {
            Log.e(TAG, "Error handling message", e)
        }
    }

    private fun handleGotoPlotCommand(message: Message) {
        val data = message.data as? Map<*, *> ?: return

        val taskId = data["task_id"] as? String ?: return

        val plotId = parseIntValue(data["plot_id"]) ?: return

        val taskType: List<String> = when (val taskTypeData = data["task_type"]) {
            is String -> if (taskTypeData.isNotEmpty()) listOf(taskTypeData) else emptyList()
            is List<*> -> taskTypeData.mapNotNull { it?.toString() }
            else -> {
                Log.e(TAG, "无效的task_type类型: ${taskTypeData?.javaClass?.simpleName}")
                return
            }
        }

        val plotArea = parseFloatValue(data["plot_area"]) ?: return

        val plotPosGps = data["plot_position_gps"] as? Map<*, *>
        val position = Position(
            longitude = parseDoubleValue(plotPosGps?.get("lon")) ?: 0.0,
            latitude = parseDoubleValue(plotPosGps?.get("lat")) ?: 0.0,
            accuracy = 0f
        )

        val pathDataGps = data["path_points_gps"] as? List<*>
        val pathPoints = pathDataGps?.mapIndexed { index, point ->
            val p = point as? List<*>
            PathPoint(
                index = index,
                longitude = parseDoubleValue(p?.getOrNull(0)) ?: 0.0,
                latitude = parseDoubleValue(p?.getOrNull(1)) ?: 0.0
            )
        } ?: emptyList()

        val roadSegmentCount = (parseIntValue(data["road_segment_count"]) ?: 0).coerceAtLeast(0)
        val workSegmentCount = (parseIntValue(data["work_segment_count"]) ?: 0).coerceAtLeast(0)
        val initialCompletedProgress = (parseFloatValue(data["initial_completed_progress"]) ?: 0f)
            .coerceIn(0f, 100f)

        val machineParamsData = data["machine_params"] as? Map<*, *>
        val machineParams = MachineParams.fromMap(machineParamsData)

        val task = Task(
            taskId = taskId,
            plotId = plotId,
            taskType = taskType,
            plotArea = plotArea,
            plotPosition = position,
            pathPoints = pathPoints,
            roadSegmentCount = roadSegmentCount,
            workSegmentCount = workSegmentCount,
            initialCompletedProgress = initialCompletedProgress,
            machineParams = machineParams
        )

        stateManager.startTask(task)
    }

    private fun handleReturnRefuelCommand(message: Message) {
        val data = message.data as? Map<*, *>
        if (data == null) {
            Log.e(TAG, "❌ [数据解析失败] message.data 为 null")
            return
        }

        val depotPos = data["depot_position"] as? Map<*, *>
        if (depotPos == null) {
            Log.e(TAG, "❌ [数据解析失败] depot_position 字段不存在或格式错误")
            Log.e(TAG, "📋 [完整数据] data = $data")
            return
        }

        val position = Position(
            longitude = (depotPos["x"] as? Double) ?: 0.0,
            latitude = (depotPos["y"] as? Double) ?: 0.0,
            accuracy = 0f
        )

        val returnPathData = data["return_path"] as? List<*>
        val returnPath = returnPathData?.mapIndexed { index, point ->
            val p = point as? List<*>
            PathPoint(
                index = index,
                longitude = (p?.getOrNull(0) as? Double) ?: 0.0,
                latitude = (p?.getOrNull(1) as? Double) ?: 0.0
            )
        }

        if (returnPath.isNullOrEmpty()) {
            Log.w(TAG, "⚠️ [路径数据] 未收到返回路径，将使用简单两点路径")
        }

        stateManager.goToRefuel(position, returnPath)
    }

    private fun handlePauseCommand() {
        stateManager.pauseTask()
    }

    private fun handleResumeCommand() {
        stateManager.resumeTask()
    }

    private fun handleShutdownCommand() {
        stateManager.completeTask()
        stopSelf()
    }

    fun recordDeviceFuel(level: Float) {
        if (routePlayback || !level.isFinite() || level !in 0f..100f) return
        stateManager.updateFuelLevel(level)
        sendStatusUpdate()
    }

    private fun sendStatusUpdate() {
        val isConnected = webSocketClient.isConnected()

        if (!isConnected) {
            Log.w(TAG, "❌ [发送失败] WebSocket 未连接")
            return
        }

        val state = stateManager.machineState.value
        val currentTask = stateManager.currentTask.value

        val data = mutableMapOf<String, Any>(
            "machine_id" to machineId,
            "status" to state.status.value,
            "fuel_level" to state.fuelLevel,
            "position" to mapOf(
                "longitude" to state.position.longitude,
                "latitude" to state.position.latitude,
                "accuracy" to state.position.accuracy
            )
        )

        if (currentTask != null) {
            data["current_task"] = mapOf(
                "task_id" to currentTask.taskId,
                "plot_id" to currentTask.plotId,
                "task_type" to currentTask.taskType
            )
        }

        val message = Message(
            msgType = MessageType.MACHINE_STATUS_UPDATE,
            msgId = UUID.randomUUID().toString(),
            timestamp = System.currentTimeMillis(),
            data = data
        )

        sendReport(message)
    }

    private fun sendFuelLowMessage() {
        if (!webSocketClient.isConnected()) return

        val message = Message(
            msgType = MessageType.MACHINE_FUEL_LOW,
            msgId = UUID.randomUUID().toString(),
            timestamp = System.currentTimeMillis(),
            data = mapOf(
                "machine_id" to machineId,
                "fuel_level" to stateManager.machineState.value.fuelLevel
            )
        )
        sendReport(message)
    }

    private fun sendRefuelCompleteMessage(refuelComplete: StateManager.RefuelComplete) {
        if (!webSocketClient.isConnected()) return

        val data = mutableMapOf<String, Any>(
            "machine_id" to machineId,
            "fuel_level" to refuelComplete.fuelLevel
        )

        refuelComplete.lastWorkPosition?.let { position ->
            data["last_work_position"] = mapOf(
                "x" to position.longitude,
                "y" to position.latitude
            )
        }

        val message = Message(
            msgType = MessageType.MACHINE_REFUEL_COMPLETE,
            msgId = UUID.randomUUID().toString(),
            timestamp = System.currentTimeMillis(),
            data = data
        )

        sendReport(message)
    }

    private fun sendProgressUpdate(progressUpdate: StateManager.ProgressUpdate) {
        if (!webSocketClient.isConnected()) return

        if (progressUpdate.taskType.none { it.isNotBlank() }) return

        val message = Message(
            msgType = MessageType.MACHINE_PROGRESS_UPDATE,
            msgId = UUID.randomUUID().toString(),
            timestamp = System.currentTimeMillis(),
            data = mapOf(
                "machine_id" to machineId,
                "progress" to progressUpdate.progressPercent,
                "current_path_point" to progressUpdate.currentPoint,
                "total_path_points" to progressUpdate.totalPoints,
                "current_task_id" to progressUpdate.taskId,
                "current_plot_id" to progressUpdate.plotId,
                "task_type" to progressUpdate.taskType,
                "status" to progressUpdate.status
            )
        )

        sendReport(message)
    }

    private fun sendTaskCompleteMessage(completionSnapshot: StateManager.TaskCompletionSnapshot) {
        if (!webSocketClient.isConnected()) return
        if (completionSnapshot.taskType.none { it.isNotBlank() }) return

        val message = Message(
            msgType = MessageType.MACHINE_TASK_COMPLETE,
            msgId = UUID.randomUUID().toString(),
            timestamp = System.currentTimeMillis(),
            data = mapOf(
                "machine_id" to machineId,
                "task_id" to completionSnapshot.taskId,
                "plot_id" to completionSnapshot.plotId,
                "field_id" to completionSnapshot.plotId,
                "task_type" to completionSnapshot.taskType,
                "progress" to completionSnapshot.progressPercent,
                "current_path_point" to completionSnapshot.currentPoint,
                "total_path_points" to completionSnapshot.totalPoints,
                "status" to completionSnapshot.status
            )
        )

        sendReport(message)
    }

    private fun updateNotification(state: MachineState) {
        val mode = if (routePlayback) "Route playback" else "Device tracking"
        val fuel = if (stateManager.hasFuelReading) "${state.fuelLevel.toInt()}%" else "—"
        val notification = NotificationCompat.Builder(this, Constants.SERVICE_CHANNEL_ID)
            .setContentTitle(getString(R.string.service_running))
            .setContentText("$mode · ${state.status.displayName}, Fuel: $fuel")
            .setSmallIcon(R.drawable.ic_launcher_foreground)
            .setOngoing(true)
            .build()

        val notificationManager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        notificationManager.notify(NOTIFICATION_ID, notification)
    }

    fun getStateManager(): StateManager = stateManager

    fun getWebSocketClient(): WebSocketClient = webSocketClient

    private fun parseIntValue(value: Any?): Int? {
        return when (value) {
            is Number -> value.toInt()
            is String -> value.toIntOrNull()
            else -> null
        }
    }

    private fun parseFloatValue(value: Any?): Float? {
        return when (value) {
            is Number -> value.toFloat()
            is String -> value.toFloatOrNull()
            else -> null
        }
    }

    private fun parseDoubleValue(value: Any?): Double? {
        return when (value) {
            is Number -> value.toDouble()
            is String -> value.toDoubleOrNull()
            else -> null
        }
    }

    companion object {
        private const val TAG = "FarmMachineService"
        private const val NOTIFICATION_ID = 1
    }
}
