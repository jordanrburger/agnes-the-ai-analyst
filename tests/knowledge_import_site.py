from __future__ import annotations

import contextlib
import json
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from src.knowledge_import import confluence_client

TENANT = "/ex/confluence/cloud-1/wiki"
MEDIA_HOST = "api.media.atlassian.com"


def page_row(pid, title, parent=None, parent_type="page", status="current", version=1):
    return {
        "id": pid,
        "title": title,
        "parentId": parent,
        "parentType": parent_type if parent else None,
        "status": status,
        "spaceId": "1",
        "authorId": "u1",
        "createdAt": "2024-01-01T00:00:00Z",
        "version": {"number": version, "createdAt": "2024-02-01T00:00:00Z", "authorId": "u1"},
    }


class FakeSite:
    def __init__(self):
        self.space = {
            "id": "1",
            "key": "ENG",
            "name": "Engineering",
            "type": "global",
            "status": "current",
            "homepageId": "10",
        }
        self.pages: dict[str, dict] = {}
        self.containers: dict[str, dict] = {}
        self.restricted: dict[str, object] = {}
        self.versions: dict[str, list[dict]] = {}
        self.attachments: dict[str, list[dict]] = {}
        self.comments: dict[str, list[dict]] = {}
        self.labels: dict[str, list[str]] = {}
        self.blog_posts: list[dict] = []
        self.search_extra: list[dict] = []
        self.other_pages: dict[str, dict] = {}
        self.historical: dict[str, str] = {}
        self.attachment_comments: dict[str, list[str]] = {}
        self.databases: dict[str, dict[str, list[dict]]] = {}
        self.users = {"u1": "Ada Lovelace", "u2": "Grace Hopper"}
        self.page_size = 2
        self.calls: list[tuple[str, dict, dict]] = []
        self.downloads: list[tuple[str, dict]] = []
        self.redirect_to: str | None = None
        self.hook = None

    def add_page(
        self, pid, title, parent=None, parent_type="page", status="current", versions=None, body="<p>text</p>"
    ):
        versions = versions or [
            {"number": 1, "createdAt": "2024-02-01T00:00:00Z", "authorId": "u1", "message": None, "body": body}
        ]
        self.pages[pid] = page_row(pid, title, parent, parent_type, status, versions[-1]["number"])
        self.versions[pid] = versions

    def add_folder(self, fid, title, parent=None, parent_type="page"):
        self.containers[fid] = {
            "id": fid,
            "title": title,
            "parentId": parent,
            "parentType": parent_type if parent else None,
            "spaceId": "1",
            "status": "current",
            "kind": "folder",
        }

    def add_database(self, did, title, parent, fields, entries):
        self.add_folder(did, title, parent=parent)
        self.containers[did]["kind"] = "database"
        self.databases[did] = {"fields": fields, "entries": entries}

    def paged(self, path, query, items):
        offset = int(query["cursor"][1:]) if "cursor" in query else 0
        chunk = items[offset : offset + self.page_size]
        links = {}
        if offset + self.page_size < len(items):
            rest = {k: v for k, v in query.items() if k != "cursor"}
            links["next"] = f"/wiki{path}?{urlencode({**rest, 'cursor': f'c{offset + self.page_size}'})}"
        return {"results": chunk, "_links": links}

    def children_of(self, parent):
        out = []
        for pid, row in self.pages.items():
            if row["parentId"] == parent:
                out.append(
                    {
                        "id": pid,
                        "type": "page",
                        "title": row["title"],
                        "status": row["status"],
                        "spaceId": "1",
                        "childPosition": int(pid),
                    }
                )
        for fid, row in self.containers.items():
            if row["parentId"] == parent:
                out.append(
                    {
                        "id": fid,
                        "type": row["kind"],
                        "title": row["title"],
                        "status": "current",
                        "spaceId": "1",
                        "childPosition": int(fid),
                    }
                )
        return out

    def comment_row(self, comment, kind):
        row = {
            "id": comment["id"],
            "status": "current",
            "pageId": comment.get("page"),
            "parentCommentId": comment.get("parent"),
            "version": {
                "number": 2 if "editedAt" in comment else 1,
                "createdAt": comment.get("editedAt", comment["createdAt"]),
                "authorId": comment.get("editor", comment.get("author", "u2")),
            },
            "body": {"storage": {"representation": "storage", "value": comment["body"]}},
        }
        if kind == "inline":
            row["resolutionStatus"] = comment.get("resolution", "open")
            row["resolutionLastModifiedAt"] = comment.get("resolvedAt")
            row["resolutionLastModifierId"] = comment.get("resolver", "u1")
            row["properties"] = {"inlineOriginalSelection": comment.get("selection"), "inlineMarkerRef": "m1"}
        return row

    def route(self, path, query):
        if path == "/api/v2/spaces/1":
            return self.space
        if path == "/api/v2/spaces":
            spaces = [{"id": "1", "key": "ENG"}, {"id": "2", "key": "OPS"}]
            return {"results": [x for x in spaces if x["key"] == query.get("keys")], "_links": {}}
        if path == "/api/v2/pages":
            rows = [
                {"id": r["id"], "title": r["title"], "spaceId": r.get("spaceId", "1")}
                for r in [*self.pages.values(), *self.other_pages.values()]
                if r.get("spaceId", "1") == query.get("space-id") and r["title"] == query.get("title")
            ]
            return {"results": rows, "_links": {}}
        if m := re.fullmatch(r"/api/v2/blogposts/(\d+)", path):
            found = next((b for b in self.blog_posts if b["id"] == m.group(1)), None)
            return (404,) if found is None else {**found, "spaceId": "1", "status": "current"}
        if path == "/api/v2/spaces/2":
            return {"id": "2", "key": "OPS", "name": "Operations", "type": "global", "status": "current"}
        if path == "/api/v2/spaces/1/pages":
            items = [dict(r) for r in self.pages.values() if (r["status"] == query["status"])]
            return self.paged(path, query, sorted(items, key=lambda r: r["id"]))
        if path == "/rest/api/search":
            assert query["cql"].startswith('space = "ENG" AND type IN ('), query
            found = [{"id": c["id"], "type": c["kind"], "title": c["title"]} for c in self.containers.values()]
            return self.paged(path, query, [{"content": c} for c in found + self.search_extra])
        if path == "/api/v2/spaces/1/blogposts":
            return self.paged(path, query, self.blog_posts)
        if m := re.fullmatch(r"/api/v2/attachments/(att\d+)/footer-comments", path):
            return self.paged(path, query, [{"id": c} for c in self.attachment_comments.get(m.group(1), [])])
        if m := re.fullmatch(r"/api/v2/databases/(\d+)/(fields|entries)", path):
            return self.paged(path, query, self.databases[m.group(1)][m.group(2)])
        if m := re.fullmatch(r"/api/v2/(folders|databases)/(\d+)", path):
            return self.containers[m.group(2)]
        if m := re.fullmatch(r"/api/v2/(pages|folders|databases)/(\d+)/direct-children", path):
            return self.paged(path, query, self.children_of(m.group(2)))
        if m := re.fullmatch(r"/rest/api/content/(\d+)/restriction/byOperation/read", path):
            state = self.restricted.get(m.group(1), False)
            if state == "error":
                return 403, {}
            if state == "malformed":
                return {"restrictions": {}}
            who = query["expand"].split(".")[1]
            if state == "wrongop":
                return {"operation": "update", "restrictions": {who: {"results": []}}}
            if state == "counts":
                return {"operation": "read", "restrictions": {who: {"results": [], "size": 3}}}
            if state == "nested_next":
                return {
                    "operation": "read",
                    "restrictions": {who: {"results": [], "_links": {"next": "/wiki/rest/api/x"}}},
                }
            if state == "bad_size":
                return {"operation": "read", "restrictions": {who: {"results": [], "size": "0"}}}
            if state == "foreign_next":
                return {
                    "operation": "read",
                    "restrictions": {who: {"results": []}},
                    "_links": {"next": "https://evil.example.com/x"},
                }
            has = state is True
            who = query["expand"].split(".")[1]
            full = {"user": {"results": [{"accountId": "u9"}] if has else []}, "group": {"results": []}}
            return {"operation": "read", "restrictions": {who: full[who]}}
        if m := re.fullmatch(r"/api/v2/pages/(\d+)/attachments", path):
            rows = [
                {
                    "id": a["id"],
                    "title": a["title"],
                    "mediaType": a["mediaType"],
                    "fileSize": len(a["versions"][-1]["bytes"]),
                    "status": a.get("status", "current"),
                    "version": {"number": a["versions"][-1]["number"]},
                }
                for a in self.attachments.get(m.group(1), [])
                if a.get("status", "current") == query["status"]
            ]
            return self.paged(path, query, rows)
        if m := re.fullmatch(r"/api/v2/attachments/(att\d+)/versions", path):
            for atts in self.attachments.values():
                for a in atts:
                    if a["id"] == m.group(1):
                        rows = [
                            {
                                "number": v["number"],
                                "createdAt": v["createdAt"],
                                "authorId": "u1",
                                **({"attachment": {"title": v["title"]}} if "title" in v else {}),
                            }
                            for v in a["versions"]
                        ]
                        return self.paged(path, query, rows)
        if m := re.fullmatch(r"/api/v2/pages/(\d+)/labels", path):
            return self.paged(
                path, query, [{"id": str(i), "name": n} for i, n in enumerate(self.labels.get(m.group(1), []))]
            )
        if m := re.fullmatch(r"/api/v2/pages/(\d+)/versions", path):
            rows = [
                {
                    "number": v["number"],
                    "createdAt": v["createdAt"],
                    "authorId": v["authorId"],
                    "message": v.get("message"),
                    "page": {
                        "title": v.get("title", self.pages[m.group(1)]["title"]),
                        "id": m.group(1),
                        **(
                            {"body": {"storage": {"representation": "storage", "value": v.get("storage", "")}}}
                            if query.get("body-format") == "storage"
                            else {}
                        ),
                    },
                }
                for v in self.versions[m.group(1)]
            ]
            return self.paged(path, query, rows)
        if m := re.fullmatch(r"/api/v2/pages/(\d+)", path):
            if "version" not in query and m.group(1) in self.historical:
                return {"id": self.historical[m.group(1)], "status": "historical", "spaceId": "1", "title": "Old"}
            if "version" not in query:
                found = self.pages.get(m.group(1)) or self.other_pages.get(m.group(1))
                return found if found is not None else (404,)
            number = int(query["version"])
            body = next(v for v in self.versions[m.group(1)] if v["number"] == number)["body"]
            return {
                "id": m.group(1),
                "body": {query["body-format"]: {"representation": query["body-format"], "value": body}},
            }
        if m := re.fullmatch(r"/api/v2/pages/(\d+)/(footer|inline)-comments", path):
            rows = [c for c in self.comments.get(m.group(1), []) if c["kind"] == m.group(2) and not c.get("parent")]
            return self.paged(path, query, [self.comment_row(c, m.group(2)) for c in rows])
        if m := re.fullmatch(r"/api/v2/(footer|inline)-comments/(\w+)/children", path):
            rows = [c for kids in self.comments.values() for c in kids if c.get("parent") == m.group(2)]
            return self.paged(path, query, [self.comment_row(c, m.group(1)) for c in rows])
        if m := re.fullmatch(r"/api/v2/(footer|inline)-comments/(\w+)", path):
            assert query == {"body-format": "atlas_doc_format"}, query
            found = next(c for kids in self.comments.values() for c in kids if c["id"] == m.group(2))
            document = found.get("adf", {"type": "doc", "version": 1, "content": []})
            number = found.get("adf_version", 2 if "editedAt" in found else 1)
            return {
                "id": found["id"],
                "version": {"number": number},
                "body": {"atlas_doc_format": {"value": json.dumps(document)}},
            }
        if m := re.fullmatch(r"/api/v2/(footer|inline)-comments/(\w+)/versions", path):
            found = next(c for kids in self.comments.values() for c in kids if c["id"] == m.group(2))
            if found.get("no_versions"):
                return 404, {}
            rows = [{"number": 1, "createdAt": found["createdAt"], "authorId": found.get("author", "u2")}]
            return self.paged(path, query, rows)
        if path == "/rest/api/user":
            name = self.users.get(query["accountId"])
            return (404, {}) if name is None else {"displayName": name}
        raise AssertionError(f"unexpected Confluence call {path} {query}")

    def __call__(self, url, headers, client=None):
        parts = urlsplit(url)
        assert parts.netloc == "api.atlassian.com" and parts.path.startswith(TENANT + "/"), url
        path = parts.path[len(TENANT) :]
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.calls.append((path, query, dict(headers)))
        if self.hook is not None:
            short = self.hook(len(self.calls), path, query)
            if short is not None:
                return short[0], short[1] if len(short) > 1 else {}, b"{}"
        found = self.route(path, query)
        if isinstance(found, tuple):
            return found[0], {}, b"{}"
        payload = json.dumps(found).encode()
        if len(payload) > confluence_client.MAX_RESPONSE_BYTES:
            raise confluence_client.ConfluenceError("response_too_large")
        return 200, {}, payload

    def file_bytes(self, attachment_id, number):
        for atts in self.attachments.values():
            for a in atts:
                if a["id"] == attachment_id:
                    return next(v["bytes"] for v in a["versions"] if v["number"] == number)
        raise AssertionError(f"no such attachment {attachment_id}")

    def stream_factory(self):
        site = self

        @contextlib.contextmanager
        def stream(url, headers, client=None):
            parts = urlsplit(url)
            site.downloads.append((url, dict(headers)))
            if parts.netloc == "api.atlassian.com":
                found = re.search(r"/content/(\d+)/child/attachment/(\d+)/download", parts.path)
                assert found, url
                number = parse_qs(parts.query)["version"][0]
                target = site.redirect_to or f"https://{MEDIA_HOST}/file/{found.group(2)}-{number}/binary?token=t"
                yield 302, {"location": target}, iter(())
                return
            if parts.netloc == MEDIA_HOST:
                found = re.search(r"/file/(\d+)-(\d+)/binary", parts.path)
                assert found, url
                yield 200, {}, iter([site.file_bytes(f"att{found.group(1)}", int(found.group(2)))])
                return
            yield 200, {}, iter([b"foreign"])

        return stream
