"""Rule to ban SELECT * expressions."""

from __future__ import annotations

import sqlglot.expressions as exp

from tff.core.model import ModelRepresentation
from tff.core.rules.base import Rule, RuleViolation


class BanSelectStar(Rule):
    """Ban SELECT * expressions in configured layers."""
    name = "banselectstar"
    is_fixable = False

    def check_model(self, model: ModelRepresentation) -> RuleViolation | None:
        rule_config = self.config.rules.ban_select_star
        if model.is_symbolic:
            return None

        if not self.should_run_on_model(rule_config, model):
            return None

        parsed = model.ast
        if parsed is None:
            return None

        for star in parsed.find_all(exp.Star):
            if isinstance(star.parent, (exp.Count, exp.Distinct)) and star.find_ancestor(exp.Count) is not None:
                continue
            return self.violation(
                ["SELECT * is prohibited. Explicitly name your columns to reduce coupling."]
            )
        return None
