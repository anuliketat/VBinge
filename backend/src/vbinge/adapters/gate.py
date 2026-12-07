"""Source gate (spec section 4): an adapter can only be built from a fully reviewed, enabled entry."""

from __future__ import annotations

from vbinge.adapters.errors import SourceDisabled
from vbinge.settings import SourceEntry, get_config


def require_enabled(source_key: str, entry: SourceEntry | None = None) -> SourceEntry:
    """Return the source entry or raise SourceDisabled. `entry` is injectable for tests."""
    if entry is None:
        entry = get_config().sources.sources.get(source_key)
    if entry is None:
        raise SourceDisabled(f"source '{source_key}' is not in the source register", source=source_key)
    if not entry.enabled:
        raise SourceDisabled(f"source '{source_key}' is disabled", source=source_key)
    if not entry.gate_complete:
        raise SourceDisabled(f"source '{source_key}' has an incomplete source gate", source=source_key)
    if not entry.reviewed_by or not entry.reviewed_at:
        raise SourceDisabled(f"source '{source_key}' has not been reviewed", source=source_key)
    return entry
