"""JavaScript and TypeScript extraction through the graph and debt agent."""

from pathlib import Path

import pytest

from strata.agents.debt import OwnershipWeightedDebtAgent
from strata.config import load_config
from strata.graph.ingestion import IngestionService
from strata.llm.source import SourceLocator
from tests.project_fixture import Project


@pytest.mark.parametrize(
    ("file", "code", "language"),
    [
        ("entry.js", "export function run() { return 1; }", "JavaScript"),
        ("entry.jsx", "export const run = () => <span />;", "JavaScript"),
        ("entry.mjs", "export const run = () => 1;", "JavaScript"),
        ("entry.cjs", "const run = () => 1; module.exports = run;", "JavaScript"),
        ("entry.ts", "export function run(): number { return 1; }", "TypeScript"),
        ("entry.tsx", "export const run = () => <span />;", "TypeScript"),
        ("entry.mts", "export const run = (): number => 1;", "TypeScript"),
        ("entry.cts", "const run = (): number => 1;", "TypeScript"),
    ],
)
def test_script_suffixes_build_modules_and_functions(
    tmp_path: Path, file: str, code: str, language: str
) -> None:
    project = Project(tmp_path)
    project.write(file, code)
    ingestion = IngestionService()

    assert ingestion.ingest(project.config).complete
    module = ingestion.graph_store.get_node(f"module:r:js/{file}")
    symbol = ingestion.graph_store.get_node(f"function:r:{file}:run")
    assert module is not None and module.properties["language"] == language
    assert symbol is not None and symbol.properties["start_line"] == "1"


def test_javascript_dependencies_complexity_and_source_reach_debt_agent(tmp_path: Path) -> None:
    project = Project(tmp_path)
    project.configure(medium_risk=0)
    project.write("src/util.ts", "export const calculate = (input: number) => input;\n")
    project.write("src/lazy.mjs", "export const ready = true;\n")
    project.write("tests/render.test.ts", "import { calculate } from '../src/util.js';\n")
    project.write("tests/types.test.ts", "import type { Model } from '../src/util.js';\n")
    project.write(
        "src/render.tsx",
        """import { calculate } from './util.js';
export { calculate } from './util';
const path = require('node:path');
export class Panel {
    render(input: number) {
        if (input > 0 && calculate(input)) {
            return <div>{input}</div>;
        }
        return null;
    }
}
export const Render = () => import('./lazy.mjs');
export const render = () => null;
""",
    )
    ingestion = IngestionService()
    assert ingestion.ingest(project.config).complete
    graph = ingestion.graph_store

    assert {
        (edge.source_id, edge.target_id) for edge in graph.list_edges(edge_type="IMPORTS")
    } >= {
        ("module:r:js/tests/render.test.ts", "module:r:js/src/util.ts"),
        ("module:r:js/src/render.tsx", "module:r:js/src/util.ts"),
        ("module:r:js/src/render.tsx", "module:r:js/src/lazy.mjs"),
        ("module:r:js/src/render.tsx", "module-ref:node:path"),
    }
    file_node = graph.get_node("file:r:src/render.tsx")
    assert file_node is not None and file_node.properties["max_cyclomatic"] == "3"
    assert graph.get_node("class:r:src/render.tsx:Panel") is not None
    assert graph.get_node("function:r:src/render.tsx:Render") is not None
    assert graph.get_node("function:r:src/render.tsx:render") is not None

    method = graph.get_node("function:r:src/render.tsx:Panel.render")
    config = load_config(project.config)
    assert method is not None
    source = SourceLocator(config).locate(method, graph)
    assert source is not None
    assert (source.start_line, source.end_line) == (5, 10)
    assert "return <div>" in source.text and "class Panel" not in source.text

    ranked = OwnershipWeightedDebtAgent().run_ranked(graph_store=graph, config=config)
    util = next(item.finding for item in ranked if item.finding.locations[0].path == "src/util.ts")
    assert any(
        item.evidence_type == "test-gap" and item.value.startswith("1 direct")
        for item in util.evidence
    )


def test_invalid_typescript_keeps_file_metadata_and_reports_incomplete(tmp_path: Path) -> None:
    project = Project(tmp_path)
    project.write("broken.ts", "export const broken: = ;\n")
    project.write("valid.py", "def go():\n    return 1\n")
    ingestion = IngestionService()

    result = ingestion.ingest(project.config)

    assert not result.complete
    assert any("TypeScript" in warning and "line 1" in warning for warning in result.warnings)
    assert ingestion.graph_store.get_node("file:r:broken.ts") is not None
    assert ingestion.graph_store.get_node("function:r:valid.py:go") is not None
