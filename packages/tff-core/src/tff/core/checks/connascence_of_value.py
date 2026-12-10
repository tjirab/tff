"""Connascence of Value (CoV) check."""

from __future__ import annotations

from collections import defaultdict

import sqlglot.expressions as exp

from tff.core.model import ModelRepresentation
from tff.core.config import FitnessFunctionsConfig
from tff.core.report import LintFinding
from tff.core.utils.paths import model_path_relative, get_layer_from_path

COV_DOCS_URL = "https://tff.readthedocs.io/en/latest/rules_and_checks/#connascence-of-value-connascence_of_value"
_SYNTHETIC_PARSER_TOKENS = ("__jinja_var__", "__dataform_var__", "__sqlmesh_macro__")


def get_literal_value(node: exp.Literal) -> str:
    val = node.this
    p = node.parent
    while isinstance(p, exp.Paren):
        p = p.parent
    if isinstance(p, exp.Neg):
        return f"-{val}"
    return val


def format_literal_display(val: str, max_len: int = 80) -> str:
    """Format a literal value safely for display in messages and reports.

    Escapes newlines, carriage returns, and control characters to prevent breaking
    markdown formatting, CLI output, or PR comment tables. Truncates strings longer
    than `max_len` to prevent table bloat and payload size issues.
    """
    escaped = (
        val.replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
        .replace("\f", "\\f")
        .replace("\v", "\\v")
    )
    if max_len > 0 and len(escaped) > max_len:
        return f"{escaped[:max_len]}..."
    return escaped


def is_ignored_literal(node: exp.Literal) -> bool:
    # 1. Skip literals in LIMIT or OFFSET clauses
    p = node.parent
    while p:
        if isinstance(p, (exp.Limit, exp.Offset)):
            return True
        p = p.parent

    # 2. Skip data type definitions/parameters, e.g. decimal(15, 2), varchar(255)
    if node.find_ancestor(exp.DataTypeParam, exp.DataType):
        return True

    target = node
    while isinstance(target.parent, (exp.Paren, exp.Neg)):
        target = target.parent
    parent = target.parent
    if not parent:
        return False

    # 3. Round / Trunc precision/decimals argument, e.g. round(val, 2)
    if isinstance(parent, (exp.Round, exp.Trunc)) and target == parent.args.get(
        "decimals"
    ):
        return True

    # 4. Split / SplitPart delimiter or part index, e.g. split_part(email, '@', 2), split(email, '@')
    if isinstance(parent, (exp.Split, exp.SplitPart)) and target != parent.this:
        return True

    # 5. Positional slicing/substring functions
    if isinstance(parent, exp.Substring) and target != parent.this:
        return True
    if isinstance(parent, (exp.Left, exp.Right)) and target == parent.args.get(
        "expression"
    ):
        return True

    # 6. String concatenation operator (||)
    if isinstance(parent, exp.DPipe):
        return True

    # 7. Separator in concat_ws
    if isinstance(parent, exp.ConcatWs) and target == parent.expressions[0]:
        return True

    # 8. Divisor in arithmetic division, e.g. amount / 100.00 (cents to dollars divisor)
    if isinstance(parent, (exp.Div, exp.IntDiv)) and target == parent.args.get(
        "expression"
    ):
        return True

    # 9. Key or index in subscript/bracket access, e.g. obj['status'], payload[0]
    if isinstance(parent, exp.Bracket) and target in parent.expressions:
        return True

    # 10. Semi-structured, struct, or JSON property extraction, e.g. GET(obj, 'status'), STRUCT_EXTRACT(data, 'status')
    if isinstance(
        parent,
        (exp.StructExtract, exp.GetExtract, exp.JSONExtract, exp.JSONExtractScalar),
    ) and target == parent.args.get("expression"):
        return True

    # 11. Initcap delimiter argument (synthetically attached by sqlglot or explicit), e.g. initcap(name), initcap(name, ' -')
    if isinstance(parent, exp.Initcap) and target != parent.this:
        return True

    # 12. ArrayToString delimiter argument, e.g. array_to_string(arr, ', ')
    if isinstance(parent, exp.ArrayToString) and target != parent.this:
        return True

    # 13. GroupConcat / StringAgg / Listagg separator argument, e.g. string_agg(col, ', '), group_concat(col, ', ')
    if isinstance(parent, exp.GroupConcat) and target == parent.args.get("separator"):
        return True

    return False


def collect_connascence_of_value_findings(
    models: dict[str, ModelRepresentation], config: FitnessFunctionsConfig
) -> list[LintFinding]:
    rule_config = config.checks.connascence_of_value
    if not rule_config.enabled:
        return []

    # Map: lowercased_val -> list of occurrences (unique per model)
    value_occurrences: dict[str, list[dict]] = defaultdict(list)

    ignored_values_lower = {v.lower() for v in rule_config.ignored_values}
    ignored_punctuation_set = set(rule_config.ignored_punctuation)
    ignored_punctuation_chars = "".join(rule_config.ignored_punctuation)

    for model_name, model in models.items():
        if model.is_external or model.is_symbolic:
            continue

        layer = get_layer_from_path(model.path, layer_order=config.layers.order)
        if not rule_config.should_run(layer):
            continue

        parsed = model.ast
        if parsed is None:
            continue

        seen_in_model: set[str] = set()
        for node in parsed.walk():
            if isinstance(node, exp.Literal):
                if is_ignored_literal(node):
                    continue

                val = get_literal_value(node)
                if node.is_string and any(tok in val for tok in _SYNTHETIC_PARSER_TOKENS):
                    continue
                val_lower = val.lower()

                if (
                    node.is_string
                    and rule_config.min_length > 0
                    and len(val) < rule_config.min_length
                ):
                    continue

                if val_lower in ignored_values_lower:
                    continue

                if (
                    val in ignored_punctuation_set
                    or val_lower in {p.lower() for p in ignored_punctuation_set}
                    or (
                        ignored_punctuation_chars
                        and val.strip() in ignored_punctuation_set
                        and all(c in ignored_punctuation_chars for c in val)
                    )
                ):
                    continue

                if val_lower in seen_in_model:
                    continue
                seen_in_model.add(val_lower)

                value_occurrences[val_lower].append(
                    {
                        "model": model.name,
                        "path": model.path,
                        "val": val,
                    }
                )

    findings: list[LintFinding] = []
    # Identify values that occur across at least min_occurrences unique models
    for val_lower, occurrences in value_occurrences.items():
        if len(occurrences) >= rule_config.min_occurrences:
            for i, occ in enumerate(occurrences):
                other_models = [
                    f"'{o['model']}'" for j, o in enumerate(occurrences) if j != i
                ]
                if len(other_models) == 1:
                    others_str = f"model {other_models[0]}"
                elif len(other_models) == 2:
                    others_str = f"models {other_models[0]} and {other_models[1]}"
                else:
                    others_str = f"models {', '.join(other_models[:-1])}, and {other_models[-1]}"

                severity_type = (
                    "error" if rule_config.severity == "error" else "warning"
                )

                display_val = format_literal_display(occ["val"])
                message = (
                    f"Literal '{display_val}' is duplicated in {others_str}, risking silent drift when business values change. "
                    f"Centralize via macro, seed, or upstream model. See {COV_DOCS_URL}"
                )

                findings.append(
                    LintFinding(
                        check="connascence_of_value",
                        severity=severity_type,
                        model=occ["model"],
                        path=model_path_relative(occ),
                        message=message,
                    )
                )

    return findings
