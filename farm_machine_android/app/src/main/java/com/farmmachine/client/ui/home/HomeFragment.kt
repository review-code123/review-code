package com.farmmachine.client.ui.home

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.Bundle
import android.os.IBinder
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.SeekBar
import android.widget.TextView
import android.widget.Toast
import androidx.fragment.app.Fragment
import androidx.lifecycle.ViewModelProvider
import com.farmmachine.client.R
import com.farmmachine.client.data.repository.MachineRepository
import androidx.core.content.ContextCompat
import com.farmmachine.client.service.FarmMachineService

class HomeFragment : Fragment() {

    private lateinit var viewModel: HomeViewModel
    private lateinit var connectionStatus: TextView
    private lateinit var machineStatus: TextView
    private lateinit var fuelLevel: TextView
    private lateinit var currentTask: TextView
    private lateinit var machineParams: TextView
    private lateinit var connectButton: Button
    private lateinit var fuelSliderLayout: LinearLayout
    private lateinit var fuelSeekBar: SeekBar

    private var farmMachineService: FarmMachineService? = null
    private var isServiceBound = false

    private val serviceConnection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName?, service: IBinder?) {
            val binder = service as FarmMachineService.LocalBinder
            farmMachineService = binder.getService()
            isServiceBound = true

            viewModel.onServiceConnected(farmMachineService!!)
            updateConnectionStatus(viewModel.isConnected.value == true)
        }

        override fun onServiceDisconnected(name: ComponentName?) {
            farmMachineService = null
            isServiceBound = false
            viewModel.detachService()
            if (view != null) updateConnectionStatus(false)
        }
    }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View? {
        return inflater.inflate(R.layout.fragment_home, container, false)
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)

        viewModel = ViewModelProvider(this)[HomeViewModel::class.java]

        connectionStatus = view.findViewById(R.id.tv_connection_status)
        machineStatus = view.findViewById(R.id.tv_machine_status)
        fuelLevel = view.findViewById(R.id.tv_fuel_level)
        currentTask = view.findViewById(R.id.tv_current_task)
        machineParams = view.findViewById(R.id.tv_machine_params)
        connectButton = view.findViewById(R.id.btn_connect)
        fuelSliderLayout = view.findViewById(R.id.layout_fuel_slider)
        fuelSeekBar = view.findViewById(R.id.seekbar_fuel)

        connectButton.setOnClickListener {
            onConnectButtonClicked()
        }

        view.findViewById<View>(R.id.record_device_fuel).setOnClickListener {
            viewModel.recordDeviceFuel(fuelSeekBar.progress.toFloat())
        }
        fuelSeekBar.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(seekBar: SeekBar?, progress: Int, fromUser: Boolean) {
                if (fromUser) {

                    if (viewModel.isPlaybackMode.value == true) {
                        viewModel.updatePlaybackFuelLevel(progress.toFloat())
                    } else {
                        view.findViewById<TextView>(R.id.fuel_input_label).text =
                            getString(R.string.measured_fuel_percent, progress)
                    }
                }
            }

            override fun onStartTrackingTouch(seekBar: SeekBar?) {
                seekBar?.parent?.requestDisallowInterceptTouchEvent(true)
            }

            override fun onStopTrackingTouch(seekBar: SeekBar?) {
                seekBar?.parent?.requestDisallowInterceptTouchEvent(false)
                seekBar?.let { viewModel.updatePlaybackFuelLevel(it.progress.toFloat()) }
            }
        })

        observeViewModel()
        if (!isServiceBound && MachineRepository.session.value != null) {
            val service = Intent(requireContext(), FarmMachineService::class.java)
            isServiceBound = requireContext().bindService(service, serviceConnection, 0)
        }
    }

    private fun observeViewModel() {

        viewModel.isConnected.observe(viewLifecycleOwner) { connected ->
            updateConnectionStatus(connected)
        }

        viewModel.machineStatus.observe(viewLifecycleOwner) { status ->
            updateMachineStatus(status)
        }

        viewModel.fuelLevel.observe(viewLifecycleOwner) { level ->
            updateFuelLevel(level)
        }

        viewModel.isPlaybackMode.observe(viewLifecycleOwner) { isPlayback ->
            updatePlaybackModeUI(isPlayback)
        }

        viewModel.currentTaskDescription.observe(viewLifecycleOwner) { task ->
            updateCurrentTask(task)
        }

        viewModel.machineParamsDescription.observe(viewLifecycleOwner) { params ->
            updateMachineParams(params)
        }

        viewModel.connectionError.observe(viewLifecycleOwner) { error ->
            error?.let {
                Toast.makeText(requireContext(), it, Toast.LENGTH_SHORT).show()
            }
        }
    }

    private fun onConnectButtonClicked() {
        val isConnected = viewModel.isConnected.value ?: false
        if (isConnected || isServiceBound) {

            viewModel.disconnect()
            stopAndUnbindService()
            Toast.makeText(requireContext(), "Disconnecting...", Toast.LENGTH_SHORT).show()
        } else {

            startAndBindService()
        }
    }

    private fun startAndBindService() {
        try {
            val intent = Intent(requireContext(), FarmMachineService::class.java)

            if (!viewModel.connect(requireContext())) return

            if (!isServiceBound) {
                isServiceBound = requireContext().bindService(intent, serviceConnection, Context.BIND_AUTO_CREATE)
                if (!isServiceBound) {
                    requireContext().stopService(intent)
                    throw IllegalStateException("Cannot bind the machinery service")
                }
            }
        } catch (e: Exception) {
            android.util.Log.e("HomeFragment", "启动服务失败", e)
            Toast.makeText(requireContext(), "Failed to start service: ${e.message}", Toast.LENGTH_LONG).show()
        }
    }

    private fun stopAndUnbindService() {
        try {
            if (isServiceBound) {
                requireContext().unbindService(serviceConnection)
                isServiceBound = false
            }

            val intent = Intent(requireContext(), FarmMachineService::class.java)
            requireContext().stopService(intent)
            farmMachineService = null
            updateConnectionStatus(false)
        } catch (e: Exception) {
            android.util.Log.e("HomeFragment", "停止服务失败", e)
        }
    }

    fun updateConnectionStatus(connected: Boolean) {
        fuelSliderLayout.visibility = if (isServiceBound) View.VISIBLE else View.GONE
        connectionStatus.text = if (connected) getString(R.string.connected) else getString(R.string.disconnected)
        connectionStatus.setTextColor(
            if (connected)
                ContextCompat.getColor(requireContext(), R.color.status_connected)
            else
                ContextCompat.getColor(requireContext(), R.color.status_disconnected)
        )

        connectButton.text = if (connected || isServiceBound) getString(R.string.disconnect) else getString(R.string.connect)
    }

    fun updateMachineStatus(status: String) {
        machineStatus.text = if (viewModel.isPlaybackMode.value == true) "Route playback · $status" else status
    }

    fun updateFuelLevel(level: Float) {
        if (level < 0f) {
            fuelLevel.text = "—"
            return
        }
        fuelLevel.text = "${level.toInt()}%"

        if (!fuelSeekBar.isPressed && fuelSeekBar.progress != level.toInt()) {
            fuelSeekBar.progress = level.toInt()
            if (viewModel.isPlaybackMode.value != true) {
                view?.findViewById<TextView>(R.id.fuel_input_label)?.text =
                    getString(R.string.measured_fuel_percent, fuelSeekBar.progress)
            }
        }
    }

    fun updatePlaybackModeUI(isPlayback: Boolean) {

        fuelSliderLayout.visibility = if (isServiceBound) View.VISIBLE else View.GONE
        view?.findViewById<View>(R.id.record_device_fuel)?.visibility =
            if (isPlayback) View.GONE else View.VISIBLE
        view?.findViewById<TextView>(R.id.fuel_input_label)?.text =
            if (isPlayback) getString(R.string.playback_fuel)
            else getString(R.string.measured_fuel_percent, fuelSeekBar.progress)
        updateMachineStatus(viewModel.machineStatus.value ?: "Offline")
    }

    fun updateCurrentTask(task: String) {
        currentTask.text = task
    }

    fun updateMachineParams(params: String) {
        machineParams.text = params
    }

    override fun onDestroyView() {
        super.onDestroyView()

        if (isServiceBound) {
            try {
                requireContext().unbindService(serviceConnection)
                isServiceBound = false
            } catch (e: Exception) {
                android.util.Log.e("HomeFragment", "解绑Service失败", e)
            }
        }
    }
}
