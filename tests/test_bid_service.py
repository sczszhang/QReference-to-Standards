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
