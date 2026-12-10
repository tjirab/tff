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


def extract_ast_span(node: t.Any) -> tuple[int | None, int | None, int | None, int | None]:
    """Extract 1-based ``(line, col, end_line, end_col)`` span from a SQLGlot AST node."""
    if node is None:
        return None, None, None, None

    best_start: tuple[int, int] | None = None
    best_end: tuple[int, int] | None = None
    walk_fn = getattr(node, "walk", None)
    nodes = walk_fn() if callable(walk_fn) else (node,)
    for item in nodes:
        meta = getattr(item, "meta", None)
        if not isinstance(meta, dict) or not isinstance(meta.get("line"), int):
            continue
        line = int(meta["line"])
        col = meta["col"] if isinstance(meta.get("col"), int) else 1
        end_line = meta["end_line"] if isinstance(meta.get("end_line"), int) else line
        start_off, end_off = meta.get("start"), meta.get("end")
        width = (
            max(0, end_off - start_off)
            if isinstance(start_off, int) and isinstance(end_off, int)
            else 0
        )
        start_pos = (line, max(1, col - width))
        end_pos = (end_line, col + 1)
        if best_start is None or start_pos < best_start:
            best_start = start_pos
        if best_end is None or end_pos > best_end:
            best_end = end_pos

    if best_start is None or best_end is None:
        return None, None, None, None
    return best_start[0], best_start[1], best_end[0], best_end[1]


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

