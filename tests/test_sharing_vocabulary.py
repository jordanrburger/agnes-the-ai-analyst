from app.web import vocabulary as v


def test_every_state_has_a_tooltip_and_everyone_names_the_instance():
    tips = {label: v.sharing_tooltip(label, "Acme") for label in v.SHARING_LABELS}
    assert all(tips.values())
    assert tips["Everyone"] == "Everyone signed in to Acme."
    assert tips["Public link"] == "Anyone with the link."
