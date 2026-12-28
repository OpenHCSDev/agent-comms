"""How long ago something happened, rounded down to the largest unit that fits: what a
message header says first ("5 min ago") and what a sidebar row says in a few cells ("5m")."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar


@dataclass(frozen=True, slots=True)
class ElapsedUnit:
    """One rung of the ladder; a rung covers its own span up to the next rung's."""

    seconds: float
    word: str = ""
    short: str = ""
    plural: str = "s"

    def spoken(self, amount: int) -> str:
        return f"{amount} {self.word}{'' if amount == 1 else self.plural} ago"

    def compact(self, amount: int) -> str:
        return f"{amount}{self.short}"


@dataclass(frozen=True, slots=True)
class JustNow(ElapsedUnit):
    seconds: float = 0

    def spoken(self, amount: int) -> str:
        return "now"

    def compact(self, amount: int) -> str:
        return "now"


@dataclass(frozen=True)
class Elapsed:
    """The time from `at` to a reading of the clock, on the largest rung it reaches."""

    ladder: ClassVar[tuple[ElapsedUnit, ...]] = (
        JustNow(),
        ElapsedUnit(60, "min", "m", plural=""),
        ElapsedUnit(3600, "hour", "h"),
        ElapsedUnit(86400, "day", "d"),
        ElapsedUnit(30 * 86400, "month", "mo"),
        ElapsedUnit(365 * 86400, "year", "y"),
    )

    at: float
    unit: ElapsedUnit
    amount: int

    @classmethod
    def between(cls, at: float, now: float) -> Elapsed:
        span = max(0.0, now - at)
        unit = [rung for rung in cls.ladder if rung.seconds <= span][-1]
        return cls(at, unit, int(span // unit.seconds) if unit.seconds else 0)

    def spoken(self) -> str:
        return self.unit.spoken(self.amount)

    def compact(self) -> str:
        return self.unit.compact(self.amount)

    def changes_at(self) -> float:
        """The clock reading at which its wording next changes."""
        higher = self.ladder[self.ladder.index(self.unit) + 1 :]
        step = self.unit.seconds or higher[0].seconds
        following = self.at + (self.amount + 1) * step
        return min((following, *(self.at + rung.seconds for rung in higher)))
