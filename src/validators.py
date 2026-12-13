
def validate_inputs(p: dict) -> dict[str, str]:
    """返回 {字段名: 错误信息}，空 dict 表示全部通过"""
    errors = {}

    def check(key, cond, msg):
        if not cond:
            errors[key] = msg

    check("capacity", 0.5 <= p["capacity"] <= 50000, "装机容量需在 0.5–50000 kW")
    check("hours", 800 <= p["hours"] <= 2600, "等效满发小时需在 800–2600 h")
    check("pr", 0.60 <= p["pr"] <= 0.95, "PR 需在 0.60–0.95，传 0.8 不是 80")
    check("d1", 0 <= p["d1"] <= 10, "首年衰减率需在 0–10%")
    check("d2", 0 <= p["d2"] <= 5, "后续年衰减率需在 0–5%")
    check("price", 0.1 <= p["price"] <= 1.5, "电价需在 0.1–1.5 元/kWh")
    check("investment", p["investment"] > 0, "总投资必须 > 0")
    check("opex", p["opex"] >= 0, "年运维成本不能为负")
    check("years", 1 <= p["years"] <= 30, "测算年限需在 1–30 年")
    return errors