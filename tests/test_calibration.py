from bot.calibration import aggregate, conf_bin, COST_PCT


def test_aggregate_expectancy():
    acc = {("scanner:RSI_OVERBOUGHT", 4): [(1.0, True), (2.0, True), (-1.0, False), (-3.0, False)]}
    s = aggregate(acc)[("scanner:RSI_OVERBOUGHT", 4)]
    assert s["n"] == 4 and s["hits"] == 2
    assert s["avg_win"] == 1.5 and s["avg_loss"] == -2.0
    assert abs(s["expectancy"] - (0.5 * 1.5 + 0.5 * -2.0 - COST_PCT)) < 1e-6


def test_conf_bin():
    assert conf_bin(35) == "conf0-39"
    assert conf_bin(72) == "conf60-79"
    assert conf_bin(None) is None