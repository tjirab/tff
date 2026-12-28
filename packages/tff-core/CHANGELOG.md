# Changelog

## [1.3.0](https://github.com/tjirab/tff/compare/v1.2.2...v1.3.0) (2026-12-28)


### Features

* **rules:** add column description rule and model_description alias ([#566](https://github.com/tjirab/tff/issues/566)) ([af9c016](https://github.com/tjirab/tff/commit/af9c01628ccd80c3fb63ed9c1f2cb52ea19b4120))
* **sqlmesh:** fall back to right branch for untyped set-op columns ([#589](https://github.com/tjirab/tff/issues/589)) ([df4c89b](https://github.com/tjirab/tff/commit/df4c89bc6f1127b0736a93ef41cc3115debf7cef))
* **sqlmesh:** honor YAML linter config and propagate column types ([#576](https://github.com/tjirab/tff/issues/576)) ([c023716](https://github.com/tjirab/tff/commit/c02371628df449e6b9b5ced48988aa4caa74553e))


### Bug Fixes

* **bruin:** bound symlinked pipeline config and handle symlink loops ([#556](https://github.com/tjirab/tff/issues/556)) ([8723b2e](https://github.com/tjirab/tff/commit/8723b2eb6c3f184fa250f8ae1fa4b307b18baf85))
* **sqlmesh:** avoid cross-catalog schema fallback in static parser ([#607](https://github.com/tjirab/tff/issues/607)) ([769bc00](https://github.com/tjirab/tff/commit/769bc00643e3c0c6ca483b627010cfcad83c5ff7))
* **sqlmesh:** exclude unknown sentinel types from upstream propagation ([#585](https://github.com/tjirab/tff/issues/585)) ([64337d0](https://github.com/tjirab/tff/commit/64337d06a159c12ca4920bc6712efe51b807583e))
* **sqlmesh:** resolve quoted and short aliases in dep normalization ([#597](https://github.com/tjirab/tff/issues/597)) ([f4bc8f2](https://github.com/tjirab/tff/commit/f4bc8f2dc5b29dcd2f1cef487fc6a3450f8d0c18))
* **sqlmesh:** skip ambiguous partial aliases in upstream schema ([#603](https://github.com/tjirab/tff/issues/603)) ([a20acba](https://github.com/tjirab/tff/commit/a20acbabaac3ef839f2ef1f7edb07d82abe15d8d))
* **sqlmesh:** support EXCEPT and INTERSECT in static type inference ([#583](https://github.com/tjirab/tff/issues/583)) ([9a573c6](https://github.com/tjirab/tff/commit/9a573c690998bcf5cb2ea7e98dd2b2944a288c61))
* **sqlmesh:** tighten static upstream lookup and 2-part dep resolution ([#594](https://github.com/tjirab/tff/issues/594)) ([5e84960](https://github.com/tjirab/tff/commit/5e84960329f72d86282b1a1db031ce898744041f))


### Performance Improvements

* **health:** prune skip/dot dirs and detect Bruin assets ([#570](https://github.com/tjirab/tff/issues/570)) ([bc363d4](https://github.com/tjirab/tff/commit/bc363d4d85835f36d4c9424ea5e09bf82d9c8253))
* **sqlmesh:** parallelize static parsing and normalize read errors ([#572](https://github.com/tjirab/tff/issues/572)) ([c551e2a](https://github.com/tjirab/tff/commit/c551e2a9e19b99ddc054245f64bb65199d1b21f8))
* **sqlmesh:** propagate config.workers and cache_dir to static parser ([#587](https://github.com/tjirab/tff/issues/587)) ([851dc86](https://github.com/tjirab/tff/commit/851dc86d32bc3fcc3a0d1a8fa0a9cc9d98250809))

## [1.2.2](https://github.com/tjirab/tff/compare/v1.2.1...v1.2.2) (2026-12-21)


### Bug Fixes

* **adapter:** bound symlinks and guard per-entry stat OSError ([#551](https://github.com/tjirab/tff/issues/551)) ([68c4d5e](https://github.com/tjirab/tff/commit/68c4d5e1c8f47342f04d42e44479613d346ae6aa))


### Performance Improvements

* **bruin:** hoist resolved assets_dir and reuse resolved paths ([#558](https://github.com/tjirab/tff/issues/558)) ([63932c0](https://github.com/tjirab/tff/commit/63932c0e0b3a2e0ebef03db2c2c90ce8decf890d))

## [1.2.1](https://github.com/tjirab/tff/compare/v1.2.0...v1.2.1) (2026-12-17)


### Bug Fixes

* **bruin:** block bruin CLI subprocess under --safe-mode ([#538](https://github.com/tjirab/tff/issues/538)) ([dd96eb3](https://github.com/tjirab/tff/commit/dd96eb356713cb9b120c11ecbb5df53c6bd54a4e))


### Performance Improvements

* **bruin:** resolve asset file_path once per asset in _parse_pipeline_json ([#539](https://github.com/tjirab/tff/issues/539)) ([9d159d1](https://github.com/tjirab/tff/commit/9d159d13b8ba914b1680364eb5f4b5b099042f96))


### Documentation

* **bruin:** add Bruin references to secondary docs and CLI help strings ([#535](https://github.com/tjirab/tff/issues/535)) ([0328778](https://github.com/tjirab/tff/commit/03287783f0df47a785d76b1f0463f6980e5b43a8))

## [1.2.0](https://github.com/tjirab/tff/compare/v1.1.0...v1.2.0) (2026-12-10)


### Features

* **bruin:** add Bruin pipeline adapter and asset support ([#502](https://github.com/tjirab/tff/issues/502)) ([1eb4110](https://github.com/tjirab/tff/commit/1eb41102a293cc69b6185941892299284fc11be7))
* **bruin:** support assets/ in detect_layer_preset and single-pass model detection ([#520](https://github.com/tjirab/tff/issues/520)) ([b3a440e](https://github.com/tjirab/tff/commit/b3a440ecb45ba294b7ae662184d232f2d6a57649))
* **cli:** lead diagnostics and annotations with operational impact ([#485](https://github.com/tjirab/tff/issues/485)) ([1591288](https://github.com/tjirab/tff/commit/15912883af32c0782381fc2a9fd8e7f84a4e6d27))
* **init:** add layer convention presets and prefix inference ([#484](https://github.com/tjirab/tff/issues/484)) ([7b26a08](https://github.com/tjirab/tff/commit/7b26a08f89fbf8b850d84192f1296f1c28eceb9f))
* **lsp,vscode:** add finding spans, built-in LSP server, and VS Code extension ([#501](https://github.com/tjirab/tff/issues/501)) ([f630f8e](https://github.com/tjirab/tff/commit/f630f8e533f8ed0b249c83eecf9bc1c8fca11a66))
* **security:** add --safe-mode flag and default safe-mode in GitHub Action ([#488](https://github.com/tjirab/tff/issues/488)) ([f686cae](https://github.com/tjirab/tff/commit/f686caedfc1853fb28d90066c5599e2543742614))
* **security:** enforce safe mode in load_plugins and CheckRegistry.load_plugins ([#515](https://github.com/tjirab/tff/issues/515)) ([46e78f0](https://github.com/tjirab/tff/commit/46e78f050b6425394be745b139af6afedc529ee1))
* **sqlmesh,perf:** add zero-dep static SQLMesh parser and 2,000-model scale benchmark ([#500](https://github.com/tjirab/tff/issues/500)) ([c8405ea](https://github.com/tjirab/tff/commit/c8405eac011935cb5b11a79ea6a9acab8df8b690))


### Bug Fixes

* **bruin:** bound manifest file paths to project root in _parse_pipeline_json ([#523](https://github.com/tjirab/tff/issues/523)) ([41052ba](https://github.com/tjirab/tff/commit/41052ba7eee2631d36b3ab9d7e70f5305824e808))


### Documentation

* **bruin:** add bruin provider option to cli.md, rules_and_checks.md, and exception docstrings ([#522](https://github.com/tjirab/tff/issues/522)) ([cc9a6b3](https://github.com/tjirab/tff/commit/cc9a6b33f18ccbc16fd4cc86d92546b62eea66e4))
* lead positioning with dbt-first zero-runtime-cost and tff-core packaging ([#486](https://github.com/tjirab/tff/issues/486)) ([29b47d9](https://github.com/tjirab/tff/commit/29b47d9407d480558a7e979630888c8833eab751))

## [1.1.0](https://github.com/tjirab/tff/compare/v0.31.0...v1.1.0) (2026-11-25)


### Miscellaneous Chores

* **release:** cut 1.1.0 ([03c3ec7](https://github.com/tjirab/tff/commit/03c3ec7c1cd1adb477930756a2bf4e8d3b4eab3e))

## [0.31.0](https://github.com/tjirab/tff/compare/tff-core-v0.30.0...tff-core-v0.31.0) (2026-11-25)


### Features

* **action:** add annotation controls, delta mode, and compact PR ledger ([#477](https://github.com/tjirab/tff/issues/477)) ([a3d2708](https://github.com/tjirab/tff/commit/a3d2708ccaf6ce2c1170d300e8b2ccce921cb393))
* **config:** make every check and rule configurable with error/warning severity ([#476](https://github.com/tjirab/tff/issues/476)) ([5017f94](https://github.com/tjirab/tff/commit/5017f94054905b497504eeb5fdd514aaf7b46be7))
* **rules:** implement no_subqueries rule to disallow inline subqueries ([#475](https://github.com/tjirab/tff/issues/475)) ([46e4862](https://github.com/tjirab/tff/commit/46e4862c8b8ec66b728627e041c4d8a9e05793d5))
* **rules:** support custom table and column metadata validation ([#473](https://github.com/tjirab/tff/issues/473)) ([0868d31](https://github.com/tjirab/tff/commit/0868d3109df5847851823554acad69970ac85cb8))

## [0.30.0](https://github.com/tjirab/tff/compare/tff-core-v0.29.0...tff-core-v0.30.0) (2026-11-09)


### Features

* **action:** support scoped PR comment markers for multi-project monorepos and matrix builds ([#465](https://github.com/tjirab/tff/issues/465)) ([2df9061](https://github.com/tjirab/tff/commit/2df90615ba29fa03eaabdd2fd963a39a2df7134b))
* **cli:** enforce positive integer validation for --chunk-size and --workers CLI options ([#459](https://github.com/tjirab/tff/issues/459)) ([20f2cbe](https://github.com/tjirab/tff/commit/20f2cbe4be15c368c068a8944d725d3c993af2ef))
* **cli:** provide visual progress and status feedback during autofix ([#466](https://github.com/tjirab/tff/issues/466)) ([75874cc](https://github.com/tjirab/tff/commit/75874cc6c2d824ad8fcb33ee81ff8a7631de29a5))
* **core:** add check alias to standalone provider CLIs ([#457](https://github.com/tjirab/tff/issues/457)) ([af5cb99](https://github.com/tjirab/tff/commit/af5cb999aaa4cf2f7f7520d95b15641d9e26cf3e))
* **docs:** support offline and air-gapped environments for HTML dashboard ([#471](https://github.com/tjirab/tff/issues/471)) ([118b007](https://github.com/tjirab/tff/commit/118b0076e51ac976198ddfdbeec56972c51d16b7))
* **rules:** support explicitly disabling individual sql_complexity metrics in thresholds ([#461](https://github.com/tjirab/tff/issues/461)) ([d1b2275](https://github.com/tjirab/tff/commit/d1b22758ba2d21b3e8082c27b1aceaf5b3964761))


### Documentation

* document untrusted repository security warning and trust model ([#462](https://github.com/tjirab/tff/issues/462)) ([2d39a36](https://github.com/tjirab/tff/commit/2d39a3682a3c4844dbe98cdf943b9199f37d24b2))
* **extending:** document custom rule docs_url attribute and registry parameter ([#464](https://github.com/tjirab/tff/issues/464)) ([8c174bd](https://github.com/tjirab/tff/commit/8c174bd34d391448c58a34a0eb367380f3516cbe))

## [0.29.0](https://github.com/tjirab/tff/compare/tff-core-v0.28.1...tff-core-v0.29.0) (2026-11-04)


### Features

* **cli:** report installed sqlmesh package version in --all-adapters and json output ([#450](https://github.com/tjirab/tff/issues/450)) ([2810b8a](https://github.com/tjirab/tff/commit/2810b8a4555e6725a3673b5f08a98441cf600a19))
* **rules:** differentiate simple vs searched case in sqlcomplexity ([#454](https://github.com/tjirab/tff/issues/454)) ([31de674](https://github.com/tjirab/tff/commit/31de67464f89ee0edf1834009c68a0aa07d3a8de))

## [0.28.1](https://github.com/tjirab/tff/compare/tff-core-v0.28.0...tff-core-v0.28.1) (2026-10-28)


### Bug Fixes

* **core:** unify inline docs url format and condense cov model listing ([#451](https://github.com/tjirab/tff/issues/451)) ([d82756a](https://github.com/tjirab/tff/commit/d82756a90c87b2f3997c70c0c50e441a16470a1b))

## [0.28.0](https://github.com/tjirab/tff/compare/tff-core-v0.27.0...tff-core-v0.28.0) (2026-10-27)


### Features

* **cli:** simplify tff info adapter display and add --all-adapters ([#440](https://github.com/tjirab/tff/issues/440)) ([58e91da](https://github.com/tjirab/tff/commit/58e91dae9ef1ab218dcbaa9465ff52023bc8e399))


### Bug Fixes

* **cli:** normalize package name casing in _get_package_version ([#449](https://github.com/tjirab/tff/issues/449)) ([0d4d5c9](https://github.com/tjirab/tff/commit/0d4d5c930a72738915edc0acb53c7819e9c66e68))
* **complexity:** preserve default thresholds and handle unconfigured metrics in explain ([#445](https://github.com/tjirab/tff/issues/445)) ([dd069cb](https://github.com/tjirab/tff/commit/dd069cb1ead9c941bc7a9367ac81f07808e36a6f))
* **core:** ignore initcap delimiters in cov and escape multiline literals ([#438](https://github.com/tjirab/tff/issues/438)) ([46adbc0](https://github.com/tjirab/tff/commit/46adbc0f69e5035958b5010acfc568239bf0e836))

## [0.27.0](https://github.com/tjirab/tff/compare/tff-core-v0.26.0...tff-core-v0.27.0) (2026-10-22)


### Features

* **complexity:** inspect SQL complexity decision points and locations ([#432](https://github.com/tjirab/tff/issues/432)) ([d4f88cf](https://github.com/tjirab/tff/commit/d4f88cf7bc897b1ca2aa06e8517525a053800b7d))


### Bug Fixes

* **action:** preserve touched model violations and support baseline manifest in CI action ([#433](https://github.com/tjirab/tff/issues/433)) ([2c1f6a7](https://github.com/tjirab/tff/commit/2c1f6a70daadbea89f9842b18ee4e989c1feded4))

## [0.26.0](https://github.com/tjirab/tff/compare/tff-core-v0.25.0...tff-core-v0.26.0) (2026-10-21)


### Features

* **action:** diff-first PR comment hierarchy, collapsible baseline debt, and actionable remediation ([#385](https://github.com/tjirab/tff/issues/385)) ([ad73090](https://github.com/tjirab/tff/commit/ad73090cf20fe58874e5fe187d9b2a85bea8c894))
* **cli:** standardize -p, --json, cache flags, and TffError handling across subcommands ([#430](https://github.com/tjirab/tff/issues/430)) ([52e9ad7](https://github.com/tjirab/tff/commit/52e9ad73936a3f1b28188763f7e40bcc64cf6901))
* **cli:** support multi-project flags (-p / --project) in action subcommand ([#383](https://github.com/tjirab/tff/issues/383)) ([80db99e](https://github.com/tjirab/tff/commit/80db99e085b2985504c62da2c52b3d4306aa5802))
* **config:** normalize Pydantic ValidationError into structured TffConfigError across CLI commands ([#429](https://github.com/tjirab/tff/issues/429)) ([2e3bb91](https://github.com/tjirab/tff/commit/2e3bb91d6dd29f7167584609732a9b9ad106eb43))
* **core:** infer return types for common scalar functions in join_type_parity ([#384](https://github.com/tjirab/tff/issues/384)) ([d179102](https://github.com/tjirab/tff/commit/d179102b43fbe4160c4cb3c8c5f4362c9e9a96d9))
* **health:** add health score calibration and regression drift suite ([#371](https://github.com/tjirab/tff/issues/371)) ([285fb5e](https://github.com/tjirab/tff/commit/285fb5efcf4eb0cf44f036ec2a09627b4627f214))
* **init:** include all configurable rules and checks in STARTER_CONFIG_YAML ([#419](https://github.com/tjirab/tff/issues/419)) ([af5a55d](https://github.com/tjirab/tff/commit/af5a55d1e816da4fef258a11a93a7e18af3b88e2))


### Bug Fixes

* **autofix:** consult CheckRegistry for fixable checks and sync autofix metadata (closes [#324](https://github.com/tjirab/tff/issues/324)) ([#412](https://github.com/tjirab/tff/issues/412)) ([2f973cc](https://github.com/tjirab/tff/commit/2f973ccca8b8282ad23ac0acadd1f142dd5e2af5))
* **cache:** synchronize in-memory AST cache and return defensive AST copies (closes [#396](https://github.com/tjirab/tff/issues/396)) ([#418](https://github.com/tjirab/tff/issues/418)) ([9b3b5bd](https://github.com/tjirab/tff/commit/9b3b5bdb86f53802ab1d6b563bf200c0cd7a0093))
* **checks:** use SQLGlot AST projection analysis in extract_final_select_columns ([#421](https://github.com/tjirab/tff/issues/421)) ([d11a814](https://github.com/tjirab/tff/commit/d11a814bc37169fcaf4ffc326db1f726a1d1dbbc))
* **ci:** deduplicate inline GitHub CI annotations per rule and consolidate ban_select_star violations ([#416](https://github.com/tjirab/tff/issues/416)) ([07a3087](https://github.com/tjirab/tff/commit/07a30879d2466488f1a7d2a21d96e913e3c8c21b))
* **core:** handle paths with spaces and Windows separators in terminal file hyperlinks ([#381](https://github.com/tjirab/tff/issues/381)) ([341b30d](https://github.com/tjirab/tff/commit/341b30d3b76c7150ba3efeb21878ed104fa5a865))
* **cov:** ignore bracket subscript and json property extraction in connascence of value ([#410](https://github.com/tjirab/tff/issues/410)) ([8df144d](https://github.com/tjirab/tff/commit/8df144d5cf26d23915441309543b12993f927f2c))
* **dataform:** enable AST cache precomputation and multi-project root support ([#415](https://github.com/tjirab/tff/issues/415)) ([d8c24f8](https://github.com/tjirab/tff/commit/d8c24f84bd7bc5dea21404f07eff9be2185e3a34))
* **git:** validate git reference argument against leading dashes ([#380](https://github.com/tjirab/tff/issues/380)) ([87f934a](https://github.com/tjirab/tff/commit/87f934ab9e2e7446f86f94dae0e8c6744c4c263f))
* **registry:** ensure all configuration_example snippets validate against FitnessFunctionsConfig (closes [#393](https://github.com/tjirab/tff/issues/393)) ([#411](https://github.com/tjirab/tff/issues/411)) ([5ba9858](https://github.com/tjirab/tff/commit/5ba98583a5325bea66ad25348f04e044c85b81ef))
* **report:** fail lint report when errors exist under --fail-level warning ([#413](https://github.com/tjirab/tff/issues/413)) ([8a8cfbf](https://github.com/tjirab/tff/commit/8a8cfbf3288f1c1f21d310fd9a33c6fde02e24eb))
* **sqlmesh:** add collector error isolation, plugin rule loading, and complete executed checks ([#414](https://github.com/tjirab/tff/issues/414)) ([bbf0d3d](https://github.com/tjirab/tff/commit/bbf0d3d115e185fb075949c28811cdc993b2fd66))


### Performance Improvements

* **core:** optimize ast parsing retry storms, jinja macro cleaning, and ci action ([#368](https://github.com/tjirab/tff/issues/368)) ([617e7c1](https://github.com/tjirab/tff/commit/617e7c1cce3970593bf0427249ce23bb0c7ce150))

## [0.25.0](https://github.com/tjirab/tff/compare/tff-core-v0.24.0...tff-core-v0.25.0) (2026-10-05)


### Features

* **dbt:** support multi-project and cross-project manifest merging ([#355](https://github.com/tjirab/tff/issues/355)) ([1ca89c0](https://github.com/tjirab/tff/commit/1ca89c0cdd517939a277a575576136abb163ed5a))
* **testing:** add static AST test architecture and anti-bloat linter ([#364](https://github.com/tjirab/tff/issues/364)) ([bc096f6](https://github.com/tjirab/tff/commit/bc096f616c9d44e5c8c0e90f33b2d90e41031b00))


### Performance Improvements

* **ci:** accelerate test suite, audit, and CI execution with pytest-xdist and scoped coverage ([#363](https://github.com/tjirab/tff/issues/363)) ([95a9f81](https://github.com/tjirab/tff/commit/95a9f8119ea4a63fb3bf1e34df873a0c4b3f541a))
* **core:** optimize chronological log traversal in collect_stats ([#352](https://github.com/tjirab/tff/issues/352)) ([d225030](https://github.com/tjirab/tff/commit/d2250306e3457336c5b779822b22ad5296dcec42))
* **core:** skip process pool for small projects, add in-memory AST cache, single-pass AST rule traversals ([#365](https://github.com/tjirab/tff/issues/365)) ([ef0e263](https://github.com/tjirab/tff/commit/ef0e263b95383e51239608a84d1f7caf5da6621a))
* **git:** pass model_candidate_files to map_files_to_model_names to prevent non-model stem collisions ([#361](https://github.com/tjirab/tff/issues/361)) ([309dbb4](https://github.com/tjirab/tff/commit/309dbb4e66fcb44d38734038db8ea1170935ed88))


### Documentation

* **core:** document rule_execution_error diagnostic finding and behavior ([#357](https://github.com/tjirab/tff/issues/357)) ([16cb3bb](https://github.com/tjirab/tff/commit/16cb3bbd1089ce7257d02dfa768808af9a64a706))

## [0.24.0](https://github.com/tjirab/tff/compare/tff-core-v0.23.0...tff-core-v0.24.0) (2026-09-30)


### Features

* **autofix:** auto-fix mart naming and model name sync ([#345](https://github.com/tjirab/tff/issues/345)) ([3bd1b23](https://github.com/tjirab/tff/commit/3bd1b23337b66d2b5b5137d69a3d2cbec8bc021a))
* **autofix:** schema-aware SELECT * expansion for SQLMesh and cataloged models ([#346](https://github.com/tjirab/tff/issues/346)) ([6854a81](https://github.com/tjirab/tff/commit/6854a8148b2694a054bef5c4a14c1b35db96eff2))
* **core:** improve provider auto-detection accuracy and eliminate false-positive SQLMesh detection ([#337](https://github.com/tjirab/tff/issues/337)) ([3431014](https://github.com/tjirab/tff/commit/3431014506f079b6ad218f7e84427fc7777383db))
* **cov:** ignore tiny string literals with configurable min_length ([#334](https://github.com/tjirab/tff/issues/334)) ([#339](https://github.com/tjirab/tff/issues/339)) ([a3aedac](https://github.com/tjirab/tff/commit/a3aedac1325a140ca7c44c8ce353327a7ec883e4))
* **rules:** split no_positional_group_by_or_order_by check ([#349](https://github.com/tjirab/tff/issues/349)) ([06159ee](https://github.com/tjirab/tff/commit/06159ee4fbc1efb4d1305b4711ba10bcc32420b5))


### Bug Fixes

* **config:** disallow unrecognized configuration keys in fitness_functions.yaml ([#338](https://github.com/tjirab/tff/issues/338)) ([51bd325](https://github.com/tjirab/tff/commit/51bd325c45caef38207fbb2ef28febac27eae67e))
* **core:** ignore duplicate CTEs originating from shared macros ([#335](https://github.com/tjirab/tff/issues/335)) ([fb58bab](https://github.com/tjirab/tff/commit/fb58bab8f1a9f7383eca61d100a658585ca018e7))


### Performance Improvements

* **core:** optimize string assembly in _strip_sqlmesh_macros using chunk concatenation ([#348](https://github.com/tjirab/tff/issues/348)) ([d4588e9](https://github.com/tjirab/tff/commit/d4588e95bd0a1eadea512b4a395d395d9724eaa9))

## [0.23.0](https://github.com/tjirab/tff/compare/tff-core-v0.22.0...tff-core-v0.23.0) (2026-09-28)


### Features

* **cli:** redesign audit ledger and project fitness reports ([#327](https://github.com/tjirab/tff/issues/327)) ([2a7f869](https://github.com/tjirab/tff/commit/2a7f869dcba338b59a17bd3badb00ef00491609b))
* **cli:** redesign check and health command output aesthetics ([#323](https://github.com/tjirab/tff/issues/323)) ([3d8c525](https://github.com/tjirab/tff/commit/3d8c525f1b79ac67f4442fc74391d51910867b39))


### Documentation

* **cli:** update documentation and demo recordings for [#327](https://github.com/tjirab/tff/issues/327) layout redesign ([#331](https://github.com/tjirab/tff/issues/331)) ([08a16e9](https://github.com/tjirab/tff/commit/08a16e9df37c8d513c9b40cb09ddcf488f47df92))

## [0.22.0](https://github.com/tjirab/tff/compare/tff-core-v0.21.0...tff-core-v0.22.0) (2026-09-25)


### Features

* **ci:** enrich GitHub workflow annotations with title, coordinates, and priority capping ([#300](https://github.com/tjirab/tff/issues/300)) ([#320](https://github.com/tjirab/tff/issues/320)) ([d01cb36](https://github.com/tjirab/tff/commit/d01cb36dddd236870a0456e0ca2cc93c3ea58073))
* **cli:** add clickable terminal hyperlinks with line numbers and fuzzy typo suggestions ([#307](https://github.com/tjirab/tff/issues/307)) ([08c06ac](https://github.com/tjirab/tff/commit/08c06ac6664a0b12e2a1d572184e627695f042bc))
* **cli:** add live transient progress spinners and execution timing ([#306](https://github.com/tjirab/tff/issues/306)) ([a3f7a93](https://github.com/tjirab/tff/commit/a3f7a93416ac294aafd125f2f7acdf1f81aa0f7f))
* **cli:** introduce tff explain command for in-terminal rule documentation ([#294](https://github.com/tjirab/tff/issues/294)) ([#309](https://github.com/tjirab/tff/issues/309)) ([5eadec6](https://github.com/tjirab/tff/commit/5eadec61e27c6ebc13a458e9a1805e18c5ce0d1e))
* **cli:** support staged and git diff model scoping for fast pre-commit workflows ([#295](https://github.com/tjirab/tff/issues/295)) ([#310](https://github.com/tjirab/tff/issues/310)) ([71af721](https://github.com/tjirab/tff/commit/71af721713283c226e133997fb5eb41ba2a73e34))


### Bug Fixes

* **cli:** improve table layout in health breakdown and format repo-level schema errors ([#299](https://github.com/tjirab/tff/issues/299)) ([bfb0025](https://github.com/tjirab/tff/commit/bfb00254daa02b0d0e911dc41e1faf599c4549bd))
* **cli:** unify model normalization in lint report to prevent split headings ([#296](https://github.com/tjirab/tff/issues/296)) ([0a09f3a](https://github.com/tjirab/tff/commit/0a09f3a0ffffc2e3c48deec9de8b9ebb118f88ac))

## [0.21.0](https://github.com/tjirab/tff/compare/tff-core-v0.20.0...tff-core-v0.21.0) (2026-09-24)


### Features

* **ci:** add corpus snapshot regression tests, performance SLA benchmark, rule lifecycle, and false positive template ([#268](https://github.com/tjirab/tff/issues/268)) ([1316cd2](https://github.com/tjirab/tff/commit/1316cd25393d446712f8b93877b1ba536ff00acd))
* **cli:** support clickable documentation links in terminal reporting with Rich OSC-8 hyperlinks ([#286](https://github.com/tjirab/tff/issues/286)) ([d84571f](https://github.com/tjirab/tff/commit/d84571f2a76cb93df3b3d6d383dfe7e962f9fe5d))
* **core:** add join_type_parity check for Connascence of Type ([#27](https://github.com/tjirab/tff/issues/27)) ([#275](https://github.com/tjirab/tff/issues/275)) ([36b4149](https://github.com/tjirab/tff/commit/36b4149246479a9ca57db0c665c00655989d6a9c))
* **core:** add systematic documentation URL references across checks, PR comments, and reports ([#283](https://github.com/tjirab/tff/issues/283)) ([ffab51f](https://github.com/tjirab/tff/commit/ffab51faab8568abc2c87c9bd4d228831206e24d))
* **health:** support clickable documentation links in project health report breakdown ([#288](https://github.com/tjirab/tff/issues/288)) ([9808832](https://github.com/tjirab/tff/commit/9808832cb3af53da25470fff9baf79e089402c28))


### Bug Fixes

* **cov:** refine finding message and include macro resolution guidance ([#282](https://github.com/tjirab/tff/issues/282)) ([f2e48e3](https://github.com/tjirab/tff/commit/f2e48e333ff2fda31ac33113dd9e2a9117355905))

## [0.20.0](https://github.com/tjirab/tff/compare/tff-core-v0.19.0...tff-core-v0.20.0) (2026-09-18)


### Features

* **cli:** human-readable error diagnostics and top-level exception boundary ([#247](https://github.com/tjirab/tff/issues/247)) ([#251](https://github.com/tjirab/tff/issues/251)) ([b206206](https://github.com/tjirab/tff/commit/b206206b5259b7ba6c559f124b8753bd00a6e83b))
* **core:** introduce structured exception hierarchy and OS error translator ([#246](https://github.com/tjirab/tff/issues/246)) ([#249](https://github.com/tjirab/tff/issues/249)) ([64c992c](https://github.com/tjirab/tff/commit/64c992c80098749e0277e0ea3dd4d91914842a0e))
* **core:** isolate per-model rule execution errors with contextual diagnostics ([#248](https://github.com/tjirab/tff/issues/248)) ([#254](https://github.com/tjirab/tff/issues/254)) ([c423e09](https://github.com/tjirab/tff/commit/c423e09322b3dd5e85efedc85a5fed1bcc7e0999))


### Bug Fixes

* **dbt:** handle empty original_file_path and avoid EISDIR in environment_agnostic_references ([#236](https://github.com/tjirab/tff/issues/236)) ([0e94c31](https://github.com/tjirab/tff/commit/0e94c3176ff818ad53af1a3f06fc4b6c2791e54f))


### Performance Improvements

* **parallel:** optimize executor task chunking for large model repositories ([#256](https://github.com/tjirab/tff/issues/256)) ([#258](https://github.com/tjirab/tff/issues/258)) ([68b8b0d](https://github.com/tjirab/tff/commit/68b8b0d95e0ea2beff2c2b008b8ea6c38b48cf30))

## [0.19.0](https://github.com/tjirab/tff/compare/tff-core-v0.18.0...tff-core-v0.19.0) (2026-09-17)


### Features

* **cli:** support multi-project flags (-p / --project) in docs and stats commands ([#225](https://github.com/tjirab/tff/issues/225)) ([#229](https://github.com/tjirab/tff/issues/229)) ([d00577a](https://github.com/tjirab/tff/commit/d00577af7c4a006610c609a60bfb901385398845))
* **docs:** add VHS terminal demo GIFs and check CLI alias ([#232](https://github.com/tjirab/tff/issues/232)) ([8828dd7](https://github.com/tjirab/tff/commit/8828dd757a6b9447ed4e7a5866bbcafd5e00c9a9))
* **sqlmesh:** support multi-repo projects and repeatable CLI project flags ([#223](https://github.com/tjirab/tff/issues/223)) ([29dc5ed](https://github.com/tjirab/tff/commit/29dc5ed4dec9b569ba693ffd587f0fa3745ba330))


### Performance Improvements

* **core:** deduplicate project roots in normalize_project_roots ([#228](https://github.com/tjirab/tff/issues/228)) ([3b21faf](https://github.com/tjirab/tff/commit/3b21faf28afbbd6d470e1e01c271eb5b957a3bbf))

## [0.18.0](https://github.com/tjirab/tff/compare/tff-core-v0.17.0...tff-core-v0.18.0) (2026-09-17)


### Features

* **branding:** refactor TFF to lowercase tff and update info logo ([#219](https://github.com/tjirab/tff/issues/219)) ([ce2f975](https://github.com/tjirab/tff/commit/ce2f975857f6dfec81769aa9abf108acc96b3262))

## [0.17.0](https://github.com/tjirab/tff/compare/tff-core-v0.16.1...tff-core-v0.17.0) (2026-09-16)


### Features

* **autofix:** [1/5] Close Dataform metadata auto-fix parity gap ([#212](https://github.com/tjirab/tff/issues/212)) ([2a29f84](https://github.com/tjirab/tff/commit/2a29f84afbb270ee80c4b45ca9582e9a79bfbb86))
* **autofix:** refactor nested subqueries in final SELECT to named CTEs ([#216](https://github.com/tjirab/tff/issues/216)) ([2da4f59](https://github.com/tjirab/tff/commit/2da4f59fd600f561dc52f5a6935709675ae13d43))

## [0.16.1](https://github.com/tjirab/tff/compare/tff-core-v0.16.0...tff-core-v0.16.1) (2026-09-15)


### Bug Fixes

* **core:** resolve get_ast_cache_dir to ast subdirectory when directory exists ([#189](https://github.com/tjirab/tff/issues/189)) ([#209](https://github.com/tjirab/tff/issues/209)) ([c3ded50](https://github.com/tjirab/tff/commit/c3ded5034fe9d4922967edbdd146ab78b0d8855d))
* **core:** respect TFF_NO_CACHE in parse_sql_with_cache ([#188](https://github.com/tjirab/tff/issues/188)) ([#207](https://github.com/tjirab/tff/issues/207)) ([78d9410](https://github.com/tjirab/tff/commit/78d941077a035aceacee3dfb1020c8c1d625263e))
* **cov:** preserve literals containing '@' and skip SQLMesh macro cleanup in dbt ([#175](https://github.com/tjirab/tff/issues/175)) ([#204](https://github.com/tjirab/tff/issues/204)) ([b4934ca](https://github.com/tjirab/tff/commit/b4934ca6140dfd4ebb41fd8f479ffec39f7a8baa))

## [0.16.0](https://github.com/tjirab/tff/compare/tff-core-v0.15.1...tff-core-v0.16.0) (2026-09-15)


### Features

* **rules:** deprecate and remove warn_only in sql_complexity ([#202](https://github.com/tjirab/tff/issues/202)) ([779e574](https://github.com/tjirab/tff/commit/779e57432d120b0a863529df400f7a676a10d9fa))

## [0.15.1](https://github.com/tjirab/tff/compare/tff-core-v0.15.0...tff-core-v0.15.1) (2026-09-15)


### Bug Fixes

* **rules:** resolve warning vs error severity mismatch in sql_complexity ([#198](https://github.com/tjirab/tff/issues/198)) ([f6f20f4](https://github.com/tjirab/tff/commit/f6f20f44e4cde39e67a027feb35d4d52bd50ca76))

## [0.15.0](https://github.com/tjirab/tff/compare/tff-core-v0.14.0...tff-core-v0.15.0) (2026-09-13)


### Features

* **cli:** add --debug flag and verbose logging for under-the-hood inspection ([#191](https://github.com/tjirab/tff/issues/191)) ([8ab1004](https://github.com/tjirab/tff/commit/8ab100474364e86ff13302b9c7e0aa22c0cd71ec))


### Performance Improvements

* **core:** parallelize AST traversal and duplicate CTE fingerprinting ([#161](https://github.com/tjirab/tff/issues/161)) ([#187](https://github.com/tjirab/tff/issues/187)) ([83c5ab6](https://github.com/tjirab/tff/commit/83c5ab6924621747d22644b2b3507aba0d2c80f7))

## [0.14.0](https://github.com/tjirab/tff/compare/tff-core-v0.13.0...tff-core-v0.14.0) (2026-09-13)


### Features

* **plugins:** support custom fitness rules and third-party adapters via entry points ([#160](https://github.com/tjirab/tff/issues/160)) ([#185](https://github.com/tjirab/tff/issues/185)) ([56304bf](https://github.com/tjirab/tff/commit/56304bf0b3043e62e10b02e25d401c780e785019))

## [0.13.0](https://github.com/tjirab/tff/compare/tff-core-v0.12.1...tff-core-v0.13.0) (2026-09-11)


### Features

* **ci:** create official GitHub Action for GitHub Marketplace ([#165](https://github.com/tjirab/tff/issues/165)) ([#179](https://github.com/tjirab/tff/issues/179)) ([450b966](https://github.com/tjirab/tff/commit/450b966d9388fa412be7813878e96d62978d6a42))
* **cli:** support SARIF, JUnit XML, and GitHub Actions annotations in tff lint ([#173](https://github.com/tjirab/tff/issues/173)) ([3f4aaef](https://github.com/tjirab/tff/commit/3f4aaef93b4e51c9f21054530f46849c954656fa))
* **health:** configurable check weights and failure penalties for health scoring ([#159](https://github.com/tjirab/tff/issues/159)) ([#176](https://github.com/tjirab/tff/issues/176)) ([613613e](https://github.com/tjirab/tff/commit/613613e2c1cb6ee2677007ef9db244f7995ddae1))


### Documentation

* harmonize documentation, CLI flags, and CI example configs ([#155](https://github.com/tjirab/tff/issues/155)) ([#177](https://github.com/tjirab/tff/issues/177)) ([92f8b54](https://github.com/tjirab/tff/commit/92f8b54aa9b6d433e1c9e7173b023e4aff93bb11))

## [0.12.1](https://github.com/tjirab/tff/compare/tff-core-v0.12.0...tff-core-v0.12.1) (2026-09-11)


### Bug Fixes

* **cov:** exclude structural and positional SQL literals from connascence of value check ([#171](https://github.com/tjirab/tff/issues/171)) ([31ddd72](https://github.com/tjirab/tff/commit/31ddd72d3cb662a385422d09b2789efbc9e21ec8))

## [0.12.0](https://github.com/tjirab/tff/compare/tff-core-v0.11.0...tff-core-v0.12.0) (2026-09-10)


### Features

* **ci:** add pre-commit hook support (.pre-commit-hooks.yaml) ([#170](https://github.com/tjirab/tff/issues/170)) ([16a2a73](https://github.com/tjirab/tff/commit/16a2a7364b7d2a5ded8ec2b6eaa93e9011fcb2fe))
* **core:** zero-config default execution for instant onboarding ([#163](https://github.com/tjirab/tff/issues/163)) ([#168](https://github.com/tjirab/tff/issues/168)) ([e141bb2](https://github.com/tjirab/tff/commit/e141bb2eb88e85d5cfb1574e3fbafbf7b99e5f12))

## [0.11.0](https://github.com/tjirab/tff/compare/tff-core-v0.10.0...tff-core-v0.11.0) (2026-09-09)


### Features

* **registry:** unified CheckRegistry and granular rule execution (tff[#146](https://github.com/tjirab/tff/issues/146)) ([#152](https://github.com/tjirab/tff/issues/152)) ([d690825](https://github.com/tjirab/tff/commit/d690825d098ebc79c730572f491a6d0042569b2d))


### Bug Fixes

* **core:** resolve correctness bugs, false positives, and metric distortions (tff[#144](https://github.com/tjirab/tff/issues/144)) ([#148](https://github.com/tjirab/tff/issues/148)) ([56b75af](https://github.com/tjirab/tff/commit/56b75affc8328e3843db14d01681f09449cd9492))

## [0.10.0](https://github.com/tjirab/tff/compare/tff-core-v0.9.0...tff-core-v0.10.0) (2026-09-06)


### Features

* **dataform:** support Google Cloud Dataform projects (tff[#137](https://github.com/tjirab/tff/issues/137)) ([#142](https://github.com/tjirab/tff/issues/142)) ([b73428f](https://github.com/tjirab/tff/commit/b73428fcb19e16a300bb7de1194fa1332fd93e66))

## [0.9.0](https://github.com/tjirab/tff/compare/tff-core-v0.8.0...tff-core-v0.9.0) (2026-08-31)


### Features

* **cli:** add --fix flag to tff lint for auto-fixing simple violations ([#136](https://github.com/tjirab/tff/issues/136)) ([2289885](https://github.com/tjirab/tff/commit/22898858cf5420bb8879fc9ac26694f519ae6281))
* **governance:** HTML dashboard and history reporting (tff[#125](https://github.com/tjirab/tff/issues/125)) ([#141](https://github.com/tjirab/tff/issues/141)) ([f3c16e2](https://github.com/tjirab/tff/commit/f3c16e28a06914f3a89feb03568ffd14ca2047af))

## [0.8.0](https://github.com/tjirab/tff/compare/tff-core-v0.7.0...tff-core-v0.8.0) (2026-08-27)


### Features

* **checks:** add connascence of value (CoV) check ([#134](https://github.com/tjirab/tff/issues/134)) ([6766224](https://github.com/tjirab/tff/commit/6766224e856f110a0b38026d518332f1e6e55325))
* **cli:** default to help command and show tff version ([#118](https://github.com/tjirab/tff/issues/118)) ([246937c](https://github.com/tjirab/tff/commit/246937cf796a349d3d46190a699d9e5f183acc59))
* metadata and tag-driven layer boundaries and exclusions ([#121](https://github.com/tjirab/tff/issues/121)) ([#131](https://github.com/tjirab/tff/issues/131)) ([aa30958](https://github.com/tjirab/tff/commit/aa30958248ff85d71e43084b64a298547c5eb061))
* **perf:** implement AST caching on ModelRepresentation ([#120](https://github.com/tjirab/tff/issues/120)) ([#128](https://github.com/tjirab/tff/issues/128)) ([63ad787](https://github.com/tjirab/tff/commit/63ad7870b2078de8c611fa213ccf66e6f562e3cb))


### Bug Fixes

* **robustness:** improve fallback Jinja parsing in local SQLGlot checks ([#123](https://github.com/tjirab/tff/issues/123)) ([#130](https://github.com/tjirab/tff/issues/130)) ([f422623](https://github.com/tjirab/tff/commit/f4226235964654e16d650ff3dc817097b6e9fa54))

## [0.7.0](https://github.com/tjirab/tff/compare/tff-core-v0.6.0...tff-core-v0.7.0) (2026-08-11)


### Features

* **dbt:** Assert dbt metadata check coverage ([#112](https://github.com/tjirab/tff/issues/112)) ([2f9d4b7](https://github.com/tjirab/tff/commit/2f9d4b75494bb82d96e1068bcbea1ce84bcd40e4))
* support nested layer and domain resolution ([#108](https://github.com/tjirab/tff/issues/108)) ([#109](https://github.com/tjirab/tff/issues/109)) ([8cdb7be](https://github.com/tjirab/tff/commit/8cdb7be86b0abe58bd092d866d3cf5d3a2112c83))

## [0.6.0](https://github.com/tjirab/tff/compare/tff-core-v0.5.0...tff-core-v0.6.0) (2026-07-27)


### Features

* consolidate packages into tff-core with extras ([#98](https://github.com/tjirab/tff/issues/98)) ([1c1cfd9](https://github.com/tjirab/tff/commit/1c1cfd9d0637876518a0ff59c6760ec7ceb909db))

## [0.5.0](https://github.com/tjirab/tff/compare/tff-core-v0.4.0...tff-core-v0.5.0) (2026-07-04)


### Features

* `tff health` domain filtering and grouping ([#90](https://github.com/tjirab/tff/issues/90)) ([0fc2441](https://github.com/tjirab/tff/commit/0fc2441c0070fc84538007c4801a3fd5b90f83c3))
* add JSON CLI output and local execution logging with 60-day cleanup ([#92](https://github.com/tjirab/tff/issues/92)) ([0010e8e](https://github.com/tjirab/tff/commit/0010e8ea1727e6e23c006d74424d4b8403e52a47))
* add tff stats command with ASCII trend graphs and daily history summaries ([#93](https://github.com/tjirab/tff/issues/93)) ([f6d2ee1](https://github.com/tjirab/tff/commit/f6d2ee1328c690dec6fd379cd31846edb00f8864))

## [0.4.0](https://github.com/tjirab/tff/compare/tff-core-v0.3.0...tff-core-v0.4.0) (2026-06-30)


### Features

* add duplicate CTE fingerprinting linter check (Connascence of Algorithm) ([#83](https://github.com/tjirab/tff/issues/83)) ([96bdb40](https://github.com/tjirab/tff/commit/96bdb406c4cd3249886a25afb0adbb90e0d158dc))
* default tff lint grouping to model ([#71](https://github.com/tjirab/tff/issues/71)) ([#72](https://github.com/tjirab/tff/issues/72)) ([f980aa3](https://github.com/tjirab/tff/commit/f980aa3193fc3e9c317a78a5e7793d1a0fd313f6))


### Bug Fixes

* resolve [dim]Disabled[/dim] rich text formatting in health report ([#75](https://github.com/tjirab/tff/issues/75)) ([a63be79](https://github.com/tjirab/tff/commit/a63be79f26fcc13e48924c911f593e1c0fe83fe8))

## [0.3.0](https://github.com/tjirab/tff/compare/tff-core-v0.2.3...tff-core-v0.3.0) (2026-06-29)


### Features

* add tff info command and improve CLI help coverage ([#64](https://github.com/tjirab/tff/issues/64)) ([f8e78d7](https://github.com/tjirab/tff/commit/f8e78d7397a701c528dee4ae00bef5f6e65fd34c))
* improve TFF CLI design system, headers, and alignments ([#69](https://github.com/tjirab/tff/issues/69)) ([a2ecef1](https://github.com/tjirab/tff/commit/a2ecef1ef379eb8a33f3a1636d9f2fa4d5d806be))


### Bug Fixes

* resolve target project adapter resolution and cross-environment imports ([#66](https://github.com/tjirab/tff/issues/66)) ([6b6a6c2](https://github.com/tjirab/tff/commit/6b6a6c22ffaf3137e106b17cd442cec1efe36bd2))

## [0.2.3](https://github.com/tjirab/tff/compare/tff-core-v0.2.2...tff-core-v0.2.3) (2026-06-28)


### Features

* add tff health command for project health reporting ([#60](https://github.com/tjirab/tff/issues/60)) ([264114a](https://github.com/tjirab/tff/commit/264114a6ae07675d750b1bf134260bcb1ad83d21))
* check to limit view nesting depth in DAG ([#25](https://github.com/tjirab/tff/issues/25)) ([#57](https://github.com/tjirab/tff/issues/57)) ([01f2d09](https://github.com/tjirab/tff/commit/01f2d09d713c46b2c4b0c49258b7a53d3f652031))
* unify CLI commands into tff lint ([#59](https://github.com/tjirab/tff/issues/59)) ([2f4cd01](https://github.com/tjirab/tff/commit/2f4cd01803ea595666208df16c705bb234084b34))

## [0.2.2](https://github.com/tjirab/tff/compare/tff-core-v0.2.1...tff-core-v0.2.2) (2026-06-27)


### Features

* add EnvironmentAgnosticReferences rule to ban hardcoded environments ([#55](https://github.com/tjirab/tff/issues/55)) ([f408f03](https://github.com/tjirab/tff/commit/f408f03cdd11e01aa7efa54c0acebf33d9a1fba0))
* make SQL dialect mandatory and remove bigquery defaults ([#52](https://github.com/tjirab/tff/issues/52)) ([f8528aa](https://github.com/tjirab/tff/commit/f8528aad2febb9e1c2a9f8aa554f2b51fff9bbb8))
* rename no_select_star rule to ban_select_star ([#54](https://github.com/tjirab/tff/issues/54)) ([0928958](https://github.com/tjirab/tff/commit/09289587aa13dc24a9cdb139d2a4da050f6b4f9e))
* resolve jinja parsing and unique test mapping in tff-dbt ([#49](https://github.com/tjirab/tff/issues/49)) ([2e14962](https://github.com/tjirab/tff/commit/2e14962d6407496b249c6158eaf40d74860e663b))

## [0.2.1](https://github.com/tjirab/tff/compare/tff-core-v0.2.0...tff-core-v0.2.1) (2026-06-27)


### Features

* migrate repository to tff monorepo with core, sqlmesh, and dbt packages ([#39](https://github.com/tjirab/tff/issues/39)) ([d622758](https://github.com/tjirab/tff/commit/d622758e1ff20ba7153bdbe7d816357ce72ecfd5))
