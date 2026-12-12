"""Machinery capabilities, material requirements and capacity constraints."""


def configured_machine_parameters(config, *, tank=100.0, speed=25.0, reserve=20.0, refuel=0.5):
    """Use the configured operating point and a conservative rate for range inputs."""
    import math

    def value(key, default):
        raw = config.get(key)
        result = float(raw if raw is not None else default)
        if not math.isfinite(result) or result < 0:
            raise ValueError(f"Invalid machine parameter {key}")
        return result

    def lower_bound(key):
        rates = [float(n) for n in config.get(key) or () if n is not None]
        if not all(math.isfinite(n) and n >= 0 for n in rates):
            raise ValueError(f"Invalid machine rate {key}")
        return min(rates, default=0.0)

    capacity = value("oil_capacity", tank)
    initial = value("oil_left", capacity)
    if initial > capacity:
        raise ValueError("Fuel exceeds tank capacity")
    return dict(oil_left=initial, oil_capacity=capacity, status="空闲", remaining_time=0.0,
                work_speed=lower_bound("work_speed_range"), work_area=lower_bound("work_area_range"),
                road_speed=value("road_speed", speed), refuel_time=value("refuel_time", refuel),
                safe_oil_threshold=value("safe_oil_threshold", reserve))
