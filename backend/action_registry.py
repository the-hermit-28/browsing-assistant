"""Action registry for the floating bottom-right Scan button menu.

v1 registers ONLY "autofill". Future features (e.g., Feature C Website Guidance)
can plug in by calling register_action() without redesigning the menu or API.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class ScanAction:
    id: str
    label: str
    description: str
    enabled: bool = True


_ACTION_REGISTRY: dict[str, ScanAction] = {}


def register_action(action: ScanAction) -> None:
    """Register or replace a Scan menu action."""
    _ACTION_REGISTRY[action.id] = action


def get_enabled_actions() -> list[dict]:
    """Return all enabled Scan actions in registration order."""
    return [asdict(action) for action in _ACTION_REGISTRY.values() if action.enabled]


# --- v1 Default Registration (ONLY Autofill) ---
register_action(
    ScanAction(
        id="autofill",
        label="Autofill",
        description="Match and fill visible form fields from your encrypted local vault.",
        enabled=True,
    )
)
