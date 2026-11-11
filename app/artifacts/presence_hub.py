"""The live-cursor rooms of this app process.

Rooms live in memory in one process; the proxy sends every presence route of
the reader host to that process. Per room and per tick the changes are sent to
each socket as one delta. Access and visibility are re-read in a worker thread
at join and every ``RECHECK_SECONDS``; a socket whose last successful
validation is older than ``VALIDATION_MAX_AGE_SECONDS`` is closed.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import secrets
import time
from collections.abc import AsyncIterator, Mapping
from typing import Any

from starlette.websockets import WebSocket, WebSocketState

from app.artifacts import presence

log = logging.getLogger(__name__)

TICK_SECONDS = 1 / 15
RECHECK_SECONDS = 20.0
RECHECK_TIMEOUT_SECONDS = 10.0
VALIDATION_MAX_AGE_SECONDS = 75.0
SOCKET_LIFE_SECONDS = 600.0
AUTH_DEADLINE_SECONDS = 5.0
SEND_TIMEOUT_SECONDS = 5.0

MAX_FRAME_BYTES = 1024
MAX_FRAMES_PER_SECOND = 40
MAX_RATE_STRIKES = 5
MAX_MALFORMED_IN_ROW = 3
MAX_PEERS_LISTED = 50
MAX_PENDING_CHANGES = 200
MAX_ANCHOR_CHARS = 256

CLOSE_BUSY = 1013
CLOSE_MALFORMED = 4400
CLOSE_AUTH = 4401
CLOSE_GONE = 4403
CLOSE_RENEW = 4408
CLOSE_LIMIT = 4429

_NO_CURSOR: tuple[str | None, float | None, float | None] = (None, None, None)


class LocalPeer:
    def __init__(self, ws: WebSocket, grant: dict, room: str) -> None:
        self.peer_id = secrets.token_urlsafe(9)
        self.ws = ws
        self.grant = grant
        self.user_id = str(grant["usr"])
        self.user_key = presence.user_key(room, self.user_id)
        self.name = str(grant["name"])[: presence.MAX_NAME_CHARS]
        self.colour = str(grant["colour"])
        self.visibility = grant["vis"] if grant.get("vis") in presence.VISIBILITIES else "unset"
        self.state = _NO_CURSOR
        self.started = time.monotonic()
        self.validated_at = self.started
        self.hello_sent = False
        self.sent_count = 0
        self.shown: set[str] = set()
        self.pending_up: dict[str, dict] = {}
        self.pending_gone: set[str] = set()
        self.pending_count: int | None = None
        self.pending_vis: str | None = None
        self.wake = asyncio.Event()
        self.closing = False
        self.receiver: asyncio.Task | None = None

    @property
    def visible(self) -> bool:
        return self.visibility == "visible"

    def peer(self) -> dict:
        anchor, x, y = self.state
        return {"p": self.peer_id, "u": self.user_key, "n": self.name, "c": self.colour, "a": anchor, "x": x, "y": y}


class Room:
    def __init__(self, key: str, grant: dict) -> None:
        self.key = key
        self.artifact_id = str(grant["art"])
        self.version = int(grant["ver"])
        self.page_id = str(grant.get("pag") or "")
        self.local: dict[str, LocalPeer] = {}
        self.delta_up: dict[str, dict] = {}
        self.delta_gone: set[str] = set()

    def peers(self) -> dict[str, dict]:
        return {pid: peer.peer() for pid, peer in self.local.items() if peer.visible}

    def count(self) -> int:
        return len({peer.user_key for peer in self.local.values() if peer.visible})


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        return None
    return round(number, 4)


def oversized(message: Mapping[str, Any]) -> bool:
    text = message.get("text")
    if isinstance(text, str):
        return len(text) > MAX_FRAME_BYTES or len(text.encode("utf-8")) > MAX_FRAME_BYTES
    data = message.get("bytes")
    return isinstance(data, (bytes, bytearray)) and len(data) > MAX_FRAME_BYTES


def parse_cursor(message: Mapping[str, Any]) -> tuple[str | None, float | None, float | None] | None:
    text = message.get("text")
    if not isinstance(text, str) or oversized(message):
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("t") != "cur":
        return None
    anchor = data.get("a")
    if anchor is None:
        return _NO_CURSOR
    if not isinstance(anchor, str) or not 1 <= len(anchor) <= MAX_ANCHOR_CHARS:
        return None
    x, y = _number(data.get("x")), _number(data.get("y"))
    if x is None or y is None:
        return None
    return anchor, x, y


async def _close(ws: WebSocket, code: int, reason: str) -> None:
    if ws.application_state == WebSocketState.DISCONNECTED:
        return
    try:
        await ws.close(code=code, reason=reason)
    except Exception:
        log.debug("presence socket already closed", exc_info=True)


async def _close_and_stop(peer: LocalPeer, code: int, reason: str) -> None:
    await _close(peer.ws, code, reason)
    if peer.receiver is not None and not peer.receiver.done():
        peer.receiver.cancel()


class PresenceHub:
    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self.rooms: dict[str, Room] = {}
        self.task: asyncio.Task | None = None
        self.recheck_task: asyncio.Task | None = None
        self.unauthenticated = 0
        self.user_locks: dict[str, tuple[asyncio.Lock, int]] = {}

    def local_total(self) -> int:
        return sum(len(room.local) for room in self.rooms.values())

    def admit(self, grant: dict) -> int | None:
        limits = presence.limits()
        if self.local_total() >= limits["max_sockets_per_process"]:
            return CLOSE_LIMIT
        room = self.rooms.get(presence.room_key(grant["art"], int(grant["ver"]), grant.get("pag")))
        if room is not None:
            same_user = sum(1 for peer in room.local.values() if peer.user_id == str(grant["usr"]))
            if same_user >= limits["max_sockets_per_user"] or len(room.local) >= limits["max_sockets_per_room"]:
                return CLOSE_LIMIT
        return None

    def join(self, ws: WebSocket, grant: dict) -> tuple[Room, LocalPeer]:
        key = presence.room_key(grant["art"], int(grant["ver"]), grant.get("pag"))
        room = self.rooms.setdefault(key, Room(key, grant))
        peer = LocalPeer(ws, grant, key)
        room.local[peer.peer_id] = peer
        if self.task is None or self.task.done():
            self.task = self.loop.create_task(self._run(), name="artifact-presence-hub")
        return room, peer

    def hello(self, room: Room, peer: LocalPeer) -> dict:
        listed: list[dict] = []
        for pid, entry in room.peers().items():
            if pid != peer.peer_id and len(listed) < MAX_PEERS_LISTED:
                listed.append(entry)
                peer.shown.add(pid)
        peer.hello_sent = True
        peer.sent_count = room.count()
        return {
            "t": "hello",
            "self": peer.peer_id,
            "visibility": peer.visibility,
            "peers": listed,
            "count": peer.sent_count,
        }

    def leave(self, room: Room, peer: LocalPeer) -> None:
        if room.local.pop(peer.peer_id, None) is None:
            return
        if peer.visible:
            self._gone(room, peer.peer_id)
        if not room.local:
            self.rooms.pop(room.key, None)
        held = self.user_locks.get(peer.user_id)
        if held is not None and held[1] == 0 and not self._has_peers(peer.user_id):
            self.user_locks.pop(peer.user_id, None)

    def _up(self, room: Room, peer: LocalPeer) -> None:
        room.delta_up[peer.peer_id] = peer.peer()
        room.delta_gone.discard(peer.peer_id)

    def _gone(self, room: Room, peer_id: str) -> None:
        room.delta_up.pop(peer_id, None)
        room.delta_gone.add(peer_id)

    def move(self, room: Room, peer: LocalPeer, state: tuple[str | None, float | None, float | None]) -> None:
        if not peer.visible or state == peer.state:
            return
        peer.state = state
        self._up(room, peer)

    def apply_visibility(self, room: Room, peer: LocalPeer, value: str) -> None:
        if value not in presence.VISIBILITIES or value == peer.visibility:
            return
        was = peer.visible
        peer.visibility = value
        if value in presence.SETTABLE_VISIBILITIES:
            peer.pending_vis = value
            peer.wake.set()
        if was and not peer.visible:
            peer.state = _NO_CURSOR
            self._gone(room, peer.peer_id)
        elif peer.visible and not was:
            self._up(room, peer)

    @contextlib.asynccontextmanager
    async def user_lock(self, user_id: str) -> AsyncIterator[None]:
        lock, users = self.user_locks.get(user_id) or (asyncio.Lock(), 0)
        self.user_locks[user_id] = (lock, users + 1)
        try:
            async with lock:
                yield
        finally:
            lock, users = self.user_locks[user_id]
            if users <= 1 and not self._has_peers(user_id):
                self.user_locks.pop(user_id, None)
            else:
                self.user_locks[user_id] = (lock, users - 1)

    def _has_peers(self, user_id: str) -> bool:
        return any(peer.user_id == user_id for room in self.rooms.values() for peer in room.local.values())

    def _apply_to_user(self, user_id: str, value: str) -> None:
        for room in list(self.rooms.values()):
            for peer in list(room.local.values()):
                if peer.user_id == user_id:
                    self.apply_visibility(room, peer, value)

    def refresh_visibility(self, user_id: str) -> asyncio.Task:
        return self.loop.create_task(self._refresh_visibility(user_id))

    async def _refresh_visibility(self, user_id: str) -> None:
        async with self.user_lock(user_id):
            try:
                value = await asyncio.wait_for(
                    asyncio.to_thread(presence.visibility_of, user_id), timeout=RECHECK_TIMEOUT_SECONDS
                )
            except Exception:
                log.warning("live cursors could not re-read a visibility change; hiding until it can", exc_info=True)
                value = "hidden"
            self._apply_to_user(user_id, value)

    def _deliver(self, room: Room) -> None:
        if not room.delta_up and not room.delta_gone:
            return
        up, gone = room.delta_up, room.delta_gone
        room.delta_up, room.delta_gone = {}, set()
        count = room.count()
        everyone: dict[str, dict] | None = None
        for peer in list(room.local.values()):
            if not peer.hello_sent or peer.closing:
                continue
            for pid in gone & peer.shown:
                peer.shown.discard(pid)
                peer.pending_up.pop(pid, None)
                peer.pending_gone.add(pid)
            for pid, entry in up.items():
                if pid != peer.peer_id and (pid in peer.shown or len(peer.shown) < MAX_PEERS_LISTED):
                    peer.shown.add(pid)
                    peer.pending_up[pid] = entry
                    peer.pending_gone.discard(pid)
            if gone and len(peer.shown) < MAX_PEERS_LISTED:
                everyone = room.peers() if everyone is None else everyone
                for pid, entry in everyone.items():
                    if len(peer.shown) >= MAX_PEERS_LISTED:
                        break
                    if pid != peer.peer_id and pid not in peer.shown:
                        peer.shown.add(pid)
                        peer.pending_up[pid] = entry
                        peer.pending_gone.discard(pid)
            if len(peer.pending_up) + len(peer.pending_gone) > MAX_PENDING_CHANGES:
                self.close_peer(peer, CLOSE_BUSY, "behind")
            elif peer.pending_up or peer.pending_gone or count != peer.sent_count:
                peer.pending_count = peer.sent_count = count
                peer.wake.set()

    async def send(self, peer: LocalPeer, frame: dict) -> None:
        await asyncio.wait_for(peer.ws.send_text(json.dumps(frame, separators=(",", ":"))), SEND_TIMEOUT_SECONDS)

    async def sender(self, room: Room, peer: LocalPeer) -> None:
        while True:
            await peer.wake.wait()
            peer.wake.clear()
            if peer.pending_vis is not None:
                value, peer.pending_vis = peer.pending_vis, None
                await self.send(peer, {"t": "vis", "visibility": value})
            if peer.pending_up or peer.pending_gone or peer.pending_count is not None:
                frame = {
                    "t": "delta",
                    "up": list(peer.pending_up.values()),
                    "gone": sorted(peer.pending_gone),
                    "count": room.count() if peer.pending_count is None else peer.pending_count,
                }
                peer.pending_up, peer.pending_gone, peer.pending_count = {}, set(), None
                await self.send(peer, frame)

    def watch_sender(self, peer: LocalPeer, task: asyncio.Task) -> None:
        def _done(finished: asyncio.Task) -> None:
            if not finished.cancelled():
                self.close_peer(peer, CLOSE_BUSY, "sender_stopped")

        task.add_done_callback(_done)

    def close_peer(self, peer: LocalPeer, code: int, reason: str) -> None:
        if not peer.closing:
            peer.closing = True
            self.loop.create_task(_close_and_stop(peer, code, reason))

    def _tick_room(self, room: Room, now: float) -> None:
        self._deliver(room)
        for peer in list(room.local.values()):
            if now - peer.validated_at > VALIDATION_MAX_AGE_SECONDS:
                self.close_peer(peer, CLOSE_GONE, "not_validated")
            elif now - peer.started >= SOCKET_LIFE_SECONDS:
                self.close_peer(peer, CLOSE_RENEW, "renew")

    async def _run(self) -> None:
        last_recheck = time.monotonic()
        while self.rooms:
            await asyncio.sleep(TICK_SECONDS)
            now = time.monotonic()
            for room in list(self.rooms.values()):
                try:
                    self._tick_room(room, now)
                except Exception:
                    log.exception("live cursors tick failed for one room")
            if now - last_recheck >= RECHECK_SECONDS and (self.recheck_task is None or self.recheck_task.done()):
                last_recheck = now
                self.recheck_task = self.loop.create_task(self.recheck())

    async def recheck(self) -> None:
        taken = time.monotonic()
        snapshot = [
            {
                "art": room.artifact_id,
                "ver": room.version,
                "pag": room.page_id,
                "peers": [(pid, peer.grant) for pid, peer in room.local.items()],
            }
            for room in self.rooms.values()
        ]
        if not snapshot:
            return
        try:
            verdicts = await asyncio.wait_for(
                asyncio.to_thread(presence.recheck, snapshot), timeout=RECHECK_TIMEOUT_SECONDS
            )
        except Exception:
            log.warning("live cursors re-check failed; sockets close if it keeps failing", exc_info=True)
            return
        for room in list(self.rooms.values()):
            for pid, peer in list(room.local.items()):
                verdict = verdicts.get(pid)
                if verdict == "close":
                    self.close_peer(peer, CLOSE_GONE, "access_ended")
                elif verdict == "keep":
                    peer.validated_at = max(peer.validated_at, taken)


_HUB: PresenceHub | None = None


def hub() -> PresenceHub:
    global _HUB
    loop = asyncio.get_running_loop()
    if _HUB is None or _HUB.loop is not loop:
        _HUB = PresenceHub(loop)
    return _HUB


def refresh_visibility(user_id: str) -> None:
    found = _HUB
    if found is None:
        return
    try:
        found.loop.call_soon_threadsafe(found.refresh_visibility, str(user_id))
    except RuntimeError:
        return


async def _admit(current: PresenceHub, ws: WebSocket, share_id: str) -> tuple[Room, LocalPeer] | int:
    message = await ws.receive()
    text = message.get("text")
    if message.get("type") == "websocket.disconnect" or not isinstance(text, str) or oversized(message):
        return CLOSE_AUTH
    try:
        data = json.loads(text)
    except ValueError:
        return CLOSE_AUTH
    if not isinstance(data, dict) or data.get("t") != "auth":
        return CLOSE_AUTH
    claims = await asyncio.to_thread(presence.ticket_claims, data.get("ticket"), share_id)
    if claims is None:
        return CLOSE_AUTH
    async with current.user_lock(str(claims["usr"])):
        grant = await asyncio.to_thread(presence.join_grant, claims, share_id)
        if grant is None:
            return CLOSE_AUTH
        refused = current.admit(grant)
        if refused is not None:
            return refused
        return current.join(ws, grant)


async def serve(ws: WebSocket, share_id: str) -> None:
    current = hub()
    if current.unauthenticated >= presence.limits()["max_unauthenticated_sockets"]:
        await ws.close(code=CLOSE_BUSY)
        return
    current.unauthenticated += 1
    try:
        await ws.accept()
        joined = await asyncio.wait_for(_admit(current, ws, share_id), timeout=AUTH_DEADLINE_SECONDS)
    except TimeoutError:
        joined = CLOSE_AUTH
    finally:
        current.unauthenticated -= 1
    if isinstance(joined, int):
        await _close(ws, joined, "auth_failed" if joined == CLOSE_AUTH else "limit")
        return
    room, peer = joined
    sender: asyncio.Task | None = None
    try:
        await current.send(peer, current.hello(room, peer))
        if peer.visible:
            current._up(room, peer)
        sender = asyncio.create_task(current.sender(room, peer))
        current.watch_sender(peer, sender)
        peer.receiver = asyncio.create_task(_receive(current, room, peer))
        try:
            await peer.receiver
        except asyncio.CancelledError:
            if not (peer.closing and peer.receiver.cancelled()):
                raise
    except Exception:
        log.debug("live cursors socket ended", exc_info=True)
    finally:
        if sender is not None:
            sender.cancel()
        if peer.receiver is not None:
            peer.receiver.cancel()
        current.leave(room, peer)


async def _receive(current: PresenceHub, room: Room, peer: LocalPeer) -> None:
    malformed = strikes = window_count = 0
    window_start = time.monotonic()
    while True:
        message = await peer.ws.receive()
        if message.get("type") == "websocket.disconnect":
            return
        if oversized(message):
            peer.closing = True
            await _close(peer.ws, CLOSE_MALFORMED, "oversized")
            return
        now = time.monotonic()
        if now - window_start >= 1.0:
            over = window_count > MAX_FRAMES_PER_SECOND
            strikes = (strikes + 1 if now - window_start < 2.0 else 1) if over else 0
            window_start, window_count = now, 0
            if strikes >= MAX_RATE_STRIKES:
                peer.closing = True
                await _close(peer.ws, CLOSE_LIMIT, "rate")
                return
        window_count += 1
        if window_count > MAX_FRAMES_PER_SECOND:
            continue
        state = parse_cursor(message)
        if state is None:
            malformed += 1
            if malformed >= MAX_MALFORMED_IN_ROW:
                peer.closing = True
                await _close(peer.ws, CLOSE_MALFORMED, "malformed")
                return
            continue
        malformed = 0
        current.move(room, peer, state)


__all__ = ["hub", "parse_cursor", "refresh_visibility", "serve"]
