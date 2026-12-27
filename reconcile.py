"""Time evidence and the decision for one repair with one authoritative hold."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum


def utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("A timestamp must include its UTC offset")
    return value.astimezone(timezone.utc)


class Decision(str, Enum):
    WAIT_REPORT = "wait for report"
    WAIT_HOLD = "wait for hold"
    ACCEPT = "accept: finished before hold"
    CONFLICT = "conflict: finished after hold"
    OVERLAP = "review: hold within possible finish window"
    DISAGREEMENT = "review: reports disagree"
    INVALID_CLOCK = "review: finish window starts after receipt"


@dataclass(frozen=True)
class Finish:
    recorded_at: datetime
    error_seconds: int

    def __post_init__(self) -> None:
        if type(self.error_seconds) is not int or self.error_seconds < 0:
            raise ValueError("Clock error must be a nonnegative integer in seconds")
        object.__setattr__(self, "recorded_at", utc(self.recorded_at))
        try:
            self.window()
        except OverflowError as exc:
            raise ValueError("Finish window exceeds the supported date range") from exc

    def window(self) -> tuple[datetime, datetime]:
        radius = timedelta(seconds=self.error_seconds)
        return self.recorded_at - radius, self.recorded_at + radius

    def compare(self, held_at: datetime, received_at: datetime) -> Decision:
        earliest, latest = self.window()
        hold = utc(held_at)
        # A late upload says nothing about whether work finished before a hold.
        # An impossibly early receipt does invalidate the supplied clock bound.
        if earliest > utc(received_at):
            return Decision.INVALID_CLOCK
        if latest < hold:
            return Decision.ACCEPT
        if earliest > hold:
            return Decision.CONFLICT
        return Decision.OVERLAP
