package com.farmmachine.client.data.model




data class PathPoint(
    val index: Int,
    val longitude: Double,
    val latitude: Double
) {
    override fun toString(): String {
        return "Point ${index + 1}: (${"%.6f".format(longitude)}, ${"%.6f".format(latitude)})"
    }
}
