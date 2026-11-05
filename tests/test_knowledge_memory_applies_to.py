from app.api import knowledge_memory


class _Groups:
    def get(self, group_id):
        return {"id": group_id, "name": "Finance team"} if group_id == "g1" else None


class _Users:
    def get_by_id(self, user_id):
        return {"id": user_id, "name": "Dana Novak", "email": "dana@example.com"}


def test_applies_to_names_company_group_and_people(monkeypatch):
    monkeypatch.setattr(knowledge_memory, "user_groups_repo", lambda: _Groups())
    monkeypatch.setattr(knowledge_memory, "users_repo", lambda: _Users())
    labels = knowledge_memory._applies_to({"all", "group:g1", "group:gone", "user:me", "user:u2"}, "me")
    assert labels == {
        "all": "Company",
        "group:g1": "Finance team",
        "group:gone": "A group",
        "user:me": "Just you",
        "user:u2": "Only Dana Novak",
    }
