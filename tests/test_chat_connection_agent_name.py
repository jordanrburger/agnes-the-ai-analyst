from __future__ import annotations

from app.instance_config import get_instance_brand_short
from app.services.chat_connections import agent_display_name


def test_the_general_chat_is_named_after_the_brand_on_connection_cards():
    assert agent_display_name({"name": "Default", "is_default": True}) == get_instance_brand_short()


def test_a_named_agent_keeps_its_own_name():
    assert agent_display_name({"name": "Support desk", "is_default": False}) == "Support desk"
    assert agent_display_name(None) is None
