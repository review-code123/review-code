package com.farmmachine.client.network

import android.util.Log
import com.farmmachine.client.data.model.Message
import com.google.gson.Gson
import kotlinx.coroutines.*
import okhttp3.*
import java.util.concurrent.TimeUnit

class WebSocketClient(
    private val serverUrl: String,
    private val machineId: String
) {
    private val TAG = "WebSocketClient"
    private val client = OkHttpClient.Builder()
        .pingInterval(20, TimeUnit.SECONDS)
        .build()

    private var webSocket: WebSocket? = null
    private val gson = Gson()
    @Volatile private var isConnected = false
    private var reconnectAttempts = 0
    private val maxReconnectAttempts = 5

    private val scope = CoroutineScope(Dispatchers.IO + SupervisorJob())

    var onConnected: (() -> Unit)? = null
    var onDisconnected: (() -> Unit)? = null
    var onMessageReceived: ((Message) -> Unit)? = null
    var onError: ((String) -> Unit)? = null

    fun connect() {
        Log.i(TAG, "🔗 [connect] 开始连接 WebSocket")
        Log.i(TAG, "📍 [connect] serverUrl=$serverUrl, machineId=$machineId")

        if (!scope.isActive) return
        if (isConnected) {
            Log.w(TAG, "⚠️ [connect] 已经连接，跳过")
            return
        }

        val request = Request.Builder()
            .url(serverUrl)
            .build()

        webSocket = client.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                Log.i(TAG, "🔗 [WebSocket] 连接已建立")
                isConnected = true
                reconnectAttempts = 0
                onConnected?.invoke()
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                try {
                    val message = gson.fromJson(text, Message::class.java)
                    onMessageReceived?.invoke(message)
                } catch (e: Exception) {
                    Log.e(TAG, "❌ [WebSocket] 消息解析失败", e)
                }
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                Log.i(TAG, "⚠️ [WebSocket] 正在关闭: code=$code, reason=$reason")
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                Log.i(TAG, "🔌 [WebSocket] 已关闭: code=$code, reason=$reason")
                isConnected = false
                onDisconnected?.invoke()
                attemptReconnect()
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                Log.e(TAG, "❌ [WebSocket] 连接失败", t)
                Log.e(TAG, "❌ [WebSocket] 失败详情: response=$response")
                isConnected = false
                onError?.invoke(t.message ?: "Unknown error")
                attemptReconnect()
            }
        })

    }

    fun disconnect() {
        scope.cancel()
        onConnected = null
        onDisconnected = null
        onMessageReceived = null
        onError = null
        webSocket?.close(1000, "Client disconnect")
        webSocket = null
        isConnected = false
    }

    fun sendMessage(message: Message): Boolean {
        if (!isConnected) return false
        return webSocket?.send(gson.toJson(message)) == true
    }

    private fun attemptReconnect() {
        if (!scope.isActive) return
        if (reconnectAttempts >= maxReconnectAttempts) {
            Log.e(TAG, "Max reconnect attempts reached")
            return
        }

        reconnectAttempts++
        val delay = (reconnectAttempts * 2000L).coerceAtMost(10000L)

        scope.launch {
            delay(delay)
            Log.i(TAG, "Attempting to reconnect (attempt $reconnectAttempts)")
            connect()
        }
    }

    fun isConnected(): Boolean = isConnected
}
