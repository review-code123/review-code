package com.farmmachine.client.ui.settings

import android.os.Bundle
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
import com.farmmachine.client.utils.Constants
import com.google.android.material.switchmaterial.SwitchMaterial
import com.google.android.material.textfield.TextInputEditText

class SettingsFragment : Fragment() {

    private lateinit var viewModel: SettingsViewModel
    private lateinit var etMachineId: TextInputEditText
    private lateinit var etMachineType: TextInputEditText
    private lateinit var etServerUrl: TextInputEditText
    private lateinit var switchPlaybackMode: SwitchMaterial
    private lateinit var layoutPlaybackSpeed: LinearLayout
    private lateinit var seekbarPlaybackSpeed: SeekBar
    private lateinit var tvPlaybackSpeed: TextView
    private lateinit var btnSave: Button

    private var currentPlaybackSpeed = Constants.DEFAULT_PLAYBACK_SPEED

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View? {
        return inflater.inflate(R.layout.fragment_settings, container, false)
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)


        viewModel = ViewModelProvider(this)[SettingsViewModel::class.java]


        etMachineId = view.findViewById(R.id.et_machine_id)
        etMachineType = view.findViewById(R.id.et_machine_type)
        etServerUrl = view.findViewById(R.id.et_server_url)
        switchPlaybackMode = view.findViewById(R.id.switch_playback_mode)
        layoutPlaybackSpeed = view.findViewById(R.id.layout_playback_speed)
        seekbarPlaybackSpeed = view.findViewById(R.id.seekbar_playback_speed)
        tvPlaybackSpeed = view.findViewById(R.id.tv_playback_speed)
        btnSave = view.findViewById(R.id.btn_save)


        switchPlaybackMode.setOnCheckedChangeListener { _, isChecked ->
            layoutPlaybackSpeed.visibility = if (isChecked) View.VISIBLE else View.GONE

            viewModel.savePlaybackMode(isChecked)
        }


        seekbarPlaybackSpeed.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(seekBar: SeekBar?, progress: Int, fromUser: Boolean) {

                if (!fromUser) return
                currentPlaybackSpeed = progressToSpeed(progress)
                updateSpeedDisplay(currentPlaybackSpeed)
            }

            override fun onStartTrackingTouch(seekBar: SeekBar?) {
                seekBar?.parent?.requestDisallowInterceptTouchEvent(true)
            }

            override fun onStopTrackingTouch(seekBar: SeekBar?) {

                seekBar?.parent?.requestDisallowInterceptTouchEvent(false)
                viewModel.savePlaybackSpeed(currentPlaybackSpeed)
            }
        })


        observeViewModel()


        btnSave.setOnClickListener {
            saveSettings()
        }


    }

    private fun progressToSpeed(progress: Int): Float {
        return Constants.MIN_PLAYBACK_SPEED +
               (progress / 99f) * (Constants.MAX_PLAYBACK_SPEED - Constants.MIN_PLAYBACK_SPEED)
    }

    private fun speedToProgress(speed: Float): Int {
        val normalized = (speed - Constants.MIN_PLAYBACK_SPEED) /
                        (Constants.MAX_PLAYBACK_SPEED - Constants.MIN_PLAYBACK_SPEED)
        return (normalized * 99).toInt().coerceIn(0, 99)
    }

    private fun updateSpeedDisplay(speed: Float) {
        tvPlaybackSpeed.text = String.format("%.1fx", speed)
    }

    private fun observeViewModel() {

        viewModel.machineId.observe(viewLifecycleOwner) { machineId ->
            if (etMachineId.text.toString() != machineId) {
                etMachineId.setText(machineId)
            }
        }


        viewModel.machineType.observe(viewLifecycleOwner) { machineType ->
            if (etMachineType.text.toString() != machineType) {
                etMachineType.setText(machineType)
            }
        }


        viewModel.serverUrl.observe(viewLifecycleOwner) { serverUrl ->
            if (etServerUrl.text.toString() != serverUrl) {
                etServerUrl.setText(serverUrl)
            }
        }


        viewModel.playbackMode.observe(viewLifecycleOwner) { playbackMode ->
            if (switchPlaybackMode.isChecked != playbackMode) {
                switchPlaybackMode.isChecked = playbackMode
            }

            layoutPlaybackSpeed.visibility = if (playbackMode) View.VISIBLE else View.GONE
        }


        viewModel.playbackSpeed.observe(viewLifecycleOwner) { speed ->
            currentPlaybackSpeed = speed
            val progress = speedToProgress(speed)
            if (seekbarPlaybackSpeed.progress != progress) {
                seekbarPlaybackSpeed.progress = progress
            }
            updateSpeedDisplay(speed)
        }


        viewModel.saveResult.observe(viewLifecycleOwner) { success ->
            if (success) {
                Toast.makeText(context, "Saved successfully", Toast.LENGTH_SHORT).show()
            } else {
                Toast.makeText(context, "Save failed. Please check your input.", Toast.LENGTH_SHORT).show()
            }
        }
    }

    private fun saveSettings() {
        val machineId = etMachineId.text.toString().trim()
        val machineType = etMachineType.text.toString().trim()
        val serverUrl = etServerUrl.text.toString().trim()


        viewModel.saveMachineConfig(machineId, machineType, serverUrl)
    }
}
