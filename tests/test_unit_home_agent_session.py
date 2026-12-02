from app.auth.session_principal import AgentPrincipal
from src.people.unit_home import _may_open


def test_an_agent_session_opens_only_the_data_apps_its_own_authority_reaches():
    agent = AgentPrincipal(
        session_id="s1",
        agent_id="a1",
        owner_user_id="owner1",
        owner_email="owner@example.com",
        intersection={"data_app": frozenset({"open-app"})},
    )
    assert _may_open(agent, "", {"slug": "open-app", "owner_user_id": "owner1"}) is True
    assert _may_open(agent, "", {"slug": "closed-app", "owner_user_id": "owner1"}) is False
