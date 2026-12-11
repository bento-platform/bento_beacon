from bento_beacon.utils.censorship import censor_count, round_count


def test_round_count():
    assert round_count(37, 5) == 35
    assert round_count(38, 5) == 40
    assert round_count(40, 5) == 40
    assert round_count(37, 0) == 37  # no rounding


def test_censor_count_no_rounding():
    assert censor_count(5, 5, 0) == 0
    assert censor_count(6, 5, 0) == 6


def test_censor_count_with_rounding():
    assert censor_count(3, 5, 5) == 0  # below threshold
    assert censor_count(5, 5, 5) == 0  # at threshold
    assert censor_count(9, 5, 5) == 10
    assert censor_count(37, 5, 5) == 35


def test_censor_count_never_rounds_above_threshold_down_to_zero():
    # threshold 1, rounding 10: 2 rounds to 0, but passed the threshold so shows as 10
    assert censor_count(2, 1, 10) == 10
