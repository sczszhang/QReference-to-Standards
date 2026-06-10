import pytest
from app.schemas.schemas import BidOutlineNode, RequirementItem


class TestBidOutlineNode:
    def test_leaf_node_defaults(self):
        node = BidOutlineNode(id="1.1", title="test")
        assert node.children == []

    def test_tree_structure(self):
        root = BidOutlineNode(id="1", title="章1", children=[
            BidOutlineNode(id="1.1", title="节1.1", children=[
                BidOutlineNode(id="1.1.1", title="小节1.1.1"),
            ]),
        ])
        assert len(root.children) == 1
        assert root.children[0].children[0].id == "1.1.1"

    def test_requirement_item_defaults(self):
        item = RequirementItem(text="测试要求")
        assert item.id == ""


class TestNormalizeRequirements:
    def test_normalize_strings(self):
        from app.services.bid_service import _normalize_requirements
        items = ["要求A", "要求B"]
        result = _normalize_requirements(items, "TR")
        assert len(result) == 2
        assert result[0]["id"] == "TR1"
        assert result[0]["text"] == "要求A"
        assert result[1]["id"] == "TR2"

    def test_normalize_dicts(self):
        from app.services.bid_service import _normalize_requirements
        items = [{"id": "C1", "text": "要求C"}, {"text": "要求D"}]
        result = _normalize_requirements(items, "SC")
        assert result[0]["id"] == "C1"
        assert result[0]["text"] == "要求C"
        assert result[1]["id"] == "SC2"
        assert result[1]["text"] == "要求D"

    def test_normalize_empty(self):
        from app.services.bid_service import _normalize_requirements
        assert _normalize_requirements([], "SC") == []

    def test_normalize_none_text(self):
        from app.services.bid_service import _normalize_requirements
        items = [{"id": "SC1", "text": None}]
        result = _normalize_requirements(items, "SC")
        assert result[0]["text"] == ""


class TestBidOutlineTree:
    def test_renumber_simple(self):
        from app.services.bid_service import _renumber_outline_tree
        nodes = [{"title": "A", "children": []}, {"title": "B", "children": []}]
        result = _renumber_outline_tree(nodes)
        assert result[0]["id"] == "1"
        assert result[1]["id"] == "2"

    def test_renumber_nested(self):
        from app.services.bid_service import _renumber_outline_tree
        nodes = [{"title": "A", "children": [
            {"title": "A1", "children": [
                {"title": "A1a", "children": []}
            ]}
        ]}]
        result = _renumber_outline_tree(nodes)
        assert result[0]["id"] == "1"
        assert result[0]["children"][0]["id"] == "1.1"
        assert result[0]["children"][0]["children"][0]["id"] == "1.1.1"

    def test_renumber_preserves_fields(self):
        from app.services.bid_service import _renumber_outline_tree
        nodes = [{"title": "A", "description": "desc A", "source_requirement_id": "SC1", "children": []}]
        result = _renumber_outline_tree(nodes)
        assert result[0]["description"] == "desc A"
        assert result[0]["source_requirement_id"] == "SC1"

    def test_fallback_outline_tree_structure(self):
        from app.services.bid_service import _fallback_outline_tree
        tree = _fallback_outline_tree()
        assert len(tree) >= 6
        assert all("id" in n and "title" in n for n in tree)
        assert all(len(n.get("children", [])) >= 1 for n in tree)


class TestFlattenLeaves:
    def test_simple_tree(self):
        from app.services.bid_service import _flatten_leaf_nodes
        tree = [
            {"id": "1", "title": "章1", "children": [
                {"id": "1.1", "title": "节1.1", "children": [
                    {"id": "1.1.1", "title": "条1.1.1", "children": []}
                ]}
            ]}
        ]
        leaves = _flatten_leaf_nodes(tree)
        assert len(leaves) == 1
        assert leaves[0]["full_title"] == "章1 > 节1.1 > 条1.1.1"

    def test_multiple_leaves(self):
        from app.services.bid_service import _flatten_leaf_nodes
        tree = [
            {"id": "1", "title": "章1", "children": [
                {"id": "1.1", "title": "节1.1", "children": []},
                {"id": "1.2", "title": "节1.2", "children": []},
            ]},
            {"id": "2", "title": "章2", "children": [
                {"id": "2.1", "title": "节2.1", "children": []},
            ]},
        ]
        leaves = _flatten_leaf_nodes(tree)
        assert len(leaves) == 3
        assert leaves[0]["full_title"] == "章1 > 节1.1"

    def test_empty_tree(self):
        from app.services.bid_service import _flatten_leaf_nodes
        assert _flatten_leaf_nodes([]) == []

    def test_preserves_fields(self):
        from app.services.bid_service import _flatten_leaf_nodes
        tree = [{"id": "1", "title": "章1", "description": "测试", "source_requirement_id": "SC1", "children": []}]
        leaves = _flatten_leaf_nodes(tree)
        assert leaves[0]["description"] == "测试"
        assert leaves[0]["source_requirement_id"] == "SC1"


