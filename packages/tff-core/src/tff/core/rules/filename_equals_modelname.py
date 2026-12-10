"""Filename must match model name."""

from __future__ import annotations

from pathlib import Path

from tff.core.model import ModelRepresentation
from tff.core.rules.base import Rule, RuleViolation
from tff.core.utils.paths import get_layer_from_path


class FilenameEqualsModelname(Rule):
    """The filename should equal the model name."""
    name = "filenameequalsmodelname"
    is_fixable = True

    def check_model(self, model: ModelRepresentation) -> RuleViolation | None:
        rule_config = self.config.rules.filename_equals_modelname
        if not rule_config.enabled:
            return None

        layer = get_layer_from_path(model.path, layer_order=self.config.layers.order)
        if not rule_config.should_run(layer):
            return None

        p = Path(model.path)
        stem = p.stem
        if p.name.lower().endswith((".asset.yml", ".asset.yaml")):
            stem = p.name.rsplit(".", 2)[0]
        elif model.provider == "bruin" and stem.lower() == "asset" and p.parent.name != "assets":
            return None

        return (
            self.violation()
            if (model.name.split(".")[-1] != stem)
            and not model.is_symbolic
            else None
        )
