"""T1 advisory reference, Python 3.11+. Closed, validated features only.
This module does not collect data, authorize trading, or infer data readiness.
Use Decimal from strings. Each bar end is an exclusive UTC epoch in seconds.
"""
from dataclasses import dataclass
from decimal import Decimal as D
from typing import Sequence

NORMAL, TRAP, FLUSH, RIDE = "NORMAL", "TRAP_WARNING", "FLUSH_OPPORTUNITY", "TREND_RIDE"
STEP = 14400
WINDOW = 540
MAX_WAIT = 3
MAX_FLUSH = 12


class DataError(ValueError):
    """Caller must publish a blocking status, never NORMAL."""


def check(x):
    if not isinstance(x, D) or not x.is_finite():
        raise DataError("expected finite Decimal")


def rank(current: D, prior: Sequence[D]) -> D:
    """Prior observations only. Caller checks alignment and coverage."""
    if len(prior) != WINDOW:
        raise DataError("need exactly 540 prior observations")
    check(current)
    for x in prior:
        check(x)
    return D(100) * (sum(x < current for x in prior)
                     + D(sum(x == current for x in prior)) / 2) / WINDOW


def carry24(intervals: Sequence[tuple[int, int, D]], end: int) -> D:
    """Settled funding for the 24h ending at latest due settlement.
    Each tuple = verified UTC start/end seconds, realized rate for that period.
    Provider schedule validation and latest-due check belong to the adapter.
    """
    if not intervals:
        raise DataError("no funding")
    cursor = end
    total = D(0)
    for a, b, r in reversed(intervals):
        check(r)
        if b != cursor or b-a not in (3600, 7200, 14400, 28800):
            raise DataError("funding gap, overlap or unknown interval")
        start = max(a, end-86400)
        total += r * (b-start) / (b-a)
        if start == end-86400:
            return total / 3
        cursor = a
    raise DataError("short funding history")


@dataclass(frozen=True)
class Bar:
    end: int
    close: D
    prev_low: D
    doi4: D
    doi24: D
    oi_level_rank: D
    oi_change_rank: D
    fr24: D
    fr_prev: D
    fr_rank: D
    norm: D
    cvd: D
    basis_rank: D

    @property
    def lead(self):
        return self.cvd > 0 and self.basis_rank < 85


@dataclass(frozen=True)
class State:
    end: int = 0
    name: str = NORMAL
    since: int = 0
    armed_at: int = 0
    age_flush: int = 0
    weak: int = 0
    reason: str = "INIT"

    @property
    def display(self):
        return "PENDING" if self.armed_at else self.name


def step(s: State, b: Bar) -> State:
    if (type(b.end) is not int or b.end <= 0 or b.end % STEP or
            (s.end and b.end != s.end + STEP)):
        raise DataError("unaligned, repeated or missing 4h close")
    for key, value in vars(b).items():
        if key != "end":
            check(value)
    if (min(b.close, b.prev_low) <= 0 or min(b.doi4, b.doi24) <= -1 or
            any(not 0 <= r <= 100 for r in
                (b.oi_level_rank, b.oi_change_rank, b.fr_rank, b.basis_rank))):
        raise DataError("invalid price, open interest change or rank")

    def out(name, why, armed=0, age=0, weak=0):
        since = s.since if s.since and s.name == name else b.end
        return State(b.end, name, since, armed, age, weak, why)

    lower = b.close < b.prev_low
    abort = lower and b.doi4 > D("0.005")
    arm = (b.oi_change_rank <= 10 and b.doi24 <= D("-0.03") and
           b.norm <= -1 and (b.fr24 < b.fr_prev or b.fr24 <= D("0.0001")))
    reset = b.fr_rank <= 60 and b.oi_change_rank <= 50
    trap = ((b.oi_level_rank >= 85 or b.oi_change_rank >= 85)
            and b.doi24 > 0 and b.fr_rank >= 85 and b.fr24 >= D("0.00015")
            and (b.norm <= 1 or not b.lead))
    ride = (b.norm >= 1 and b.lead and b.fr_rank <= 70 and b.oi_change_rank >= 40)

    # A fresh low invalidates an active recovery even without renewed OI.
    if s.armed_at or (s.name == FLUSH and s.age_flush < MAX_FLUSH):
        if abort:
            return out(TRAP, "NEW_LOW_WITH_OI_REBUILD")
    if s.name == FLUSH and s.age_flush < MAX_FLUSH and not lower:
        return out(FLUSH, "WINDOW_HELD", age=s.age_flush + 1)

    if s.armed_at:
        if b.doi4 >= D("-0.0025") and not lower:
            return out(FLUSH, "LATER_CLOSE_STABILIZED", age=1)
        waiting = s.armed_at if b.end - s.armed_at < MAX_WAIT * STEP else 0
    else:
        waiting = b.end if arm else 0
    if waiting:
        # Preserve an unreleased trap. Never let a pending setup show a normal cue.
        held = trap or (s.name == TRAP and not reset)
        return out(TRAP if held else NORMAL, "AWAIT_STABILIZATION", armed=waiting)

    if trap:
        return out(TRAP, "CROWDING")
    if s.name == TRAP and not reset:
        return out(TRAP, "RESET_INCOMPLETE")
    if ride:
        return out(RIDE, "SPOT_CONFIRMATION_PROXY")
    if s.name == RIDE:
        weak = s.weak + 1 if not b.lead or b.norm <= 0 else 0
        if weak < 2:
            return out(RIDE, "FIRST_WEAK_CLOSE" if weak else "TREND_HELD", weak=weak)
    why = ("ARM_EXPIRED" if s.armed_at else
           "LOW_BROKEN" if s.name == FLUSH and s.age_flush < MAX_FLUSH and lower else
           "WINDOW_ENDED" if s.name == FLUSH else
           "QUIET_RESET" if s.name == TRAP else
           "TWO_WEAK_CLOSES" if s.name == RIDE else "NO_OVERRIDE")
    return out(NORMAL, why)


def replay(bars: Sequence[Bar], expected_end: int) -> list[State]:
    """Use a fixed origin. Abandon entire run on failure."""
    if not bars or bars[-1].end != expected_end:
        raise DataError("latest completed close missing or future bar")
    history = []
    state = State()
    for bar in bars:
        state = step(state, bar)
        history.append(state)
    return history
