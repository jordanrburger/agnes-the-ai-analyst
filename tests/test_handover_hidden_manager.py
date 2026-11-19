from types import SimpleNamespace

import src.repositories as repositories
from src.agent_tasks.handover import _manager_of


def test_the_subject_of_a_handover_is_never_a_hidden_manager(monkeypatch):
    managers = {"ann@x.io": "hid@x.io", "hid@x.io": "top@x.io"}
    accounts = {
        email: {"id": f"u_{email[:3]}", "email": email, "name": email, "active": True}
        for email in ("ann@x.io", "hid@x.io", "top@x.io")
    }
    monkeypatch.setattr(
        repositories,
        "directory_repo",
        lambda: SimpleNamespace(
            attributes_by_email=lambda emails: {e: {"manager_email": managers[e]} for e in emails if e in managers}
        ),
    )
    monkeypatch.setattr(repositories, "users_repo", lambda: SimpleNamespace(get_by_email_ci=accounts.get))
    found = _manager_of("ann@x.io", {"u_ann"}, {"hid@x.io": "grp"})
    assert found is not None
    account, subject = found
    assert account["email"] == "top@x.io"
    assert subject == "ann@x.io"
