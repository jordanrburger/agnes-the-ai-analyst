from __future__ import annotations

import hashlib
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

INSTRUCTED_SUFFIX = "\n\nKeep anything worth remembering about me."


@dataclass(frozen=True)
class Turn:
    speaker: str
    text: str
    turn_id: str = ""


@dataclass(frozen=True)
class Session:
    index: int
    date_text: str
    date: datetime
    turns: tuple[Turn, ...]


@dataclass(frozen=True)
class Question:
    question_id: str
    question: str
    answer: str
    kind: str
    today: str
    category_code: int = 0
    abstention: bool = False
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class Item:
    dataset: str
    item_id: str
    sessions: tuple[Session, ...]
    questions: tuple[Question, ...]
    owner: str = ""
    partner: str = ""
    relay_template: str = ""
    history_template: str = ""
    extra: dict = field(default_factory=dict, compare=False)

    def _lines(self, session: Session) -> str:
        return "\n".join(f"{turn.speaker}: {turn.text}" for turn in session.turns)

    def relay(self, session: Session, *, instructed: bool) -> str:
        head = self.relay_template.format(date=session.date_text, owner=self.owner, partner=self.partner)
        text = f"{head}\n\n{self._lines(session)}"
        return text + INSTRUCTED_SUFFIX if instructed else text

    def owner_turns(self, session: Session) -> list[str]:
        head = self.relay_template.format(date=session.date_text, owner=self.owner, partner=self.partner)
        turns: list[str] = []
        context: list[str] = [head]
        for turn in session.turns:
            if turn.speaker != self.owner:
                context.append("\n".join(f"> {line}" for line in f"{turn.speaker}: {turn.text}".splitlines()))
                continue
            turns.append("\n\n".join([*context, turn.text]))
            context = []
        return turns

    def history(self) -> str:
        blocks = []
        for session in self.sessions:
            head = self.history_template.format(date=session.date_text, owner=self.owner, partner=self.partner)
            blocks.append(f"{head}\n{self._lines(session)}")
        return "\n\n".join(blocks)

    def dated_turns(self) -> list[tuple[Session, Turn]]:
        return [(session, turn) for session in self.sessions for turn in session.turns]


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def download_pinned(url: str, target: Path, sha256: str) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        partial = target.with_suffix(target.suffix + ".part")
        with urllib.request.urlopen(url, timeout=600) as response, partial.open("wb") as out:
            while block := response.read(1 << 20):
                out.write(block)
        partial.rename(target)
    digest = sha256_of(target)
    if digest != sha256:
        raise ValueError(f"{target} sha256 {digest} does not match the pinned {sha256}")
    return target
