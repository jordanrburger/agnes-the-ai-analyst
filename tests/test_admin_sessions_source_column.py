from __future__ import annotations


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


class TestSourceColumn:
    def test_page_renders_source_column_and_provenance_strings(self, seeded_app):
        text = seeded_app["client"].get("/_legacy/admin/sessions", headers=_auth(seeded_app["admin_token"])).text
        for needle in (
            "<th>Source</th>",
            "sourceCell(",
            "upload: 'Uploaded'",
            "telemetry: 'Telemetry'",
            "cli: 'All coding clients'",
            "does not include subagent calls",
            "by subagents",
            "Unassigned",
        ):
            assert needle in text
