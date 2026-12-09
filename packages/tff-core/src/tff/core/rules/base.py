from __future__ import annotations

import typing as t
from dataclasses import dataclass

if t.TYPE_CHECKING:
    from tff.core.config import FitnessFunctionsConfig
    from tff.core.model import ModelRepresentation


@dataclass
class RuleViolation:
    violation_msg: str | list[str]
    line: int | None = None
    col: int | None = None
    end_line: int | None = None
    end_col: int | None = None


class Rule:
    name: str = ""
    maturity: str = "stable"
    docs_url: str | None = None
    help_url: str | None = None

    def __init__(self, config: FitnessFunctionsConfig | None = None) -> None:
        self._config = config

    @property
    def config(self) -> FitnessFunctionsConfig:
        cfg = getattr(self, "_config", None)
        if cfg is None:
            from tff.core.config import FitnessFunctionsConfig

            cfg = FitnessFunctionsConfig()
            self._config = cfg
        return cfg

    @config.setter
    def config(self, value: FitnessFunctionsConfig | None) -> None:
        self._config = value

    def check_model(self, model: ModelRepresentation) -> RuleViolation | None:
        raise NotImplementedError()

    def violation(
        self,
        message: str | list[str] = "",
        line: int | None = None,
        col: int | None = None,
        end_line: int | None = None,
        end_col: int | None = None,
    ) -> RuleViolation:
        if not message:
            message = self.__doc__ or ""
        return RuleViolation(
            violation_msg=message,
            line=line,
            col=col,
            end_line=end_line,
            end_col=end_col,
        )

    def get_rule_config(self, rule_name: str | None = None) -> t.Any:
        """Retrieve the configuration object or dict for this rule from config.rules."""
        name = (rule_name or getattr(self, "name", None) or self.__class__.__name__).lower().replace("-", "").replace("_", "")
        rules_cfg = getattr(self.config, "rules", None)
        if rules_cfg is None:
            return None
        entries = dict(getattr(rules_cfg, "__dict__", {}))
        if hasattr(rules_cfg, "model_extra") and rules_cfg.model_extra:
            entries.update(rules_cfg.model_extra)
        for k, v in entries.items():
            if k.lower().replace("-", "").replace("_", "") == name:
                return v
        return None

    def should_run_on_model(
        self, rule_config: t.Any, model: ModelRepresentation
    ) -> bool:
        """Evaluate whether rule_config applies to model considering path and prefix layers."""
        from tff.core.utils.paths import should_run_for_model

        return should_run_for_model(rule_config, model, self.config.layers)

