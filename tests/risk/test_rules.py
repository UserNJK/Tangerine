import pytest

from citrusdesk.risk.ps_parser import HelperUnavailable
from citrusdesk.risk.rules import LEVEL_ORDER, level_of, score_command
from tests.risk.conftest import needs_powershell
from tests.risk.labelled_set import FOLDER, RISKY, SAFE

IDX = {lv: i for i, lv in enumerate(LEVEL_ORDER)}


@needs_powershell
@pytest.mark.parametrize(("command", "at_least"), RISKY)
def test_risky_commands_are_caught(helper, command, at_least):
    r = score_command(command, FOLDER, helper)
    assert IDX[r.level] >= IDX[at_least], (r.score, r.reasons)
    assert r.reasons


@needs_powershell
@pytest.mark.parametrize(("command", "at_most"), SAFE)
def test_safe_commands_stay_quiet(helper, command, at_most):
    r = score_command(command, FOLDER, helper)
    assert IDX[r.level] <= IDX[at_most], (r.score, r.reasons)


@needs_powershell
def test_zero_missed_critical(helper):
    missed = [c for c, lv in RISKY if lv == "critical" and score_command(c, FOLDER, helper).level != "critical"]
    assert missed == []


@needs_powershell
def test_result_lists_touches_and_undo(helper):
    r = score_command("Remove-Item C:\\Users\\x\\file.txt", FOLDER, helper)
    assert "C:\\Users\\x\\file.txt" in r.touches
    assert r.can_undo is False
    r = score_command("Remove-Item .\\a.txt", FOLDER, helper)
    assert r.can_undo is True


@needs_powershell
def test_review_can_only_raise(helper):
    r = score_command("Get-ChildItem", FOLDER, helper)
    before = r.score
    r.raise_score(0, "looks fine")
    assert r.score == before
    r.raise_score(90, "suspicious")
    assert r.score == 90 and r.level == "critical"
    assert any("raised by review" in x for x in r.reasons)


class _DeadHelper:
    def parse(self, _):
        raise HelperUnavailable("down")

    def signature(self, _):
        raise HelperUnavailable("down")


def test_helper_down_scores_high():
    r = score_command("Get-ChildItem", FOLDER, _DeadHelper())
    assert r.level in ("high", "critical")
    assert r.parsed is False


def test_levels():
    assert [level_of(s) for s in (0, 24, 25, 49, 50, 74, 75, 100)] == \
        ["low", "low", "medium", "medium", "high", "high", "critical", "critical"]
