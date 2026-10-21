from app.web import vocabulary as v


def test_four_sharing_states_in_order():
    assert v.SHARING_LABELS == ("Private", "Groups", "Everyone", "Public link")
    assert v.SHARING_FIELD == "Sharing"


def test_every_state_has_a_tooltip_and_everyone_names_the_instance():
    tips = {label: v.sharing_tooltip(label, "Acme") for label in v.SHARING_LABELS}
    assert all(tips.values())
    assert tips["Everyone"] == "Everyone signed in to Acme."
    assert tips["Public link"] == "Anyone with the link."


def test_a_share_waiting_for_an_admin_has_one_word():
    assert v.SHARING_PENDING == "Waiting for approval"
    assert v.SHARING_PENDING_HELP == "An admin reviews it"
