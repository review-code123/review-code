
LEVEL_SUITABLE = "适宜"
LEVEL_MARGINAL = "临界"
LEVEL_LOW = "偏低"
LEVEL_HIGH = "偏高"
LEVEL_RESTRICTED = "受限"


def classify(val, min_v, max_v, mode="range"):

    span = max_v - min_v

    if mode == "below_max":
        if val >= max_v:
            return LEVEL_RESTRICTED
        if span > 0 and (max_v - val) <= span * 0.1:
            return LEVEL_MARGINAL
        return LEVEL_SUITABLE

    if val < min_v:
        return LEVEL_LOW
    if val > max_v:
        return LEVEL_HIGH
    if span > 0 and (val - min_v <= span * 0.1 or max_v - val <= span * 0.1):
        return LEVEL_MARGINAL
    return LEVEL_SUITABLE


def _describe_metric(metric):

    level = classify(metric["val"], metric["min"], metric["max"],
                     metric.get("mode", "range"))
    name = metric["name"]

    if level == LEVEL_SUITABLE:
        return f"{name}适宜"
    if level == LEVEL_MARGINAL:
        return f"{name}接近作业临界值"
    if level == LEVEL_LOW:
        return f"{name}偏低"
    if level == LEVEL_HIGH:
        return f"{name}偏高"
    if level == LEVEL_RESTRICTED:
        return f"{name}偏高，已超出作业上限"
    return f"{name}状态未知"


def build_condition_summary(title, metrics):

    lines = [f"{title}："]
    all_ok = all(m["passed"] for m in metrics)

    for m in metrics:
        mark = "适宜" if m["passed"] else "受限"
        lines.append(f"  - {_describe_metric(m)}（{mark}）")

    if all_ok:
        lines.append("  综合判断：环境条件满足作业要求")
    else:
        limiting = [m["name"] for m in metrics if not m["passed"]]
        lines.append("  综合判断：环境条件暂不满足作业要求，"
                     f"限制因子：{'、'.join(limiting)}")

    return "\n".join(lines)


def build_nutrient_summary(nutrients):

    lines = ["养分状态评估："]
    lacking = []
    for name, val, min_v, max_v, need in nutrients:
        if need:
            lines.append(f"  - {name}偏低，需补充")
            lacking.append(name)
        else:
            lines.append(f"  - {name}充足")

    if lacking:
        lines.append(f"  综合判断：养分不足，触发施肥（{'、'.join(lacking)}）")
    else:
        lines.append("  综合判断：养分处于目标区间，暂不触发施肥任务")

    return "\n".join(lines)


def build_maturity_summary(leaf_yellowing, root_expansion, ready):

    lines = ["成熟度评估："]
    lines.append(f"  - 叶片黄化程度：{leaf_yellowing}")
    lines.append(f"  - 根部膨大程度：{root_expansion}")
    if ready:
        lines.append("  综合判断：成熟度达标，可安排采收")
    else:
        lines.append("  综合判断：成熟度未达标，暂不触发采收任务")
    return "\n".join(lines)


def build_conclusion(has_tasks, limiting_factors=None):

    if has_tasks:
        return "综合结论：已生成田间管理任务"

    if limiting_factors:
        reason = "；".join(limiting_factors)
        return f"综合结论：未生成任务\n原因：{reason}"
    return "综合结论：当前无需新增田间管理任务"
