"""
Small caches kept on an object or in a module: made on first use, and emptied when full instead of growing.
Each keeps its own limit (the pieces of one outfit, a few clips, every effect file), so they stay separate.
"""

from __future__ import annotations


class Bounded(dict):
    """A dict that empties itself before a new key would take it past limit (None: no limit)."""

    def __init__(self, limit: int | None = None):
        super().__init__()
        self.limit = limit

    def __setitem__(self, key, value):
        if self.limit is not None and key not in self and len(self) >= self.limit:
            self.clear()
        super().__setitem__(key, value)


def cache_of(owner, name: str, limit: int | None = None, kind=None):
    """owner's cache called name (a Bounded dict, or a new kind() such as set), made the first time it is asked for."""
    found = owner.__dict__.get(name)
    if found is None:
        found = owner.__dict__[name] = Bounded(limit) if kind is None else kind()
    return found


__all__ = ["Bounded", "cache_of"]
