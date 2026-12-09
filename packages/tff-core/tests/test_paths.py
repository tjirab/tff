from pathlib import Path

import pytest

from conftest import _make_model
from tff.core.utils.paths import (
    get_layer_and_domain,
    get_layer_from_path,
    get_marts_domain_from_path,
    model_path_relative,
)

LAYER_ORDER = ["1.staging", "2.refined", "marts"]


@pytest.mark.parametrize(
    "path,layer_order,expected",
    [
        ("models/1.staging/my_model.sql", LAYER_ORDER, "1.staging"),
        ("models/source_a/1.staging/my_model.sql", LAYER_ORDER, "1.staging"),
        # If no segment in the path matches the config, fallback to the segment directly under models/
        ("models/some_unknown_layer/my_model.sql", LAYER_ORDER, "some_unknown_layer"),
        ("models/staging/my_model.sql", None, "staging"),
    ],
)
def test_get_layer_from_path(path: str, layer_order: list[str] | None, expected: str):
    if layer_order is not None:
        assert get_layer_from_path(path, layer_order=layer_order) == expected
    else:
        assert get_layer_from_path(path) == expected


@pytest.mark.parametrize(
    "path,expected",
    [
        ("models/marts/finance/my_model.sql", "finance"),
        ("models/finance/marts/my_model.sql", "finance"),
    ],
)
def test_get_marts_domain_from_path(path: str, expected: str):
    assert get_marts_domain_from_path(path, "marts") == expected


@pytest.mark.parametrize(
    "path,layer_order,expected",
    [
        ("models/1.staging/finance/my_model.sql", LAYER_ORDER, ("1.staging", "finance")),
        ("models/finance/1.staging/my_model.sql", LAYER_ORDER, ("1.staging", "finance")),
        ("models/1.staging/my_model.sql", LAYER_ORDER, ("1.staging", "my_model")),
        ("models/1.staging", LAYER_ORDER, ("1.staging", None)),
        ("models/staging/finance/my_model.sql", None, ("staging", "finance")),
    ],
)
def test_get_layer_and_domain(
    path: str, layer_order: list[str] | None, expected: tuple[str | None, str | None]
):
    if layer_order is not None:
        assert get_layer_and_domain(path, layer_order=layer_order) == expected
    else:
        assert get_layer_and_domain(path) == expected


def test_model_path_relative():
    # Dict with path
    assert model_path_relative({"path": "models/marts/marketing/model.sql"}) == "models/marts/marketing/model.sql"
    assert model_path_relative({"_path": "/root/definitions/staging/stg.sqlx"}) == "definitions/staging/stg.sqlx"

    # String path
    assert model_path_relative("/root/workspace/models/core/dim_user.sql") == "models/core/dim_user.sql"

    # Path object
    assert model_path_relative(Path("/root/workspace/definitions/staging/stg.sqlx")) == "definitions/staging/stg.sqlx"

    # ModelRepresentation
    model = _make_model(name="dim_user", path="/root/models/core/dim_user.sql", dialect="postgres")
    assert model_path_relative(model) == "models/core/dim_user.sql"

    # Empty / None
    assert model_path_relative(None) is None
    assert model_path_relative({}) is None


@pytest.mark.parametrize(
    ("name", "path", "layer_order", "prefixes", "expected"),
    [
        ("stg_orders", "models/finance/stg_orders.sql", None, None, ("staging", "finance")),
        ("finance.fct_revenue", "models/finance/fct_revenue.sql", None, None, ("marts", "finance")),
        ("stg_orders", "models/stg_orders.sql", None, None, ("staging", None)),
        ("brz_orders", "models/bronze/brz_orders.sql", ["bronze", "silver", "gold"], None, ("bronze", "brz_orders")),
        ("stg_orders", "models/finance/stg_orders.sql", ["bronze", "silver", "gold"], None, (None, None)),
        ("stg_orders", "models/finance/stg_orders.sql", None, {}, (None, None)),
    ],
)
def test_resolve_layer_and_domain_prefix_fallback(
    name: str,
    path: str,
    layer_order: list[str] | None,
    prefixes: dict[str, str] | None,
    expected: tuple[str | None, str | None],
) -> None:
    from tff.core.utils.paths import resolve_layer_and_domain

    model = _make_model(name=name, path=path)
    assert resolve_layer_and_domain(model, layer_order=layer_order, prefixes=prefixes) == expected


@pytest.mark.parametrize(
    ("path", "name", "skip_layers", "only_layers", "expected"),
    [
        ("models/sources/stg_orders.sql", "stg_orders", ["sources"], None, False),
        ("models/finance/stg_orders.sql", "stg_orders", ["staging"], None, False),
        ("models/finance/fct_orders.sql", "fct_orders", ["staging"], ["marts"], True),
    ],
)
def test_should_run_for_model(
    path: str,
    name: str,
    skip_layers: list[str],
    only_layers: list[str] | None,
    expected: bool,
) -> None:
    from tff.core.config import LayerFilterConfig, LayersConfig
    from tff.core.utils.paths import should_run_for_model

    rule_cfg = LayerFilterConfig(skip_layers=skip_layers, only_layers=only_layers)
    model = _make_model(name=name, path=path)
    assert should_run_for_model(rule_cfg, model, LayersConfig()) is expected

