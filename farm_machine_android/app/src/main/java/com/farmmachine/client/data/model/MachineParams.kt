package com.farmmachine.client.data.model





data class MachineParams(
    val machineType: String? = null,
    val oilCapacity: Float? = null,
    val workSpeed: Float? = null,
    val workFuel: Float? = null,
    val roadSpeed: Float? = null,
    val roadFuel: Float? = null,
    val safeOilThreshold: Float? = null,
    val lineCount: Int? = null,
    val lineSpacing: Float? = null,
    val furrowWidth: Float? = null,
    val plantSpacing: Float? = null,
    val sowingDepth: Float? = null,
    val workCapacity: Float? = null,
    val pesticideApplicationRate: Float? = null,
    val flightAltitude: Float? = null
) {
    companion object {



        fun fromMap(map: Map<*, *>?): MachineParams? {
            if (map == null) return null

            return MachineParams(
                machineType = map["machine_type"] as? String,
                oilCapacity = (map["oil_capacity"] as? Number)?.toFloat(),
                workSpeed = (map["work_speed"] as? Number)?.toFloat(),
                workFuel = (map["work_fuel"] as? Number)?.toFloat(),
                roadSpeed = (map["road_speed"] as? Number)?.toFloat(),
                roadFuel = (map["road_fuel"] as? Number)?.toFloat(),
                safeOilThreshold = (map["safe_oil_threshold"] as? Number)?.toFloat(),
                lineCount = (map["line_count"] as? Number)?.toInt(),
                lineSpacing = (map["line_spacing"] as? Number)?.toFloat(),
                furrowWidth = (map["furrow_width"] as? Number)?.toFloat(),
                plantSpacing = (map["plant_spacing"] as? Number)?.toFloat(),
                sowingDepth = (map["sowing_depth"] as? Number)?.toFloat(),
                workCapacity = (map["work_capacity"] as? Number)?.toFloat(),
                pesticideApplicationRate = (map["pesticide_application_rate"] as? Number)?.toFloat(),
                flightAltitude = (map["flight_altitude"] as? Number)?.toFloat()
            )
        }
    }






    fun getRelevantParams(): List<Pair<String, String>> {
        val params = mutableListOf<Pair<String, String>>()


        lineCount?.let { params.add("Line Count" to "$it rows") }
        lineSpacing?.let { params.add("Line Spacing" to "$it cm") }
        furrowWidth?.let { params.add("Furrow Width" to "$it cm") }
        plantSpacing?.let { params.add("Plant Spacing" to "$it cm") }
        sowingDepth?.let { params.add("Sowing Depth" to "$it cm") }
        workCapacity?.let { params.add("Capacity" to "$it L/t") }
        pesticideApplicationRate?.let { params.add("Pesticide Application Rate" to "$it L/mu") }
        flightAltitude?.let { params.add("Flight Altitude" to "$it m") }

        return params
    }
}
