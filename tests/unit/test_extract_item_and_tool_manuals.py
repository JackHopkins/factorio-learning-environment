import ast
import importlib
import inspect
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from fle.env.entities import Entity, Position
from fle.env.game_types import Prototype
from fle.env.tools import Tool
from fle.env.tools.agent.extract_item.client import ExtractItem
from fle.env.tools.agent.get_entities.client import GetEntities
from fle.env.tools.agent.get_resource_patch.client import GetResourcePatch
from fle.env.tools.agent.move_to.client import MoveTo
from fle.env.tools.agent.nearest_buildable.client import NearestBuildable

AGENT_TOOLS_DIR = (
    Path(__file__).resolve().parents[2] / "fle" / "env" / "tools" / "agent"
)


def _load_agent_tool_signatures() -> dict[str, inspect.Signature]:
    signatures: dict[str, inspect.Signature] = {}
    for client_file in sorted(AGENT_TOOLS_DIR.glob("*/client.py")):
        tool_name = client_file.parent.name
        module = importlib.import_module(f"fle.env.tools.agent.{tool_name}.client")
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if (
                issubclass(obj, Tool)
                and obj is not Tool
                and obj.__module__ == module.__name__
            ):
                signatures[tool_name] = inspect.signature(obj.__call__)
                break
    return signatures


def _extract_python_blocks(markdown_text: str) -> list[str]:
    pattern = re.compile(r"```python\s*\n(.*?)```", re.DOTALL)
    return pattern.findall(markdown_text)


class TestExtractItemValidation:
    def test_rejects_invalid_source_with_value_error(self) -> None:
        tool = ExtractItem(connection=MagicMock(), game_state=MagicMock())
        tool.execute = MagicMock()

        with pytest.raises(
            ValueError,
            match="The second argument must be an Entity or Position object",
        ):
            tool(Prototype.Coal, "not-an-entity", 5)

        tool.execute.assert_not_called()

    def test_rejects_invalid_prototype_with_value_error(self) -> None:
        tool = ExtractItem(connection=MagicMock(), game_state=MagicMock())
        tool.execute = MagicMock()

        with pytest.raises(
            ValueError,
            match="The first argument must be a Prototype object",
        ):
            tool("coal", Position(x=1.0, y=2.0), 5)  # type: ignore[arg-type]

        tool.execute.assert_not_called()

    def test_accepts_position_and_entity_sources(self) -> None:
        tool = ExtractItem(connection=MagicMock(), game_state=MagicMock())
        tool.execute = MagicMock(return_value=(5, 0.01))

        pos = Position(x=3.5, y=-2.5)
        assert tool(Prototype.IronPlate, pos, 5) == 5
        tool.execute.assert_called_with(
            tool.player_index, "iron-plate", 5, 3.5, -2.5, None
        )

        chest = Entity.model_construct(
            name="iron-chest",
            prototype=Prototype.IronChest,
            position=pos,
        )
        assert tool(Prototype.IronPlate, chest, 3) == 5
        tool.execute.assert_called_with(
            tool.player_index, "iron-plate", 3, 3.5, -2.5, "iron-chest"
        )


class TestMoveToErrorHandling:
    def test_invalid_laying_argument_does_not_raise_unbound_local_error(self) -> None:
        game_state = SimpleNamespace(
            agent_index=0,
            player_location=Position(x=0.0, y=0.0),
            instance=SimpleNamespace(
                get_elapsed_ticks=lambda: 0,
                get_speed=lambda: 1.0,
                fast=True,
            ),
        )
        tool = MoveTo(connection=MagicMock(), game_state=game_state)
        tool.request_path = MagicMock(return_value=1)
        tool.get_path = MagicMock(return_value=[Position(x=1.0, y=1.0)])

        with pytest.raises(Exception, match="Cannot move") as exc_info:
            tool(Position(x=1.0, y=1.0), laying="not-a-prototype")  # type: ignore[arg-type]

        assert not isinstance(exc_info.value, UnboundLocalError)


class TestAgentToolManualsParity:
    @pytest.mark.parametrize(
        "tool_name",
        [
            "get_entities",
            "insert_item",
            "move_to",
            "get_resource_patch",
            "nearest_buildable",
            "place_entity_next_to",
            "connect_entities",
            "place_entity",
            "sleep",
        ],
    )
    def test_manual_code_blocks_parse_and_avoid_broken_references(
        self, tool_name: str
    ) -> None:
        manual_path = AGENT_TOOLS_DIR / tool_name / "agent.md"
        text = manual_path.read_text(encoding="utf-8")
        assert "_placement_feedback" not in text
        assert "Prototypw" not in text

        blocks = _extract_python_blocks(text)
        assert blocks, f"Expected Python examples in {manual_path}"

        signatures = _load_agent_tool_signatures()

        for block in blocks:
            stripped = block.strip()
            try:
                tree = ast.parse(stripped)
            except SyntaxError:
                # Signature-only documentation blocks (single- or multi-line)
                if "->" in stripped:
                    header = (
                        stripped if stripped.startswith("def ") else f"def {stripped}"
                    )
                    tree = ast.parse(f"{header}:\n    ...\n")
                else:
                    raise

            for node in ast.walk(tree):
                # Tools are exposed directly in the namespace, never via `game.<tool>(...)`
                if (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "game"
                ):
                    pytest.fail(
                        f"{tool_name}/agent.md references unbound `game.{node.attr}`"
                    )

                if isinstance(node, ast.Name) and node.id == "IronOre":
                    pytest.fail(
                        f"{tool_name}/agent.md references bare `IronOre` instead of `Resource.IronOre`"
                    )

                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    called = node.func.id
                    if called in signatures:
                        sig = signatures[called]
                        has_var_kw = any(
                            p.kind == inspect.Parameter.VAR_KEYWORD
                            for p in sig.parameters.values()
                        )
                        if not has_var_kw:
                            valid_params = set(sig.parameters.keys()) - {"self"}
                            for kw in node.keywords:
                                if kw.arg is not None:
                                    assert kw.arg in valid_params, (
                                        f"{tool_name}/agent.md calls `{called}({kw.arg}=...)`, "
                                        f"which is not in {sorted(valid_params)}"
                                    )

    def test_get_resource_patch_manual_documents_real_default_radius(self) -> None:
        default_radius = (
            inspect.signature(GetResourcePatch.__call__).parameters["radius"].default
        )
        manual_text = (AGENT_TOOLS_DIR / "get_resource_patch" / "agent.md").read_text(
            encoding="utf-8"
        )
        assert f"default: {default_radius}" in manual_text
        assert "default: 10" not in manual_text

    def test_tool_docstrings_match_runtime_behavior(self) -> None:
        get_entities_doc = inspect.getdoc(GetEntities.__call__) or ""
        assert "player_only" not in get_entities_doc
        assert '"player"' not in get_entities_doc

        nearest_buildable_doc = inspect.getdoc(NearestBuildable.__call__) or ""
        assert "or None" not in nearest_buildable_doc

        extract_item_doc = inspect.getdoc(ExtractItem.__call__) or ""
        assert "CopperWire" not in extract_item_doc