class TestSerializeOutlineForPrompt:
    def test_simple_list(self):
        from app.services.bid_service import _serialize_outline_for_prompt
        nodes = [
            {"id": "1", "title": "章1", "children": [
                {"id": "1.1", "title": "节1.1", "children": []}
            ]}
        ]
        result = _serialize_outline_for_prompt(nodes)
        assert "1. 章1" in result
        assert "  1.1 节1.1" in result

    def test_three_levels(self):
        from app.services.bid_service import _serialize_outline_for_prompt
        nodes = [
            {"id": "1", "title": "A", "children": [
                {"id": "1.1", "title": "B", "children": [
                    {"id": "1.1.1", "title": "C", "children": []}
                ]}
            ]}
        ]
        result = _serialize_outline_for_prompt(nodes)
        lines = result.split("\n")
        assert lines[0] == "1. A"
        assert lines[1] == "  1.1 B"
        assert lines[2] == "    1.1.1 C"

    def test_empty(self):
        from app.services.bid_service import _serialize_outline_for_prompt
        assert _serialize_outline_for_prompt([]) == ""


class TestCheckRequirementCoverage:
    def test_full_coverage(self):
        from app.services.bid_service import _check_requirement_coverage
        outline = [
            {"id": "1", "title": "A", "children": [
                {"id": "1.1", "title": "A1", "source_requirement_id": "SC1,TR1", "children": []}
            ]}
        ]
        analysis = {
            "scoring_criteria": [{"id": "SC1", "text": "评分1"}],
            "technical_requirements": [{"id": "TR1", "text": "技术1"}]
        }
        assert _check_requirement_coverage(outline, analysis) == []

    def test_partial_coverage(self):
        from app.services.bid_service import _check_requirement_coverage
        outline = [
            {"id": "1", "title": "A", "children": [
                {"id": "1.1", "title": "A1", "source_requirement_id": "SC1", "children": []}
            ]}
        ]
        analysis = {
            "scoring_criteria": [{"id": "SC1", "text": "评分1"}],
            "technical_requirements": [{"id": "TR1", "text": "技术1"}]
        }
        gaps = _check_requirement_coverage(outline, analysis)
        assert "TR1" in gaps
        assert "SC1" not in gaps

    def test_empty_outline(self):
        from app.services.bid_service import _check_requirement_coverage
        assert _check_requirement_coverage([], {"scoring_criteria": [{"id": "SC1"}]}) == ["SC1"]


class TestOutlineValidation:
    def test_valid_tree(self):
        from app.services.bid_service import _validate_outline_tree
        tree = [{"title": "A", "children": [{"title": "A1", "children": []}]}]
        result = _validate_outline_tree(tree)
        assert result["valid"] is True

    def test_missing_title(self):
        from app.services.bid_service import _validate_outline_tree
        tree = [{"no_title": True, "children": []}]
        result = _validate_outline_tree(tree)
        assert result["valid"] is False
        assert any("title" in e for e in result["errors"])

    def test_invalid_not_list(self):
        from app.services.bid_service import _validate_outline_tree
        result = _validate_outline_tree("not a list")
        assert result["valid"] is False

    def test_max_nodes_exceeded(self):
        from app.services.bid_service import _validate_outline_tree
        tree = [{"title": str(i), "children": []} for i in range(101)]
        result = _validate_outline_tree(tree, max_nodes=100)
        assert result["valid"] is False

    def test_repair_json_fences(self):
        from app.services.bid_service import _repair_outline_json
        raw = "```json\n{\"outline\": []}\n```"
        result = _repair_outline_json(raw)
        assert result == '{"outline": []}'

    def test_repair_no_fences(self):
        from app.services.bid_service import _repair_outline_json
        raw = '{"outline": [{"title": "A", "children": []}]}'
        result = _repair_outline_json(raw)
        assert result == raw

    def test_repair_leading_text(self):
        from app.services.bid_service import _repair_outline_json
        raw = "Here is the JSON:\n\n```\n{\"outline\": []}\n```"
        result = _repair_outline_json(raw)
        assert '{"outline": []}' in result


class TestAnalyzeBidDocument:
    def test_fallback_when_no_api_key(self, monkeypatch):
        import asyncio
        monkeypatch.setattr("app.services.bid_service.DEEPSEEK_API_KEY", "")
        from app.services.bid_service import analyze_bid_document
        result = asyncio.run(analyze_bid_document("test tender text"))
        assert result["project_name"] == ""
        assert result["scoring_criteria"] == []


class TestGenerateOutlineSelfRepair:
    def test_fallback_on_all_attempts_failed(self, monkeypatch):
        import asyncio
        monkeypatch.setattr("app.services.bid_service.DEEPSEEK_API_KEY", "")
        from app.services.bid_service import generate_outline
        result = asyncio.run(generate_outline({}))
        assert len(result["outline"]) >= 6
        assert all("title" in n for n in result["outline"])
