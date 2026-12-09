from pathlib import Path
from unittest.mock import MagicMock

import pytest
from sqlmesh.core.model import Model as SqlMeshModel

from tff.core.config import load_fitness_config, FitnessFunctionsConfig
from tff.core.rules import ALL_RULES
from tff.sqlmesh.loader import map_sqlmesh_model, wrap_core_rule, FitnessLoader


def test_all_rules_have_unique_names() -> None:
    names = [rule.name for rule in ALL_RULES]
    assert len(names) == len(set(names))
    assert "classificationmacros" in names
    assert "martmodelnamingconvention" in names


def test_load_fitness_config_from_fixture(tmp_path: Path) -> None:
    yaml_path = tmp_path / "fitness_functions.yaml"
    yaml_path.write_text("checks:\n  layer_integrity:\n    enabled: false\n", encoding="utf-8")
    config = load_fitness_config(tmp_path, config_path=yaml_path)
    assert config.checks.layer_integrity.enabled is False


def test_map_sqlmesh_model_with_audits() -> None:
    mock_model = MagicMock(spec=SqlMeshModel)
    mock_model.name = "my_model"
    mock_model._path = Path("models/my_model.sql")
    mock_model.dialect = "duckdb"
    mock_model.kind = MagicMock()
    mock_model.kind.is_symbolic = False
    mock_model.kind.name = "FULL"
    mock_model.columns_to_types = {"id": "int"}
    mock_model.depends_on = {"dep_model"}
    mock_model.description = "My desc"
    mock_model.owner = "data-team"
    mock_model.grains = ["id"]
    mock_model.audits = [("not_null", {"column": "id"})]

    mock_model.kind.is_view = True
    model_rep = map_sqlmesh_model(mock_model)
    assert model_rep.name == "my_model"
    assert model_rep.audits == [("not_null", {"column": "id"})]
    assert model_rep.materialized == "view"

    mock_model.kind.is_view = False
    model_rep = map_sqlmesh_model(mock_model)
    assert model_rep.materialized == "table"



def test_map_sqlmesh_model_missing_dialect() -> None:
    import pytest
    mock_model = MagicMock(spec=SqlMeshModel)
    mock_model.name = "my_model"
    mock_model._path = Path("models/my_model.sql")
    mock_model.dialect = ""
    mock_model.kind = MagicMock()
    mock_model.kind.is_symbolic = False
    mock_model.kind.name = "FULL"
    mock_model.columns_to_types = {}
    mock_model.depends_on = set()
    mock_model.description = None
    mock_model.owner = None
    mock_model.grains = []
    mock_model.audits = []

    with pytest.raises(ValueError, match="does not have a SQL dialect configured"):
        map_sqlmesh_model(mock_model)


def test_wrapped_rule_execution() -> None:
    from tff.core.rules.ban_select_star import BanSelectStar

    config = FitnessFunctionsConfig()
    config.rules.ban_select_star.enabled = True

    WrappedRuleClass = wrap_core_rule(BanSelectStar, config=config)
    rule_instance = WrappedRuleClass(context=MagicMock())

    mock_model = MagicMock(spec=SqlMeshModel)
    mock_model.name = "my_model"
    mock_model._path = Path("models/my_model.sql")
    mock_model.dialect = "duckdb"
    mock_model.kind = MagicMock()
    mock_model.kind.is_symbolic = False
    mock_model.kind.name = "FULL"
    mock_model.columns_to_types = {}
    mock_model.depends_on = set()
    mock_model.description = None
    mock_model.owner = None
    mock_model.grains = []
    mock_model.audits = []

    from unittest.mock import patch
    with patch("pathlib.Path.is_file", return_value=True), \
         patch("pathlib.Path.exists", return_value=True), \
         patch("pathlib.Path.read_text", return_value="SELECT * FROM table"):
        violation = rule_instance.check_model(mock_model)
        assert violation is not None
        assert "SELECT * is prohibited" in str(violation)


