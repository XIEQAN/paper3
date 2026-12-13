import pytest

from opinion_morality.guards import check_holdout, check_span


def test_versioned_spans() -> None:
    focal = {"raw": " 🙂甲错了，甲道歉", "clean": "🙂甲错了，甲道歉"}  # noqa: RUF001
    check_span(focal, "raw", 6, 7, "甲")
    check_span(focal, "clean", 2, 4, "错了")
    with pytest.raises(ValueError, match="does not match"):
        check_span(focal, "clean", 6, 7, "甲")
    with pytest.raises(ValueError, match="version"):
        check_span(focal, "parent", 0, 1, "甲")
    for start, end in [(-1, 1), (0, 0), (0, 10), (True, 2)]:
        with pytest.raises(ValueError, match="span"):
            check_span(focal, "raw", start, end, "甲")


def test_holdout_does_not_reach_retrieval_or_tuning() -> None:
    check_holdout(["00000000000000000001"], cases=["1"], tuning=["2"])
    for part in ("cases", "tuning", "codebook"):
        with pytest.raises(ValueError, match=part):
            check_holdout(["01"], **{part: ["02", "01"]})
    for frozen in ([], [""], ["01", "01"], [1]):
        with pytest.raises(ValueError):
            check_holdout(frozen, cases=["02"])
    with pytest.raises(ValueError):
        check_holdout(["01"], tuning=[None])


def test_holdout_rejects_character_iteration_and_padded_keys() -> None:
    for malformed in ("id01", ["id01 "]):
        with pytest.raises(ValueError):
            check_holdout(["id01"], cases=malformed)
        with pytest.raises(ValueError):
            check_holdout(malformed, cases=["id01"])
