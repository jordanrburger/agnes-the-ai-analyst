"""The live-cursor rooms of one app process and their fan-out.

Each process owns only its local sockets. Per room and per tick a process with
local changes publishes one batch on the coordination channel of that room;
batches from other origins are merged and never republished. A full roster goes
out every ``LEASE_REFRESH_SECONDS`` and remote peers not refreshed for
``LEASE_EXPIRY_SECONDS`` are dropped. Nothing here touches the database on the
cursor path: the periodic re-check runs in a worker thread.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import secrets
import time
import weakref
from collections.abc import Mapping
from typing import Any

from starlette.websockets import WebSocket, WebSocketState

from app.artifacts import presence

log = logging.getLogger(__name__)

CHANNEL_PREFIX = "artifact-presence:room:"
VISIBILITY_CHANNEL = "artifact-presence:visibility"
TOTAL_KEY_PREFIX = "artifact-presence:total:"

TICK_SECONDS = 1 / 15
LEASE_REFRESH_SECONDS = 10.0
LEASE_EXPIRY_SECONDS = 30.0
RECHECK_SECONDS = 30.0
SOCKET_LIFE_SECONDS = 600.0
AUTH_DEADLINE_SECONDS = 5.0
TOTAL_BUCKET_SECONDS = 10

MAX_FRAME_BYTES = 1024
MAX_FRAMES_PER_SECOND = 40
MAX_MALFORMED_IN_ROW = 3
MAX_PEERS_LISTED = 50
MAX_ANCHOR_CHARS = 256
MAX_REMOTE_BATCH = 2000

CLOSE_MALFORMED = 4400
CLOSE_AUTH = 4401
CLOSE_GONE = 4403
CLOSE_RENEW = 4408
CLOSE_LIMIT = 4429
CLOSE_DRAIN = 4512

_COLOUR = re.compile(r"^#[0-9a-f]{6}$")
_NO_CURSOR: tuple[str | None, float | None, float | None] = (None, None, None)


class LocalPeer:
    def __init__(self, ws: WebSocket, grant: dict, room: str) -> None:
        self.peer_id = secrets.token_urlsafe(9)
        self.ws = ws
        self.grant = grant
        self.user_id = str(grant["usr"])
        self.user_key = presence.user_key(room, self.user_id)
        self.name = str(grant.get("name") or "Reader")[: presence.MAX_NAME_CHARS]
        colour = str(grant.get("colour") or "")
        self.colour = colour if _COLOUR.match(colour) else presence.colour(self.user_id)
        self.visibility = grant.get("vis") if grant.get("vis") in presence.VISIBILITIES else "unset"
        self.state = _NO_CURSOR
        self.started = time.monotonic()
        self.hello_sent = False
        self.sent_count = 0
        self.shown: set[str] = set()
        self.pending_up: dict[str, dict] = {}
        self.pending_gone: set[str] = set()
        self.pending_count: int | None = None
        self.pending_frames: list[dict] = []
        self.wake = asyncio.Event()
        self.closing = False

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
        self.remote: dict[str, tuple[str, dict, float]] = {}
        self.remote_seq: dict[str, int] = {}
        self.dirty_up: dict[str, dict] = {}
        self.dirty_gone: set[str] = set()
        self.delta_up: dict[str, dict] = {}
        self.delta_gone: set[str] = set()
        self.full_due = False
        self.last_lease = time.monotonic()
        self.seq = 0
        self.unsubscribe: Any = None

    def peers(self) -> dict[str, dict]:
        out = {pid: entry[1] for pid, entry in self.remote.items()}
        for pid, peer in self.local.items():
            if peer.visible:
                out[pid] = peer.peer()
        return out

    def count(self) -> int:
        keys = {entry[1].get("u") for entry in self.remote.values()}
        keys.update(peer.user_key for peer in self.local.values() if peer.visible)
        return len(keys)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        return None
    return round(number, 4)


def parse_cursor(message: Mapping[str, Any]) -> tuple[str | None, float | None, float | None] | None:
    text = message.get("text")
    if not isinstance(text, str) or len(text) > MAX_FRAME_BYTES or len(text.encode("utf-8")) > MAX_FRAME_BYTES:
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


def _remote_peer(value: Any) -> dict | None:
    if not isinstance(value, dict):
        return None
    pid, ukey, name, colour, anchor = (value.get(k) for k in ("p", "u", "n", "c", "a"))
    if not isinstance(pid, str) or not 1 <= len(pid) <= 32 or not isinstance(ukey, str) or len(ukey) > 32:
        return None
    if not isinstance(name, str) or len(name) > presence.MAX_NAME_CHARS:
        return None
    if not isinstance(colour, str) or not _COLOUR.match(colour):
        return None
    if anchor is None:
        return {"p": pid, "u": ukey, "n": name, "c": colour, "a": None, "x": None, "y": None}
    if not isinstance(anchor, str) or not 1 <= len(anchor) <= MAX_ANCHOR_CHARS:
        return None
    x, y = _number(value.get("x")), _number(value.get("y"))
    if x is None or y is None:
        return None
    return {"p": pid, "u": ukey, "n": name, "c": colour, "a": anchor, "x": x, "y": y}


async def _close(ws: WebSocket, code: int, reason: str) -> None:
    if ws.application_state == WebSocketState.DISCONNECTED:
        return
    try:
        await ws.close(code=code, reason=reason)
    except Exception:
        log.debug("presence socket already closed", exc_info=True)


class PresenceHub:
    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self.origin = secrets.token_hex(8)
        self.rooms: dict[str, Room] = {}
        self.task: asyncio.Task | None = None
        self.recheck_task: asyncio.Task | None = None
        self.visibility_unsubscribe: Any = None
        self.draining = False
        self.deployment_total = 0
        self.total_bucket = -1

    def local_total(self) -> int:
        return sum(len(room.local) for room in self.rooms.values())

    def _ensure_running(self) -> None:
        if self.visibility_unsubscribe is None:
            self.visibility_unsubscribe = self._subscribe(VISIBILITY_CHANNEL, self._on_visibility)
        if self.task is None or self.task.done():
            self.task = self.loop.create_task(self._run(), name="artifact-presence-hub")

    def _subscribe(self, channel: str, target: Any) -> Any:
        from app.coordination.factory import coordination

        loop = self.loop

        def _handler(raw: str) -> None:
            try:
                loop.call_soon_threadsafe(target, raw)
            except RuntimeError:
                return

        try:
            return coordination().subscribe(channel, _handler)
        except Exception:
            log.warning("live cursors run on this process only: coordination subscribe failed", exc_info=True)
            return None

    def _publish(self, channel: str, payload: dict) -> None:
        from app.coordination.factory import coordination

        try:
            coordination().publish(channel, json.dumps(payload, separators=(",", ":")))
        except Exception:
            log.debug("live cursors publish failed", exc_info=True)

    def admit(self, grant: dict) -> int | None:
        if self.draining:
            return CLOSE_DRAIN
        limits = presence.limits()
        key = presence.room_key(grant["art"], int(grant["ver"]), grant.get("pag"))
        room = self.rooms.get(key)
        if room is not None:
            same_user = sum(1 for peer in room.local.values() if peer.user_id == str(grant["usr"]))
            if same_user >= limits["max_sockets_per_user"] or len(room.local) >= limits["max_sockets_per_room"]:
                return CLOSE_LIMIT
        if max(self.deployment_total, self.local_total()) >= limits["max_sockets_total"]:
            return CLOSE_LIMIT
        return None

    def join(self, ws: WebSocket, grant: dict) -> tuple[Room, LocalPeer]:
        key = presence.room_key(grant["art"], int(grant["ver"]), grant.get("pag"))
        room = self.rooms.get(key)
        if room is None:
            room = Room(key, grant)
            self.rooms[key] = room
            room.unsubscribe = self._subscribe(CHANNEL_PREFIX + key, lambda raw, k=key: self._on_batch(k, raw))
            self._publish(CHANNEL_PREFIX + key, {"origin": self.origin, "sync": True})
        peer = LocalPeer(ws, grant, key)
        room.local[peer.peer_id] = peer
        self._ensure_running()
        return room, peer

    def hello(self, room: Room, peer: LocalPeer) -> dict:
        listed: list[dict] = []
        for pid, entry in room.peers().items():
            if pid == peer.peer_id:
                continue
            if len(listed) >= MAX_PEERS_LISTED:
                break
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
            self._local_gone(room, peer.peer_id)
        if not room.local:
            self._flush(room, full=False)
            if room.unsubscribe is not None:
                try:
                    room.unsubscribe()
                except Exception:
                    log.debug("live cursors unsubscribe failed", exc_info=True)
            self.rooms.pop(room.key, None)

    def _local_up(self, room: Room, peer: LocalPeer) -> None:
        entry = peer.peer()
        room.dirty_up[peer.peer_id] = entry
        room.dirty_gone.discard(peer.peer_id)
        room.delta_up[peer.peer_id] = entry
        room.delta_gone.discard(peer.peer_id)

    def _local_gone(self, room: Room, peer_id: str) -> None:
        room.dirty_up.pop(peer_id, None)
        room.dirty_gone.add(peer_id)
        room.delta_up.pop(peer_id, None)
        room.delta_gone.add(peer_id)

    def move(self, room: Room, peer: LocalPeer, state: tuple[str | None, float | None, float | None]) -> None:
        if not peer.visible or state == peer.state:
            return
        peer.state = state
        self._local_up(room, peer)

    def apply_visibility(self, room: Room, peer: LocalPeer, value: str) -> None:
        if value not in presence.VISIBILITIES or value == peer.visibility:
            return
        was = peer.visible
        peer.visibility = value
        if value in presence.SETTABLE_VISIBILITIES:
            peer.pending_frames.append({"t": "vis", "visibility": value})
            peer.wake.set()
        if was and not peer.visible:
            peer.state = _NO_CURSOR
            self._local_gone(room, peer.peer_id)
        elif peer.visible and not was:
            self._local_up(room, peer)

    def _on_visibility(self, raw: str) -> None:
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        user_id, value = str(data.get("usr") or ""), data.get("vis")
        for room in list(self.rooms.values()):
            for peer in list(room.local.values()):
                if peer.user_id == user_id:
                    self.apply_visibility(room, peer, str(value))

    def _on_batch(self, key: str, raw: str) -> None:
        room = self.rooms.get(key)
        if room is None:
            return
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        origin = data.get("origin")
        if not isinstance(origin, str) or not origin or origin == self.origin:
            return
        if data.get("sync") is True:
            if any(peer.visible for peer in room.local.values()):
                room.full_due = True
            return
        seq = data.get("seq")
        if not isinstance(seq, int) or seq <= room.remote_seq.get(origin, 0):
            return
        room.remote_seq[origin] = seq
        now = time.monotonic()
        raw_up = data.get("up")
        raw_gone = data.get("gone")
        up: list = raw_up if isinstance(raw_up, list) else []
        gone: list = raw_gone if isinstance(raw_gone, list) else []
        listed: set[str] = set()
        for item in up[:MAX_REMOTE_BATCH]:
            entry = _remote_peer(item)
            if entry is None or entry["p"] in room.local:
                continue
            owner = room.remote.get(entry["p"])
            if owner is not None and owner[0] != origin:
                continue
            listed.add(entry["p"])
            room.remote[entry["p"]] = (origin, entry, now)
            room.delta_up[entry["p"]] = entry
            room.delta_gone.discard(entry["p"])
        stale = {pid for pid in gone if isinstance(pid, str)}
        if data.get("full") is True:
            stale |= {pid for pid, entry in room.remote.items() if entry[0] == origin and pid not in listed}
        for pid in stale:
            held = room.remote.get(pid)
            if held is not None and held[0] == origin:
                room.remote.pop(pid)
                room.delta_up.pop(pid, None)
                room.delta_gone.add(pid)

    def _expire(self, room: Room, now: float) -> None:
        for pid, entry in list(room.remote.items()):
            if now - entry[2] > LEASE_EXPIRY_SECONDS:
                room.remote.pop(pid)
                room.delta_up.pop(pid, None)
                room.delta_gone.add(pid)

    def _flush(self, room: Room, *, full: bool) -> None:
        if full:
            up = [peer.peer() for peer in room.local.values() if peer.visible]
            room.last_lease = time.monotonic()
            room.full_due = False
        else:
            up = list(room.dirty_up.values())
        gone = sorted(room.dirty_gone)
        room.dirty_up = {}
        room.dirty_gone = set()
        if not up and not gone:
            return
        room.seq += 1
        self._publish(
            CHANNEL_PREFIX + room.key,
            {"origin": self.origin, "seq": room.seq, "full": full, "up": up, "gone": gone},
        )

    def _deliver(self, room: Room) -> None:
        if not room.delta_up and not room.delta_gone:
            return
        up, gone = room.delta_up, room.delta_gone
        room.delta_up, room.delta_gone = {}, set()
        count = room.count()
        everyone: dict[str, dict] | None = None
        for peer in room.local.values():
            if not peer.hello_sent:
                continue
            for pid in gone:
                if pid in peer.shown:
                    peer.shown.discard(pid)
                    peer.pending_up.pop(pid, None)
                    peer.pending_gone.add(pid)
            for pid, entry in up.items():
                if pid == peer.peer_id:
                    continue
                if pid in peer.shown or len(peer.shown) < MAX_PEERS_LISTED:
                    peer.shown.add(pid)
                    peer.pending_up[pid] = entry
                    peer.pending_gone.discard(pid)
            if gone and len(peer.shown) < MAX_PEERS_LISTED:
                if everyone is None:
                    everyone = room.peers()
                for pid, entry in everyone.items():
                    if len(peer.shown) >= MAX_PEERS_LISTED:
                        break
                    if pid != peer.peer_id and pid not in peer.shown:
                        peer.shown.add(pid)
                        peer.pending_up[pid] = entry
                        peer.pending_gone.discard(pid)
            if peer.pending_up or peer.pending_gone or count != peer.sent_count:
                peer.pending_count = count
                peer.sent_count = count
                peer.wake.set()

    async def sender(self, room: Room, peer: LocalPeer) -> None:
        while True:
            await peer.wake.wait()
            peer.wake.clear()
            frames, peer.pending_frames = peer.pending_frames, []
            for frame in frames:
                await peer.ws.send_text(json.dumps(frame, separators=(",", ":")))
            if peer.pending_up or peer.pending_gone or peer.pending_count is not None:
                frame = {
                    "t": "delta",
                    "up": list(peer.pending_up.values()),
                    "gone": sorted(peer.pending_gone),
                    "count": peer.pending_count if peer.pending_count is not None else room.count(),
                }
                peer.pending_up, peer.pending_gone, peer.pending_count = {}, set(), None
                await peer.ws.send_text(json.dumps(frame, separators=(",", ":")))

    def close_peer(self, peer: LocalPeer, code: int, reason: str) -> None:
        if peer.closing:
            return
        peer.closing = True
        self.loop.create_task(_close(peer.ws, code, reason))

    async def _run(self) -> None:
        last_recheck = time.monotonic()
        try:
            while self.rooms:
                await asyncio.sleep(TICK_SECONDS)
                now = time.monotonic()
                for room in list(self.rooms.values()):
                    self._expire(room, now)
                    self._flush(room, full=room.full_due or now - room.last_lease >= LEASE_REFRESH_SECONDS)
                    self._deliver(room)
                    for peer in list(room.local.values()):
                        if now - peer.started >= SOCKET_LIFE_SECONDS:
                            self.close_peer(peer, CLOSE_RENEW, "renew")
                self._count_deployment()
                if now - last_recheck >= RECHECK_SECONDS and (self.recheck_task is None or self.recheck_task.done()):
                    last_recheck = now
                    self.recheck_task = self.loop.create_task(self.recheck())
        finally:
            if not self.rooms and self.visibility_unsubscribe is not None:
                try:
                    self.visibility_unsubscribe()
                except Exception:
                    log.debug("live cursors unsubscribe failed", exc_info=True)
                self.visibility_unsubscribe = None

    def _count_deployment(self) -> None:
        from app.coordination.factory import coordination

        bucket = int(time.time() // TOTAL_BUCKET_SECONDS)
        if bucket == self.total_bucket:
            return
        self.total_bucket = bucket
        ttl = TOTAL_BUCKET_SECONDS * 3
        try:
            backend = coordination()
            backend.incr(f"{TOTAL_KEY_PREFIX}{bucket}", amount=self.local_total(), ttl_s=ttl)
            self.deployment_total = backend.incr(f"{TOTAL_KEY_PREFIX}{bucket - 1}", amount=0, ttl_s=ttl)
        except Exception:
            log.debug("live cursors deployment count unavailable", exc_info=True)
            self.deployment_total = self.local_total()

    async def recheck(self) -> None:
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
            verdicts = await asyncio.to_thread(presence.recheck, snapshot)
        except Exception:
            log.warning("live cursors re-check failed; keeping sockets until the next one", exc_info=True)
            return
        for room in list(self.rooms.values()):
            for pid, peer in list(room.local.items()):
                verdict = verdicts.get(pid)
                if verdict == "close":
                    self.close_peer(peer, CLOSE_GONE, "access_ended")
                elif verdict is not None:
                    self.apply_visibility(room, peer, verdict)

    async def drain(self) -> None:
        self.draining = True
        for room in list(self.rooms.values()):
            for peer in list(room.local.values()):
                peer.closing = True
                await _close(peer.ws, CLOSE_DRAIN, "draining")


_HUBS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, PresenceHub] = weakref.WeakKeyDictionary()


def hub() -> PresenceHub:
    loop = asyncio.get_running_loop()
    found = _HUBS.get(loop)
    if found is None:
        found = PresenceHub(loop)
        _HUBS[loop] = found
    return found


def announce_visibility(user_id: str, value: str) -> None:
    from app.coordination.factory import coordination

    message = json.dumps({"usr": str(user_id), "vis": value}, separators=(",", ":"))
    try:
        coordination().publish(VISIBILITY_CHANNEL, message)
        return
    except Exception:
        log.debug("live cursors visibility publish failed; applying on this process", exc_info=True)
    for found in list(_HUBS.values()):
        try:
            found.loop.call_soon_threadsafe(found._on_visibility, message)
        except RuntimeError:
            continue


async def drain_all() -> None:
    for found in list(_HUBS.values()):
        if found.loop is asyncio.get_running_loop():
            await found.drain()


async def serve(ws: WebSocket, share_id: str) -> None:
    await ws.accept()
    try:
        message = await asyncio.wait_for(ws.receive(), timeout=AUTH_DEADLINE_SECONDS)
    except TimeoutError:
        await _close(ws, CLOSE_AUTH, "auth_timeout")
        return
    if message.get("type") == "websocket.disconnect":
        return
    ticket = None
    text = message.get("text")
    if isinstance(text, str) and len(text) <= MAX_FRAME_BYTES:
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if isinstance(data, dict) and data.get("t") == "auth":
            ticket = data.get("ticket")
    grant = await asyncio.to_thread(presence.consume_ticket, ticket) if ticket is not None else None
    if grant is None or str(grant.get("shr") or "") != share_id:
        await _close(ws, CLOSE_AUTH, "auth_failed")
        return
    if not presence.switch_on():
        await _close(ws, CLOSE_GONE, "off")
        return
    current = hub()
    refused = current.admit(grant)
    if refused is not None:
        await _close(ws, refused, "draining" if refused == CLOSE_DRAIN else "limit")
        return
    room, peer = current.join(ws, grant)
    sender: asyncio.Task | None = None
    try:
        await ws.send_text(json.dumps(current.hello(room, peer), separators=(",", ":")))
        if peer.visible:
            current._local_up(room, peer)
        sender = asyncio.create_task(current.sender(room, peer))
        await _receive(current, room, peer)
    except Exception:
        log.debug("live cursors socket ended", exc_info=True)
    finally:
        if sender is not None:
            sender.cancel()
        current.leave(room, peer)


async def _receive(current: PresenceHub, room: Room, peer: LocalPeer) -> None:
    malformed = 0
    window_start = time.monotonic()
    window_count = 0
    while True:
        message = await peer.ws.receive()
        if message.get("type") == "websocket.disconnect":
            return
        now = time.monotonic()
        if now - window_start >= 1.0:
            window_start, window_count = now, 0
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


__all__ = ["announce_visibility", "drain_all", "hub", "parse_cursor", "serve"]