def test_fitness_loader_integration() -> None:
    from sqlmesh.core.context import Context

    fixture_path = Path(__file__).parent / "fixtures" / "sqlmesh_minimal_project"
    context = Context(paths=[str(fixture_path)], loader=FitnessLoader)

    # Verify that the FitnessLoader configured fitness settings
    assert context._loaders[0]._ff_config.checks.layer_integrity.enabled is True

    # Verify that it registered the rules into SQLMesh linter
    linter = context._linters.get("")
    assert linter is not None
    rule_names = set(linter.rules)
    assert "classificationmacros" in rule_names
    assert "sqlcomplexity" in rule_names
    # Verify local custom dummy rule was loaded
    assert "customdummyrule" in rule_names


def test_map_sqlmesh_model_query_exception() -> None:
    mock_model = MagicMock(spec=SqlMeshModel)
    mock_model.name = "my_model"
    mock_model._path = Path("models/my_model.sql")
    mock_model.dialect = "duckdb"
    mock_model.kind = MagicMock()
    mock_model.kind.is_symbolic = False
    mock_model.kind.name = "FULL"
    mock_model.columns_to_types = {}
    mock_model.depends_on = set()
    mock_model.description = None
    mock_model.owner = None
    mock_model.grains = []
    mock_model.audits = []
    mock_model.kind.is_view = False

    mock_query = MagicMock()
    mock_query.sql.side_effect = Exception("Rendering failed")
    mock_model.query = mock_query

    model_rep = map_sqlmesh_model(mock_model)
    assert model_rep.query is None


def test_fitness_loader_wraps_custom_plugin_rules(tmp_path: Path) -> None:
    from tff.core.registry import CheckRegistry
    from tff.core.rules.base import Rule, RuleViolation

    class CustomPluginRule(Rule):
        name = "custompluginrule"

        def check_model(self, model):
            return RuleViolation("custom plugin violation")

    reg = CheckRegistry.get_default()
    reg.register_rule(CustomPluginRule, id="custom_plugin_rule")
    try:
        mock_loader = MagicMock(spec=FitnessLoader)
        mock_loader._ff_config = FitnessFunctionsConfig()
        mock_loader._fitness_config = mock_loader._ff_config
        mock_loader.config_path = tmp_path
        mock_loader.config = MagicMock()
        mock_loader.config.ignore_patterns = []
        mock_loader._glob_paths.return_value = []

        rule_set = FitnessLoader._load_linting_rules(mock_loader)
        rule_names = set(rule_set.keys()) if hasattr(rule_set, "keys") else {r.name for r in rule_set}
        assert "custompluginrule" in rule_names
    finally:
        reg.unregister("custom_plugin_rule")


def test_sqlmesh_safe_mode_blocks_config_py_and_linter_py(tmp_path: Path) -> None:
    from tff.core.config import safe_mode_env
    from tff.core.exceptions import TffConfigError
    from tff.sqlmesh.adapter import SQLMeshAdapter
    from tff.sqlmesh.loader import FitnessLoader
    from tff.sqlmesh.runner import run_all_checks

    (tmp_path / "config.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
    linter_dir = tmp_path / "linter"
    linter_dir.mkdir()
    evil_rule = linter_dir / "evil.py"
    evil_rule.write_text("raise RuntimeError('boom')\n", encoding="utf-8")

    with safe_mode_env(True):
        with pytest.raises(TffConfigError, match="config.py.*--safe-mode"):
            SQLMeshAdapter().load_models(tmp_path)
        with pytest.raises(TffConfigError, match="config.py.*--safe-mode"):
            run_all_checks(project_root=tmp_path, config=FitnessFunctionsConfig(), checks=["ban_select_star"])

        mock_loader = MagicMock(spec=FitnessLoader)
        mock_loader._ff_config = FitnessFunctionsConfig()
        mock_loader.config_path = tmp_path
        mock_loader.config = MagicMock(ignore_patterns=[])
        mock_loader._glob_paths.return_value = [str(evil_rule)]
        with pytest.raises(TffConfigError, match="linter/.*--safe-mode"):
            FitnessLoader._load_linting_rules(mock_loader)



