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
