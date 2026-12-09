"""Template for a Python strategy. It never signals; copy it, replace the rule
with independently tested logic, and add a look-ahead test for it."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


class ExampleStrategy:
    name = "example-unproven"

    def signal(self, symbol: str, history: Sequence[Mapping[str, Any]]) -> bool:
        """History ends at the decision bar. Replace with tested rules."""
        return False
