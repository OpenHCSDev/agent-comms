"""How long ago something happened, rounded down to the largest unit that fits: what a
message header says first ("5 min ago") and what a sidebar row says in a few cells ("5m")."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar


class ElapsedUnit:
    """One rung of the ladder; a rung covers its own span up to the next rung's."""

    seconds: ClassVar[float]
    word: ClassVar[str]
    short: ClassVar[str]

    @classmethod
    def spoken(cls, amount: int) -> str:
        return f"{amount} {cls.word}{'' if amount == 1 else 's'} ago"

    @classmethod
    def compact(cls, amount: int) -> str:
        return f"{amount}{cls.short}"

    @classmethod
    def ladder(cls) -> tuple[type[ElapsedUnit], ...]:
        """Every rung, smallest first."""
        return tuple(sorted(cls.__subclasses__(), key=lambda unit: unit.seconds))


class JustNow(ElapsedUnit):
    seconds = 0

    @classmethod
    def spoken(cls, amount: int) -> str:
        return "now"

    @classmethod
    def compact(cls, amount: int) -> str:
        return "now"


class MinuteElapsed(ElapsedUnit):
    seconds = 60
    word = "min"
    short = "m"

    @classmethod
    def spoken(cls, amount: int) -> str:
        return f"{amount} min ago"


class HourElapsed(ElapsedUnit):
    seconds = 3600
    word = "hour"
    short = "h"


class DayElapsed(ElapsedUnit):
    seconds = 86400
    word = "day"
    short = "d"


class MonthElapsed(ElapsedUnit):
    seconds = 30 * 86400
    word = "month"
    short = "mo"


class YearElapsed(ElapsedUnit):
    seconds = 365 * 86400
    word = "year"
    short = "y"


@dataclass(frozen=True)
class Elapsed:
    """The time from `at` to a reading of the clock, on the largest rung it reaches."""

    at: float
    unit: type[ElapsedUnit]
    amount: int

    @classmethod
    def between(cls, at: float, now: float) -> Elapsed:
        span = max(0.0, now - at)
        unit = [rung for rung in ElapsedUnit.ladder() if rung.seconds <= span][-1]
        return cls(at, unit, int(span // unit.seconds) if unit.seconds else 0)

    def spoken(self) -> str:
        return self.unit.spoken(self.amount)

    def compact(self) -> str:
        return self.unit.compact(self.amount)

    def changes_at(self) -> float:
        """The clock reading at which its wording next changes."""
        ladder = ElapsedUnit.ladder()
        higher = ladder[ladder.index(self.unit) + 1 :]
        step = self.unit.seconds or higher[0].seconds
        following = self.at + (self.amount + 1) * step
        return min((following, *(self.at + rung.seconds for rung in higher)))
