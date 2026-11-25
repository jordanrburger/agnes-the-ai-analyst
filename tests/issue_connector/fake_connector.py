from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any

API = "/api/issue-connector/v1"
ANSWER = "Try refreshing the table."


@dataclass
class Message:
    message_id: str
    author: str
    body: str


@dataclass
class Thread:
    thread_ref: str
    report_id: str
    messages: list[Message] = field(default_factory=list)
    status: str | None = None
    responder: str | None = None


class FakeConnector:
    def __init__(self, client: Any, token: str) -> None:
        self.client = client
        self.headers = {"Authorization": f"Bearer {token}"}
        self.threads: dict[str, Thread] = {}
        self.delivered: dict[str, dict] = {}
        self.resyncs = 0
        self.verdict: str | None = None
        self.by_report = False
        self.answers: dict[str, dict] = {}
        self._ids = itertools.count(1)
        self.cursor = self._head()

    def _id(self, prefix: str) -> str:
        return f"{prefix}{next(self._ids)}"

    def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        return getattr(self.client, method)(f"{API}{path}", headers=self.headers, **kwargs)

    def _append(self, thread: Thread, author: str, body: str, prefix: str = "B") -> str:
        message_id = self._id(prefix)
        thread.messages.append(Message(message_id, author, body))
        return message_id

    def file(self, poster: dict, body: str) -> Thread:
        thread_ref, message_id = self._id("T"), self._id("M")
        r = self._call(
            "post",
            "/reports",
            json={"thread_ref": thread_ref, "message_id": message_id, "poster": poster, "body": body},
        )
        assert r.status_code == 201, r.text
        report = r.json()["report"]
        thread = Thread(thread_ref, report["id"], [Message(message_id, poster["name"], body)], report["status"])
        self.threads[thread_ref] = thread
        return thread

    def send(
        self, thread: Thread, poster: dict, body: str, message_id: str | None = None, verdict: str | None = None
    ) -> dict:
        message_id = message_id or self._append(thread, poster["name"], body, "M")
        payload = {"thread_ref": thread.thread_ref, "message_id": message_id, "poster": poster, "body": body}
        if verdict is not None:
            payload["verdict"] = verdict
        r = self._call("post", "/comments", json=payload)
        assert r.status_code in (200, 201), r.text
        return r.json()

    def resolve(self, thread: Thread, actor: dict) -> Any:
        return self._call("post", "/resolve", json={"thread_ref": thread.thread_ref, "actor": actor})

    def _head(self) -> str:
        r = self._call("get", "/feed", params={"from": "now"})
        page = r.json()
        assert r.status_code == 200 and page["events"] == [], r.text
        return page["cursor"]

    def links(self, after: str | None = None) -> dict:
        r = self._call("get", "/links", params={"after": after} if after else {})
        assert r.status_code == 200, r.text
        return r.json()

    def poll(self) -> list[dict]:
        events: list[dict] = []
        while True:
            r = self._call("get", "/feed", params={"cursor": self.cursor})
            page = r.json()
            if r.status_code == 410:
                assert page["detail"]["resync"] is True, r.text
                self.resync()
                return events
            assert r.status_code == 200, r.text
            acks = [self._deliver(event) for event in page["events"]]
            if self._ack([a for a in acks if a is not None]):
                self._catch_up_from_links()
            self.cursor = page["cursor"]
            events += page["events"]
            if not page["more"]:
                return events

    def resync(self) -> None:
        self.resyncs += 1
        head = self._head()
        self._catch_up_from_links()
        self.cursor = head

    def _catch_up_from_links(self) -> None:
        again = True
        while again:
            page = self.links()
            answers = page["answer_requests"]
            requests = [self._open_thread(r) for r in page["thread_requests"]]
            again = (
                self._ack(requests)
                or page["thread_requests_more"]
                or (page["answer_requests_more"] and self.verdict is not None)
            )
            while True:
                for link in page["data"]:
                    ref, report = link["thread_ref"], link["report"]
                    thread = self.threads.setdefault(ref, Thread(ref, report["id"]))
                    thread.status = report["status"]
                    thread.responder = link["responder"] and link["responder"]["name"]
                    self._catch_up(thread, link["pending_comments"])
                    again = again or link["pending_more"]
                if not page["has_more"]:
                    break
                page = self.links(page["next_cursor"])
            for request in answers:
                self._answer(request)

    def _deliver(self, event: dict) -> dict | None:
        if event["event_id"] in self.delivered:
            return self.delivered[event["event_id"]]
        if event["type"] == "thread.requested":
            return self._open_thread(event)
        if event["type"] == "answer.requested":
            self._answer(event)
            return None
        thread = self.threads.get(event["thread_ref"])
        data = event["data"]
        if thread is None:
            return None
        if event["type"] == "comment.created":
            author, text = data["author"]["name"], data["body"]
        elif event["type"] == "status.changed":
            thread.status = data["to"]
            author, text = "Agnes", f"Status: {data['to']}" + (f" ({data['note']})" if data["note"] else "")
        elif event["type"] == "responder.changed":
            thread.responder = data["responder"]["name"]
            author, text = "Agnes", f"Responder: {data['responder']['name']}"
        else:
            return None
        ack = {"event_id": event["event_id"], "message_id": self._append(thread, author, text)}
        self.delivered[event["event_id"]] = ack
        return ack

    def _open_thread(self, request: dict) -> dict:
        thread = Thread(self._id("T"), request["report"]["id"])
        self.threads[thread.thread_ref] = thread
        data = request["data"]
        root = "\n\n".join(part for part in (data["title"], data.get("body")) if part)
        message_id = self._append(thread, data["reporter"]["name"], root)
        ack = {"event_id": request["event_id"], "message_id": message_id, "thread_ref": thread.thread_ref}
        self.delivered[request["event_id"]] = ack
        return ack

    def _answer(self, request: dict) -> None:
        report_id = request["report"]["id"]
        if self.verdict is None or report_id in self.answers:
            return
        thread = self.threads.get(request["thread_ref"]) or next(
            (t for t in self.threads.values() if t.report_id == report_id), None
        )
        target = {"report_id": report_id} if self.by_report or thread is None else {"thread_ref": thread.thread_ref}
        body = {**target, "verdict": self.verdict}
        if self.verdict == "solved":
            body.update(message_id=self._id("A"), body=ANSWER)
        r = self._call("post", "/answer", json=body)
        result = r.json()
        refused = r.status_code == 409 and result["detail"]["error"] in ("not_held", "already_answered")
        assert refused or (r.status_code == 200 and result["replayed"] is False), r.text
        self.answers[report_id] = result
        if thread is None or refused:
            return
        thread.status = result["report"]["status"]
        if self.verdict == "solved":
            thread.messages.append(Message(body["message_id"], "Automated answer", ANSWER))

    def _catch_up(self, thread: Thread, comments: list[dict]) -> None:
        self._ack(
            [
                {"comment_id": c["comment_id"], "message_id": self._append(thread, c["author"]["name"], c["body"])}
                for c in comments
            ]
        )

    def _ack(self, acks: list[dict]) -> bool:
        if not acks:
            return False
        r = self._call("post", "/acks", json={"acks": acks})
        result = r.json()
        assert r.status_code == 200 and result["rejected"] == [], r.text
        for link in result["links"]:
            thread = self.thread_for(link["report_id"])
            thread.status = link["status"]
            thread.responder = link["responder"] and link["responder"]["name"]
            self._catch_up(thread, link["pending_comments"])
        return any(link["pending_more"] for link in result["links"])

    def bodies(self, thread: Thread) -> list[str]:
        return [m.body for m in thread.messages]

    def thread_for(self, report_id: str) -> Thread:
        (thread,) = [t for t in self.threads.values() if t.report_id == report_id]
        return thread
