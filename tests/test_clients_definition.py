from src.clients import CAPABILITIES, CLIENTS, STATES


def test_every_client_declares_every_capability_with_a_known_state():
    for c in CLIENTS:
        assert set(c.capabilities) == set(CAPABILITIES), c.id
        assert set(c.capabilities.values()) <= set(STATES), c.id
        for cap, state in c.capabilities.items():
            if state != "supported":
                assert c.notes.get(cap), f"{c.id}.{cap} is {state} without a note"
