import src.directory.names as names
import src.repositories as repositories


class _Users:
    def __init__(self, account):
        self.account = account

    def get_by_email_ci(self, email):
        return self.account


def _use(monkeypatch, account, directory_name):
    monkeypatch.setattr(repositories, "users_repo", lambda: _Users(account))

    def fill(refs):
        for ref in refs:
            if not names.display_name(ref.get("name"), None):
                ref["name"] = directory_name

    monkeypatch.setattr(names, "with_directory_names", fill)


def test_account_name_wins(monkeypatch):
    _use(monkeypatch, {"name": "Admin"}, "Zdeněk Šrotýř")
    assert names.name_for_email("Zdenek.Srotyr@example.com") == "Admin"


def test_directory_name_then_email(monkeypatch):
    _use(monkeypatch, None, "Zdeněk Šrotýř")
    assert names.name_for_email("zdenek.srotyr@example.com") == "Zdeněk Šrotýř"
    _use(monkeypatch, None, None)
    assert names.name_for_email("zdenek.srotyr@example.com") == "zdenek.srotyr@example.com"
