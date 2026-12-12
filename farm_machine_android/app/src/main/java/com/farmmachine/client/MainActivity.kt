package com.farmmachine.client

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.fragment.app.Fragment
import com.farmmachine.client.service.ConnectionStateManager
import com.farmmachine.client.ui.home.HomeFragment
import com.farmmachine.client.ui.map.MapFragment
import com.farmmachine.client.ui.settings.SettingsFragment
import com.google.android.material.bottomnavigation.BottomNavigationView

class MainActivity : AppCompatActivity() {

    private lateinit var bottomNav: BottomNavigationView
    private val PERMISSION_REQUEST_CODE = 1001


    private var homeFragment: HomeFragment? = null
    private var mapFragment: MapFragment? = null
    private var settingsFragment: SettingsFragment? = null
    private var currentFragment: Fragment? = null


    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)


        bottomNav = findViewById(R.id.bottom_navigation)
        bottomNav.setOnItemSelectedListener { item ->
            when (item.itemId) {
                R.id.nav_home -> {
                    showFragment(getHomeFragment())
                    true
                }
                R.id.nav_map -> {

                    if (ConnectionStateManager.isCurrentlyConnected()) {
                        showFragment(getMapFragment())
                        true
                    } else {

                        Toast.makeText(this, "Please connect to the server first", Toast.LENGTH_SHORT).show()
                        false
                    }
                }
                R.id.nav_settings -> {

                    showFragment(getSettingsFragment())
                    true
                }
                else -> false
            }
        }


        if (savedInstanceState == null) {
            showFragment(getHomeFragment())
        }


        observeConnectionState()


        requestPermissions()
    }

    private fun observeConnectionState() {
        ConnectionStateManager.isConnected.observe(this) { connected ->

            val mapMenuItem = bottomNav.menu.findItem(R.id.nav_map)
            mapMenuItem?.isEnabled = connected

        }
    }

    private fun getHomeFragment(): HomeFragment {
        if (homeFragment == null) {
            homeFragment = HomeFragment()
        }
        return homeFragment!!
    }

    private fun getMapFragment(): MapFragment {
        if (mapFragment == null) {
            mapFragment = MapFragment()
        }
        return mapFragment!!
    }

    private fun getSettingsFragment(): SettingsFragment {
        if (settingsFragment == null) {
            settingsFragment = SettingsFragment()
        }
        return settingsFragment!!
    }

    private fun showFragment(fragment: Fragment) {
        if (fragment == currentFragment) {
            return
        }

        val transaction = supportFragmentManager.beginTransaction()


        currentFragment?.let {
            transaction.hide(it)
        }


        if (fragment.isAdded) {
            transaction.show(fragment)
        } else {
            transaction.add(R.id.fragment_container, fragment)
        }

        transaction.commit()
        currentFragment = fragment
    }

    private fun requestPermissions() {
        val permissions = mutableListOf<String>()


        if (ContextCompat.checkSelfPermission(this, Manifest.permission.ACCESS_FINE_LOCATION)
            != PackageManager.PERMISSION_GRANTED) {
            permissions.add(Manifest.permission.ACCESS_FINE_LOCATION)
            permissions.add(Manifest.permission.ACCESS_COARSE_LOCATION)
        }


        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
                permissions.add(Manifest.permission.POST_NOTIFICATIONS)
            }
        }

        if (permissions.isNotEmpty()) {
            ActivityCompat.requestPermissions(
                this,
                permissions.toTypedArray(),
                PERMISSION_REQUEST_CODE
            )
        }
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == PERMISSION_REQUEST_CODE) {

            val allGranted = grantResults.all { it == PackageManager.PERMISSION_GRANTED }
            if (!allGranted) {
                Toast.makeText(this, "Check location and notification permissions in app settings.", Toast.LENGTH_LONG).show()
            }
        }
    }
}
