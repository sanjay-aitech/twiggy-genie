import os
from datetime import datetime, timezone
from functools import lru_cache


@lru_cache(maxsize=4)
def _fixed_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("TWIGGY_EVAL_FIXED_NOW must include a timezone.")
    return parsed.astimezone(timezone.utc)


def utc_now() -> datetime:
    fixed = os.getenv("TWIGGY_EVAL_FIXED_NOW")
    if fixed:
        return _fixed_time(fixed)
    return datetime.now(timezone.utc)
