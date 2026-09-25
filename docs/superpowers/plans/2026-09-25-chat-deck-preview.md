# Chat Deck Preview — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When an agent writes a PowerPoint deck in a chat session, the user sees the real slides — rendered images, not extracted text — in a side pane beside the conversation, and can page through them, download the deck, or fall back to the slide text.

**Architecture:** Two independent halves joined by one typed endpoint.
The **backend** renders a `.pptx` to PDF with the LibreOffice already in the
image (`src/ingest/convert.py`), rasterises each page to PNG with `pypdfium2`,
and caches the result on local disk, keyed by a hash of the file's bytes. Two
new routes sit beside the existing chat file routes: a typed JSON manifest and
the per-slide images. The **frontend** is a React *widget island*. This is a
second entry in the one Vite build, mounted into the still-Jinja chat page.
`chat.js` talks to it only through DOM events. The chat page itself is **not**
migrated. It stays Phase 5 of the roadmap and gets its own plan. When it does
flip, the island's component is imported by the React chat page and the entry
and events are deleted.

**Tech Stack:**
- Backend: FastAPI + Pydantic, LibreOffice `soffice` (headless), `pypdfium2` (the `extraction` extra), Pillow.
- Frontend: React 19 + TypeScript, TanStack Query, `openapi-fetch` over the generated `web/src/api/schema.d.ts`.
- Tests: Vitest (jsdom) and pytest.

**Spec:** `docs/superpowers/specs/2026-09-23-web-frontend-contracts-and-react-design.md`.
It is amended by Task 1 (ADR-FE-7, widget islands). Read §6, §7, §7.2 and §9
before the frontend tasks.

**Companion documents:**
- `docs/superpowers/plans/2026-09-23-frontend-spa-shell-and-pilot.md` (Plan C). It covers how the one Vite build is served and where `web/src/api/client.ts` came from.
- `.claude/skills/agnes-conventions/references/security.md`. The deck bytes are untrusted input.

## Why this shape

Rendering the slides server-side, not the chat rewrite, is what makes the preview look like the deck:

- **Today the preview is text only.** `src/office_preview.py::pptx_slides` feeds the `file_preview.js` modal, and the modal itself says it shows "slide text only — not the rendered layout".
- **Rendering is frontend-independent.** It is the first half and would be the same under any head.
- **The pane is React because it is entirely new UI.** There is no legacy markup to mirror, and a vanilla-JS pane would be one more feature on the Jinja head that the Phase 5 rewrite has to port.
- **The pane uses the design-system tokens and the one build.** At the chat flip its component moves into the React page unchanged.
- **Rewriting chat to host it is out of proportion.** `chat.js` is ~12 800 lines over a WebSocket, its transport is still an open question in the spec, and ADR-FE-5 forbids a feature from pulling a migration forward.

Out of scope:
- Previews for `.docx`, `.xlsx` and `.key`. The renderer is written so a second format is a new suffix, not a new module.
- Previews in the Library. The Library can reuse both the endpoint shape and the island later.
- The rest of the chat rewrite.
- The desktop client.

## Global Constraints

**Rules from the project:**
- **Vendor-agnostic:** no customer names, hosts or brands in code, comments, docs, commits or PR text. Use `example.com`.
- **Changelog:** add one `changelog.d/chat-deck-preview.md` fragment. Never edit `CHANGELOG.md`.
- **Frontend rules:**
  - No new file under `app/web/static/css/` or `app/web/static/js/`. The spec's §7.2 says "No new legacy contract". Edits to the existing `chat.js`/`chat.css` are allowed and are kept to the host contract in Task 7.
  - One Vite build, one manifest. The island is a second `input` of the same build, never a second build (spec §3).
- **Typed endpoints:**
  - Every new JSON route declares `response_model` from its first commit (ADR-FE-5, §7.2).
  - The binary slide route declares an `image/png` response class, so `scripts/list_untyped_api_routes.py` does not count it.
- **Audit posture:** every new route gets a `READ_POSTURE` entry in `src/audit_posture.py`, or `tests/test_audit_read_posture.py` fails.
- **Untrusted input:** the deck is agent-written.
  - Input is capped at `_PREVIEW_MAX_BYTES` (25 MiB) and output at `MAX_SLIDES = 60` slides.
  - LibreOffice keeps its existing 120 s timeout and per-process lock.
  - Filenames are never interpolated into markup. React escapes them, and `chat.js` uses `textContent`.
- **Tests:**
  - Activate the venv first (`source .venv/bin/activate`).
  - Run the named test files, then `--lane impacted`, then `--lane fast` once before the push.
  - `web/`: `pnpm --dir web check` (lint, typecheck, test).

**Numbers used throughout:**

| Name | Value |
|---|---|
| Max slides rendered | 60 |
| Longest rendered edge | 1600 px |
| Max render scale | 2.0 |
| Cache location | `${DATA_DIR}/cache/deck-preview/` |
| Decks kept in the cache | 200 |
| Refs kept for | 30 days |
| Poll interval while rendering | 1500 ms |
| Mount selector | `[data-agnes-island="deck-preview"]` |
| Open event | `agnes:deck-preview-open` |
| Close event | `agnes:deck-preview-close` |
| Side-panel tenant name | `"deck-preview"` |

---

### Task 1: ADR-FE-7 — widget islands (spec amendment)

**Files:**
- Modify: `docs/superpowers/specs/2026-09-23-web-frontend-contracts-and-react-design.md`
  - §4, after the ADR-FE-5 block at lines 131–142.
  - Line 29 and line 103, the chat.js size.
  - §7.2, one new row.

**Interfaces:**
- Produces: the rule that Tasks 5–8 implement. Its names are the island entry path `src/islands/<name>/main.tsx`, the mount attribute `data-agnes-island="<name>"`, and the allowlist `app/web/spa.py::ISLAND_ENTRIES`.

- [ ] **Step 1: Add the ADR after ADR-FE-5.**

  Numbering: `#2898` adds ADR-FE-6 (page archetypes). If `#2898` has not landed when this task runs, keep the number 7 anyway so the two do not collide.

  ```markdown
  **ADR-FE-7 — A self-contained new widget may be a React island inside a
  page that is still Jinja.**
  ADR-FE-5 keeps a change to an unmigrated page in Jinja. The exception is a
  widget whose whole UI is new — nothing on the legacy page to mirror — and
  that the page's own migration would otherwise have to port from vanilla JS.
  Such a widget is built once, in React, as an *island*, under five rules:
  (1) it is another `input` of the one Vite build and is listed in
  `app/web/spa.py::ISLAND_ENTRIES` — an entry not listed there cannot be
  emitted; (2) the host page talks to it through documented DOM events only,
  never through globals or shared module state; (3) it mounts into an element
  carrying `data-agnes-island="<name>"`, `data-agnes-spa-portal` and the
  `tailwindcss-preflight` class, which is what scopes the design-system and
  brand tokens to it; (4) the host page works without it — a missing bundle
  emits nothing, and the host falls back to its existing behaviour when the
  mount never reports `data-ready`; (5) when the host page flips, the React
  page imports the island's component directly and the entry, the events and
  the `ISLAND_ENTRIES` row are deleted in that flip. An island is not a mirror
  (ADR-FE-4): it has no legacy twin to register.
  ```

- [ ] **Step 2: Add a §7.2 table row** after the "A feature that needs a page migrated first" row.

  ```markdown
  | A new, self-contained widget on a page still on Jinja | a React island (ADR-FE-7): second Vite `input`, `ISLAND_ENTRIES` row, DOM-event contract, working fallback |
  ```

- [ ] **Step 3: Correct the chat size.**
  - Line 29: replace `chat.js, ~4 600 lines over a WebSocket` with `chat.js, ~12 800 lines over a WebSocket`.
  - Line 103: replace `4 600 lines of client state` with `12 800 lines of client state`.

- [ ] **Step 4: Verify and commit.**

  Run: `python scripts/verify_syncmap.py && python -m pytest tests/test_changelog_integrity.py -q`
  Expected: clean, passes.

  ```bash
  git add docs/superpowers/specs/2026-09-23-web-frontend-contracts-and-react-design.md
  git commit -m "docs(frontend): ADR-FE-7 widget islands; correct the chat.js size"
  ```

---

### Task 2: A public LibreOffice → PDF entry point

**Files:**
- Modify: `src/ingest/convert.py`
  - The ENGINE constants, around lines 299–336.
  - The new function goes directly below `_run_libreoffice_convert` (line 997).
- Test: `tests/test_convert_office_to_pdf.py` (new)

**Interfaces:**
- Consumes: `_run_libreoffice_convert(path: Path, filename: str, target_format: str, *, engine: str) -> Path` (convert.py:997). It raises `ConversionError` and `MissingConversionDependency`. On success the caller owns the `result.parent` temp dir.
- Produces: `ENGINE_DECK_PREVIEW = "libreoffice_deck_preview"` and `convert_office_to_pdf(path: Path, filename: str) -> Path`.

- [ ] **Step 1: Write the failing test.**

  ```python
  # tests/test_convert_office_to_pdf.py
  from pathlib import Path

  import pytest

  from src.ingest import convert


  def test_convert_office_to_pdf_delegates_with_its_own_engine(monkeypatch, tmp_path: Path) -> None:
      seen = {}

      def fake(path, filename, target_format, *, engine):
          seen.update(path=path, filename=filename, target=target_format, engine=engine)
          out = tmp_path / "out" / "deck.pdf"
          out.parent.mkdir()
          out.write_bytes(b"%PDF-1.7")
          return out

      monkeypatch.setattr(convert, "_run_libreoffice_convert", fake)
      src = tmp_path / "deck.pptx"
      src.write_bytes(b"PK")

      result = convert.convert_office_to_pdf(src, "deck.pptx")

      assert result.read_bytes() == b"%PDF-1.7"
      assert seen == {
          "path": src,
          "filename": "deck.pptx",
          "target": "pdf",
          "engine": convert.ENGINE_DECK_PREVIEW,
      }


  def test_convert_office_to_pdf_propagates_missing_libreoffice(monkeypatch, tmp_path: Path) -> None:
      def missing(path, filename, target_format, *, engine):
          raise convert.MissingConversionDependency(filename, "libreoffice", engine=engine)

      monkeypatch.setattr(convert, "_run_libreoffice_convert", missing)
      with pytest.raises(convert.MissingConversionDependency):
          convert.convert_office_to_pdf(tmp_path / "deck.pptx", "deck.pptx")
  ```

- [ ] **Step 2: Run it to confirm it fails.**

  Run: `python -m pytest tests/test_convert_office_to_pdf.py -q`
  Expected: FAIL, `AttributeError: ... has no attribute 'convert_office_to_pdf'`.

- [ ] **Step 3: Implement.**

  Add the constant after `ENGINE_PDF_FALLBACK`. Then check whether engines are enumerated anywhere, for example a closed set that a telemetry test walks:

  ```bash
  grep -rn "ENGINE_PDF_FALLBACK" src app tests
  ```

  If a closed set turns up, add `ENGINE_DECK_PREVIEW` to it in this same step.

  ```python
  # Rendering an Office document for a visual preview (chat deck pane), not
  # for text extraction — kept distinct so conversion telemetry can tell the
  # two workloads apart.
  ENGINE_DECK_PREVIEW = "libreoffice_deck_preview"
  ```

  Below `_run_libreoffice_convert`:

  ```python
  def convert_office_to_pdf(path: Path, filename: str) -> Path:
      """Convert one Office document to PDF with this process's LibreOffice.

      The public face of ``_run_libreoffice_convert`` for callers that want the
      rendered document rather than its text. Same guarantees: one conversion
      at a time per process, a private profile, ``LIBREOFFICE_TIMEOUT_SECONDS``.
      The returned PDF lives in a fresh temp directory the CALLER must remove
      (``shutil.rmtree(result.parent)``).
      """
      return _run_libreoffice_convert(path, filename, "pdf", engine=ENGINE_DECK_PREVIEW)
  ```

- [ ] **Step 4: Run it to confirm it passes.**

  Run: `python -m pytest tests/test_convert_office_to_pdf.py -q`
  Expected: 2 passed.

- [ ] **Step 5: Commit.**

  ```bash
  git add src/ingest/convert.py tests/test_convert_office_to_pdf.py
  git commit -m "feat(convert): public convert_office_to_pdf for visual previews"
  ```

---

### Task 3: The deck renderer and its disk cache

**Files:**
- Create: `src/deck_preview.py`
- Test: `tests/test_deck_preview.py`

**Interfaces:**
- Consumes: `src.ingest.convert.convert_office_to_pdf` (Task 2), `ConversionError`, `MissingConversionDependency`, and `src.db._get_data_dir()`.
- Produces:

  ```python
  MAX_SLIDES: int = 60
  KEY_RE: re.Pattern[str]          # ^[0-9a-f]{64}$
  RenderStatus = Literal["ready", "failed"]

  @dataclass(frozen=True)
  class RenderedSlide:
      index: int
      width: int
      height: int

  @dataclass(frozen=True)
  class DeckRender:
      key: str
      status: RenderStatus
      slides: tuple[RenderedSlide, ...] = ()
      slide_total: int = 0
      truncated: bool = False
      error_class: str | None = None

  def deck_key(data: bytes) -> str
  def cache_root() -> Path
  def load_render(key: str) -> DeckRender | None
  def slide_path(key: str, n: int) -> Path | None
  def render_deck(data: bytes, filename: str, *, to_pdf: Callable[[Path, str], Path] | None = None) -> DeckRender
  def write_ref(email: str, chat_id: str, path: str, key: str) -> None
  def read_ref(email: str, chat_id: str, path: str) -> str | None
  ```

- [ ] **Step 1: Write the failing tests.**

  The tests never need LibreOffice. `to_pdf` is injected, and the PDF is built with `pypdfium2` itself.

  ```python
  # tests/test_deck_preview.py
  import io
  from pathlib import Path

  import pytest

  from src import deck_preview
  from src.ingest.convert import ConversionError, MissingConversionDependency


  def _pdf_bytes(pages: int, size=(960, 540)) -> bytes:
      import pypdfium2 as pdfium

      pdf = pdfium.PdfDocument.new()
      for _ in range(pages):
          pdf.new_page(*size)
      buf = io.BytesIO()
      pdf.save(buf)
      return buf.getvalue()


  def _fake_to_pdf(pages: int, calls: list | None = None):
      def to_pdf(src: Path, filename: str) -> Path:
          if calls is not None:
              calls.append(filename)
          out = src.parent / "converted" / "deck.pdf"
          out.parent.mkdir()
          out.write_bytes(_pdf_bytes(pages))
          return out

      return to_pdf


  @pytest.fixture(autouse=True)
  def _data_dir(tmp_path, monkeypatch):
      monkeypatch.setenv("DATA_DIR", str(tmp_path))


  def test_renders_every_page_to_a_png_and_caches_it() -> None:
      calls: list = []
      result = deck_preview.render_deck(b"deck-v1", "q3.pptx", to_pdf=_fake_to_pdf(3, calls))

      assert result.status == "ready"
      assert [s.index for s in result.slides] == [1, 2, 3]
      assert result.slide_total == 3 and result.truncated is False
      assert max(result.slides[0].width, result.slides[0].height) <= 1600
      png = deck_preview.slide_path(result.key, 1)
      assert png is not None and png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

      again = deck_preview.render_deck(b"deck-v1", "q3.pptx", to_pdf=_fake_to_pdf(3, calls))
      assert again == result
      assert calls == ["q3.pptx"]  # second call served from the cache


  def test_caps_the_slide_count_and_says_so() -> None:
      result = deck_preview.render_deck(b"long", "long.pptx", to_pdf=_fake_to_pdf(deck_preview.MAX_SLIDES + 5))
      assert len(result.slides) == deck_preview.MAX_SLIDES
      assert result.slide_total == deck_preview.MAX_SLIDES + 5
      assert result.truncated is True
      assert deck_preview.slide_path(result.key, deck_preview.MAX_SLIDES + 1) is None


  def test_a_conversion_failure_is_cached_as_failed() -> None:
      def broken(src: Path, filename: str) -> Path:
          raise ConversionError(filename, "libreoffice exited with status 1", error_class="libreoffice_no_output")

      result = deck_preview.render_deck(b"bad", "bad.pptx", to_pdf=broken)
      assert result.status == "failed" and result.error_class == "libreoffice_no_output"
      assert deck_preview.load_render(result.key) == result


  def test_missing_libreoffice_is_not_cached() -> None:
      def missing(src: Path, filename: str) -> Path:
          raise MissingConversionDependency(filename, "libreoffice")

      result = deck_preview.render_deck(b"x", "x.pptx", to_pdf=missing)
      assert result.status == "failed" and result.error_class == "missing_dependency"
      assert deck_preview.load_render(result.key) is None


  def test_slide_path_rejects_a_key_that_is_not_a_hash() -> None:
      assert deck_preview.slide_path("../../etc", 1) is None
      assert deck_preview.load_render("../../etc") is None


  def test_refs_bind_a_key_to_one_user_chat_and_path() -> None:
      deck_preview.write_ref("a@example.com", "chat_1", "outputs/q3.pptx", "a" * 64)
      assert deck_preview.read_ref("a@example.com", "chat_1", "outputs/q3.pptx") == "a" * 64
      assert deck_preview.read_ref("b@example.com", "chat_1", "outputs/q3.pptx") is None
      assert deck_preview.read_ref("a@example.com", "chat_2", "outputs/q3.pptx") is None


  def test_prune_keeps_the_newest_decks(monkeypatch) -> None:
      monkeypatch.setattr(deck_preview, "MAX_CACHED_DECKS", 2)
      keys = [deck_preview.render_deck(bytes([i]), "d.pptx", to_pdf=_fake_to_pdf(1)).key for i in range(3)]
      assert deck_preview.load_render(keys[0]) is None
      assert deck_preview.load_render(keys[2]) is not None
  ```

- [ ] **Step 2: Run them to confirm they fail.**

  Run: `python -m pytest tests/test_deck_preview.py -q`
  Expected: FAIL, `ModuleNotFoundError: No module named 'src.deck_preview'`.

- [ ] **Step 3: Implement `src/deck_preview.py`.**

  ```python
  """Render an Office deck into per-slide PNGs, cached on local disk.

  pptx → PDF with the process's LibreOffice (``convert_office_to_pdf``), then
  each PDF page → PNG with pypdfium2. The cache is content-addressed — the key
  is the SHA-256 of the deck's bytes — so a re-written deck is a new key and a
  stale render can never be served for it.

  Why local disk, not the object store: ``object_store()`` is ``None`` on any
  instance without S3 configured, and a preview must work there too. The
  layout mirrors ``src/images/variants.py``: atomic publish via a ``.part``
  directory renamed into place, and count-bounded eviction.

  A render is published whole or not at all; a reader never sees half a deck.
  The ``refs/`` files bind a key to one (user, chat, path) so the slide route
  can refuse a key that the caller never resolved through a file they own.
  """

  from __future__ import annotations

  import hashlib
  import json
  import logging
  import os
  import re
  import shutil
  import tempfile
  import threading
  import time
  from collections.abc import Callable
  from dataclasses import asdict, dataclass
  from pathlib import Path
  from typing import Literal

  from src.db import _get_data_dir
  from src.ingest.convert import ConversionError, MissingConversionDependency, convert_office_to_pdf

  log = logging.getLogger(__name__)

  CACHE_SUBDIR = "cache/deck-preview"
  MANIFEST = "manifest.json"
  MAX_SLIDES = 60
  MAX_EDGE_PX = 1600
  MAX_RENDER_SCALE = 2.0
  MAX_CACHED_DECKS = 200
  REF_TTL_SECONDS = 30 * 24 * 3600
  KEY_RE = re.compile(r"^[0-9a-f]{64}$")

  RenderStatus = Literal["ready", "failed"]


  @dataclass(frozen=True)
  class RenderedSlide:
      index: int
      width: int
      height: int


  @dataclass(frozen=True)
  class DeckRender:
      key: str
      status: RenderStatus
      slides: tuple[RenderedSlide, ...] = ()
      slide_total: int = 0
      truncated: bool = False
      error_class: str | None = None


  def deck_key(data: bytes) -> str:
      return hashlib.sha256(data).hexdigest()


  def cache_root() -> Path:
      return Path(_get_data_dir()) / CACHE_SUBDIR


  def _slide_name(n: int) -> str:
      return f"slide-{n:03d}.png"


  def load_render(key: str) -> DeckRender | None:
      if not KEY_RE.fullmatch(key):
          return None
      folder = cache_root() / key
      try:
          raw = json.loads((folder / MANIFEST).read_text())
          os.utime(folder)  # LRU touch: eviction keeps what is being read
      except (OSError, ValueError):
          return None
      return DeckRender(
          key=key,
          status=raw["status"],
          slides=tuple(RenderedSlide(**s) for s in raw.get("slides", [])),
          slide_total=int(raw.get("slide_total", 0)),
          truncated=bool(raw.get("truncated", False)),
          error_class=raw.get("error_class"),
      )


  def slide_path(key: str, n: int) -> Path | None:
      if not KEY_RE.fullmatch(key) or not 1 <= n <= MAX_SLIDES:
          return None
      path = cache_root() / key / _slide_name(n)
      return path if path.is_file() else None


  def _pdf_to_pngs(pdf_path: Path, out_dir: Path) -> tuple[list[RenderedSlide], int]:
      import pypdfium2 as pdfium  # the `extraction` extra; not thread-safe, so one thread per render

      pdf = pdfium.PdfDocument(str(pdf_path))
      try:
          total = len(pdf)
          slides: list[RenderedSlide] = []
          for i in range(min(total, MAX_SLIDES)):
              page = pdf[i]
              try:
                  w_pt, h_pt = page.get_size()
                  scale = min(MAX_RENDER_SCALE, MAX_EDGE_PX / max(w_pt, h_pt, 1.0))
                  image = page.render(scale=scale).to_pil()
                  image.save(out_dir / _slide_name(i + 1), format="PNG", optimize=True)
                  slides.append(RenderedSlide(index=i + 1, width=image.width, height=image.height))
              finally:
                  page.close()
          return slides, total
      finally:
          pdf.close()


  def _publish(root: Path, staging: Path, result: DeckRender) -> None:
      (staging / MANIFEST).write_text(json.dumps(asdict(result)))
      try:
          os.replace(staging, root / result.key)
      except OSError:
          # Another process published the same key first; theirs is identical.
          shutil.rmtree(staging, ignore_errors=True)
      _prune(root)


  def _prune(root: Path) -> None:
      decks = [p for p in root.iterdir() if p.is_dir() and KEY_RE.fullmatch(p.name)]
      if len(decks) > MAX_CACHED_DECKS:
          decks.sort(key=lambda p: p.stat().st_mtime)
          for stale in decks[: len(decks) - MAX_CACHED_DECKS]:
              shutil.rmtree(stale, ignore_errors=True)
      refs = root / "refs"
      if refs.is_dir():
          cutoff = time.time() - REF_TTL_SECONDS
          for ref in refs.iterdir():
              try:
                  if ref.stat().st_mtime < cutoff:
                      ref.unlink()
              except OSError:
                  pass


  def render_deck(
      data: bytes, filename: str, *, to_pdf: Callable[[Path, str], Path] | None = None
  ) -> DeckRender:
      """Render ``data`` (a .pptx) or return the cached render. Blocking — call it off the event loop."""
      key = deck_key(data)
      cached = load_render(key)
      if cached is not None:
          return cached
      convert = to_pdf or convert_office_to_pdf
      root = cache_root()
      root.mkdir(parents=True, exist_ok=True)
      staging = root / f"{key}.{os.getpid()}-{threading.get_ident()}.part"
      shutil.rmtree(staging, ignore_errors=True)
      staging.mkdir()
      work = Path(tempfile.mkdtemp(prefix="agnes-deck-"))
      pdf_path: Path | None = None
      try:
          src = work / "input.pptx"
          src.write_bytes(data)
          try:
              pdf_path = convert(src, filename)
              slides, total = _pdf_to_pngs(pdf_path, staging)
              result = DeckRender(
                  key=key,
                  status="ready",
                  slides=tuple(slides),
                  slide_total=total,
                  truncated=total > len(slides),
              )
          except MissingConversionDependency:
              # An environment problem, not a property of the deck: never cache it.
              return DeckRender(key=key, status="failed", error_class="missing_dependency")
          except ConversionError as exc:
              result = DeckRender(key=key, status="failed", error_class=exc.error_class or "conversion_failed")
          except Exception:  # pypdfium2 raises its own PdfiumError; a bad PDF is a property of the deck
              log.warning("deck preview: rasterising %s failed", filename, exc_info=True)
              result = DeckRender(key=key, status="failed", error_class="render_failed")
          _publish(root, staging, result)
          return load_render(key) or result
      finally:
          shutil.rmtree(work, ignore_errors=True)
          if pdf_path is not None:
              shutil.rmtree(pdf_path.parent, ignore_errors=True)
          shutil.rmtree(staging, ignore_errors=True)


  def _ref_path(email: str, chat_id: str, path: str) -> Path:
      name = hashlib.sha256(f"{email}\0{chat_id}\0{path}".encode()).hexdigest()
      return cache_root() / "refs" / name


  def write_ref(email: str, chat_id: str, path: str, key: str) -> None:
      target = _ref_path(email, chat_id, path)
      target.parent.mkdir(parents=True, exist_ok=True)
      tmp = target.with_name(f"{target.name}.{os.getpid()}-{threading.get_ident()}.part")
      tmp.write_text(key)
      os.replace(tmp, target)


  def read_ref(email: str, chat_id: str, path: str) -> str | None:
      try:
          key = _ref_path(email, chat_id, path).read_text().strip()
      except OSError:
          return None
      return key if KEY_RE.fullmatch(key) else None
  ```

- [ ] **Step 4: Run the tests to confirm they pass.**

  Run: `python -m pytest tests/test_deck_preview.py tests/test_convert_office_to_pdf.py -q`
  Expected: all pass.

- [ ] **Step 5: Add a real-LibreOffice smoke test.** It is skipped where `soffice` is absent.

  ```python
  # append to tests/test_deck_preview.py
  import shutil as _shutil


  @pytest.mark.skipif(_shutil.which("soffice") is None, reason="LibreOffice not installed")
  def test_a_real_pptx_renders_with_libreoffice() -> None:
      from tests.test_chat_session_files import _pptx_bytes

      result = deck_preview.render_deck(_pptx_bytes(("Hello", ["world"]), ("Second", [])), "real.pptx")
      assert result.status == "ready"
      assert result.slide_total == 2
  ```

  Run: `python -m pytest tests/test_deck_preview.py -q`
  Expected: passes, with the last test run or skipped depending on the host.

- [ ] **Step 6: Commit.**

  ```bash
  git add src/deck_preview.py tests/test_deck_preview.py
  git commit -m "feat(chat): render decks to cached per-slide PNGs"
  ```

---

### Task 4: The deck routes, and the newest saved copy

**Files:**
- Modify: `app/api/chat_session_files.py`
  - `_harvested_row_for_path` at :668.
  - New models go after `SessionFilePreview` at :418.
  - New routes go after `raw_session_file` at :1176.
- Modify: `src/audit_posture.py`, `READ_POSTURE`, next to the chat file lines at :1312–1321.
- Modify: `tests/snapshots/openapi.json`. Regenerate it, never edit it by hand.
- Test: `tests/test_chat_deck_preview_routes.py` (new) and one new test in `tests/test_chat_artifact_harvest.py`.

**Interfaces:**
- Consumes:
  - From Task 3: `src.deck_preview`.
  - Existing helpers in this module:
    - `_owned_session_or_404(request, chat_id, user) -> dict`
    - `_validate_rel_path(raw) -> str`
    - `_preview_ext(name) -> str`
    - `_chat_config(request)`
    - `_preview_bytes(user, chat_id, rel, cfg) -> bytes | None`, which raises `_TooLargeToPreview`
    - `_inline_headers(filename) -> dict`
    - `require_chat_access`
- Produces:
  - `GET /api/chat/sessions/{chat_id}/files/deck?path=&key=`, which returns `DeckPreviewResponse`.
  - `GET /api/chat/sessions/{chat_id}/files/deck/slide?path=&key=&n=`, which returns `image/png`.
  - Pydantic models:

    ```python
    class DeckSlide(BaseModel):
        index: int
        width: int
        height: int
        image_url: str

    class DeckPreviewResponse(BaseModel):
        status: Literal["rendering", "ready", "failed", "too_large"]
        path: str
        name: str
        key: str | None = None
        slides: list[DeckSlide] = []
        slide_total: int = 0
        truncated: bool = False
        reason: str | None = None
        retry_after_ms: int | None = None
    ```

**Decision: in-process render, not a worker job.**
- The bytes are resolved by the API (host session dir, engine transport or saved copy), and the render is a pure function of those bytes.
- A worker kind would have to re-resolve the file in another process and would need an owner-scoped job-status route. `GET /api/jobs/{id}` is admin-only.
- So v1 renders on a thread in the API process. The per-process `_LIBREOFFICE_LOCK` serialises the renders and the 120 s timeout bounds them.
- If `soffice` memory shows up against the API's limit (`AGNES_APP_MEM_LIMIT`, default 4g), moving `render_deck` into a `JobKind` is mechanical: it already takes bytes and returns a dataclass.

- [ ] **Step 1: Write the saved-copy test.**

  `_harvested_row_for_path` walks `_harvested_rows` (ordered `created_at, id`) and returns the first match. That is the **oldest** saved copy, so a deck re-saved under the same name would preview stale. Add this test to `tests/test_chat_artifact_harvest.py`, next to the existing `_seed_artifact` tests. Use that file's `_files_app` and `_seed_artifact` helpers exactly as its neighbouring tests do.

  ```python
  def test_saved_copy_lookup_prefers_the_newest_row(monkeypatch) -> None:
      from app.api import chat_session_files as m

      rows = [
          {"filename": "deck.pptx", "object_key": "k/old", "created_at": "2026-09-01T00:00:00Z", "id": 1},
          {"filename": "deck.pptx", "object_key": "k/new", "created_at": "2026-09-02T00:00:00Z", "id": 2},
      ]
      monkeypatch.setattr(m, "_harvested_rows", lambda chat_id: rows)
      assert m._harvested_row_for_path("chat_x", "outputs/deck.pptx")["object_key"] == "k/new"
  ```

  Run: `python -m pytest tests/test_chat_artifact_harvest.py -q -k newest`
  Expected: FAIL, it returns `k/old`.

- [ ] **Step 2: Fix it.** In `_harvested_row_for_path` replace the loop head with:

  ```python
      # Newest first: a deliverable re-saved under the same name must win over
      # the copy it replaced (rows arrive ordered created_at, id ascending).
      for row in reversed(_harvested_rows(chat_id)):
  ```

  Run: `python -m pytest tests/test_chat_artifact_harvest.py tests/test_chat_session_files.py -q`
  Expected: all pass.

- [ ] **Step 3: Write the failing route tests.**

  ```python
  # tests/test_chat_deck_preview_routes.py
  """The deck preview routes: manifest + slide images, owner-only, cache-keyed."""

  from pathlib import Path

  import pytest
  from fastapi.testclient import TestClient

  from app.api import chat_session_files as m
  from src import deck_preview
  from tests.test_chat_session_files import (  # noqa: F401 — fixtures
      CHAT_ID,
      _make_app,
      _pptx_bytes,
      client,
      data_dir,
      session_dir,
  )
  from tests.test_deck_preview import _fake_to_pdf


  @pytest.fixture(autouse=True)
  def _sync_render(monkeypatch, data_dir: Path):
      """Render inline so a test sees 'ready' on the second call without timing."""
      monkeypatch.setenv("DATA_DIR", str(data_dir))
      monkeypatch.setattr(deck_preview, "convert_office_to_pdf", _fake_to_pdf(2))

      def schedule(key: str, data: bytes, name: str) -> None:
          m._DECK_RECENT[key] = deck_preview.render_deck(data, name)

      monkeypatch.setattr(m, "_schedule_deck_render", schedule)


  def _deck(client: TestClient, path: str, **extra):
      return client.get(f"/api/chat/sessions/{CHAT_ID}/files/deck", params={"path": path, **extra})


  def test_first_call_starts_the_render_then_reports_ready(client: TestClient, session_dir: Path) -> None:
      (session_dir / "outputs").mkdir()
      (session_dir / "outputs" / "q3.pptx").write_bytes(_pptx_bytes(("Q3", ["Revenue"])))

      first = _deck(client, "outputs/q3.pptx").json()
      assert first["status"] in {"rendering", "ready"}
      body = _deck(client, "outputs/q3.pptx", key=first["key"]).json()

      assert body["status"] == "ready"
      assert body["name"] == "q3.pptx"
      assert [s["index"] for s in body["slides"]] == [1, 2]
      url = body["slides"][0]["image_url"]
      assert url.startswith(f"/api/chat/sessions/{CHAT_ID}/files/deck/slide?")
      img = client.get(url)
      assert img.status_code == 200
      assert img.headers["content-type"] == "image/png"
      assert img.headers["x-content-type-options"] == "nosniff"


  def test_non_pptx_is_415(client: TestClient, session_dir: Path) -> None:
      (session_dir / "notes.txt").write_text("hi")
      assert _deck(client, "notes.txt").status_code == 415


  def test_missing_file_is_404(client: TestClient, session_dir: Path) -> None:
      assert _deck(client, "outputs/none.pptx").status_code == 404


  def test_slide_refuses_a_key_the_caller_never_resolved(client: TestClient, session_dir: Path) -> None:
      other = deck_preview.render_deck(b"someone else's deck", "x.pptx")
      r = client.get(
          f"/api/chat/sessions/{CHAT_ID}/files/deck/slide",
          params={"path": "outputs/q3.pptx", "key": other.key, "n": 1},
      )
      assert r.status_code == 404


  def test_slide_rejects_a_malformed_key(client: TestClient, session_dir: Path) -> None:
      r = client.get(
          f"/api/chat/sessions/{CHAT_ID}/files/deck/slide",
          params={"path": "outputs/q3.pptx", "key": "../../etc", "n": 1},
      )
      assert r.status_code == 422


  def test_a_rewritten_deck_gets_a_new_key(client: TestClient, session_dir: Path) -> None:
      (session_dir / "outputs").mkdir()
      target = session_dir / "outputs" / "q3.pptx"
      target.write_bytes(_pptx_bytes(("v1", [])))
      k1 = _deck(client, "outputs/q3.pptx").json()["key"]
      target.write_bytes(_pptx_bytes(("v2", [])))
      k2 = _deck(client, "outputs/q3.pptx").json()["key"]
      assert k1 != k2


  def test_too_large_is_reported_not_rendered(client: TestClient, session_dir: Path, monkeypatch) -> None:
      async def too_big(*a, **k):
          raise m._TooLargeToPreview()

      monkeypatch.setattr(m, "_preview_bytes", too_big)
      body = _deck(client, "outputs/big.pptx").json()
      assert body["status"] == "too_large"
      assert body["slides"] == []
  ```

  Also add the other-owner case. Copy the pattern `tests/test_chat_session_files.py` uses for its existing ownership tests, a second app or user whose session list does not contain `CHAT_ID`, and assert that `/files/deck` answers 404 for it.

  Run: `python -m pytest tests/test_chat_deck_preview_routes.py -q`
  Expected: FAIL with 404 for every route, because the routes do not exist yet.

- [ ] **Step 4: Implement the models and routes** in `app/api/chat_session_files.py`.

  Imports: add `from typing import Literal` and `import asyncio` if they are missing, and `from src import deck_preview`. `quote` (urllib) and the module `logger` already exist.

  Models, after `SessionFilePreview`:

  ```python
  class DeckSlide(BaseModel):
      index: int
      width: int
      height: int
      image_url: str


  class DeckPreviewResponse(BaseModel):
      """A rendered deck, or where its render stands.

      ``rendering`` carries ``key`` and ``retry_after_ms``: poll again with
      ``key`` and the server answers from its cache without re-reading the
      file. ``failed`` carries a human ``reason``; the client offers the text
      preview (``…/files/preview``) instead.
      """

      status: Literal["rendering", "ready", "failed", "too_large"]
      path: str
      name: str
      key: str | None = None
      slides: list[DeckSlide] = []
      slide_total: int = 0
      truncated: bool = False
      reason: str | None = None
      retry_after_ms: int | None = None


  class _PngResponse(Response):
      media_type = "image/png"
  ```

  In-flight bookkeeping, near `_PREVIEW_MAX_BYTES`:

  ```python
  _DECK_SUFFIXES = frozenset({"pptx"})
  _DECK_POLL_MS = 1500
  # key -> the render task, while it runs. Holding the task also keeps it
  # from being garbage-collected mid-render.
  _DECK_INFLIGHT: dict[str, asyncio.Task] = {}
  # key -> the last result that was NOT published to the cache (missing
  # LibreOffice), so a poll can report it instead of re-rendering forever.
  _DECK_RECENT: dict[str, deck_preview.DeckRender] = {}
  _DECK_RECENT_MAX = 256
  _DECK_REASONS = {
      "timeout": "The deck took too long to render.",
      "missing_dependency": "Slide rendering is not available on this server.",
      "memory_kill": "The deck is too large to render.",
  }


  def _schedule_deck_render(key: str, data: bytes, name: str) -> None:
      if key in _DECK_INFLIGHT:
          return
      task = asyncio.get_running_loop().create_task(asyncio.to_thread(deck_preview.render_deck, data, name))
      _DECK_INFLIGHT[key] = task

      def _done(t: asyncio.Task) -> None:
          _DECK_INFLIGHT.pop(key, None)
          if t.cancelled():
              return
          exc = t.exception()
          if exc is not None:
              logger.warning("deck preview render crashed for %s", name, exc_info=exc)
              return
          result = t.result()
          if deck_preview.load_render(key) is None:
              if len(_DECK_RECENT) >= _DECK_RECENT_MAX:
                  _DECK_RECENT.pop(next(iter(_DECK_RECENT)))
              _DECK_RECENT[key] = result

      task.add_done_callback(_done)


  def _deck_response(chat_id: str, rel: str, name: str, render: deck_preview.DeckRender) -> DeckPreviewResponse:
      if render.status == "failed":
          return DeckPreviewResponse(
              status="failed",
              path=rel,
              name=name,
              key=render.key,
              reason=_DECK_REASONS.get(render.error_class or "", "This deck could not be rendered."),
          )
      base = "/api/chat/sessions/" + quote(chat_id, safe="") + "/files/deck/slide?path=" + quote(rel, safe="")
      return DeckPreviewResponse(
          status="ready",
          path=rel,
          name=name,
          key=render.key,
          slide_total=render.slide_total,
          truncated=render.truncated,
          slides=[
              DeckSlide(
                  index=s.index,
                  width=s.width,
                  height=s.height,
                  image_url=f"{base}&key={render.key}&n={s.index}",
              )
              for s in render.slides
          ],
      )


  def _deck_state(chat_id: str, rel: str, name: str, key: str) -> DeckPreviewResponse | None:
      """The answer for a known key, or None when it must be (re)computed from the file."""
      cached = deck_preview.load_render(key)
      if cached is not None:
          return _deck_response(chat_id, rel, name, cached)
      if key in _DECK_INFLIGHT:
          return DeckPreviewResponse(
              status="rendering", path=rel, name=name, key=key, retry_after_ms=_DECK_POLL_MS
          )
      recent = _DECK_RECENT.get(key)
      if recent is not None:
          return _deck_response(chat_id, rel, name, recent)
      return None
  ```

  Routes, after `raw_session_file`:

  ```python
  @router.get("/sessions/{chat_id}/files/deck", response_model=DeckPreviewResponse)
  async def deck_preview_manifest(
      chat_id: str,
      request: Request,
      path: str = Query(..., description="Session-relative file path, as returned by the listing."),
      key: str | None = Query(
          None,
          pattern=r"^[0-9a-f]{64}$",
          description="The key a previous call returned; lets a poll skip re-reading the file.",
      ),
      user: dict = Depends(require_chat_access),
  ) -> DeckPreviewResponse:
      """Render a deck's slides to images, or report the render's progress.

      The first call reads the file, hashes it, and starts a background render;
      polls that pass the returned ``key`` are answered from the cache.
      """
      user = _owned_session_or_404(request, chat_id, user)
      rel = _validate_rel_path(path)
      name = rel.rsplit("/", 1)[-1]
      if _preview_ext(name) not in _DECK_SUFFIXES:
          raise HTTPException(status_code=415, detail=f"'{name}' is not a deck this preview can render")
      email = str(user.get("email") or "")

      if key is not None and deck_preview.read_ref(email, chat_id, rel) == key:
          known = _deck_state(chat_id, rel, name, key)
          if known is not None:
              return known

      try:
          data = await _preview_bytes(user, chat_id, rel, _chat_config(request))
      except _TooLargeToPreview:
          return DeckPreviewResponse(
              status="too_large",
              path=rel,
              name=name,
              reason="The deck is larger than the preview limit.",
          )
      if data is None:
          raise HTTPException(status_code=404, detail="file not found")

      new_key = deck_preview.deck_key(data)
      await asyncio.to_thread(deck_preview.write_ref, email, chat_id, rel, new_key)
      known = _deck_state(chat_id, rel, name, new_key)
      if known is not None:
          return known
      _schedule_deck_render(new_key, data, name)
      return (
          _deck_state(chat_id, rel, name, new_key)
          or DeckPreviewResponse(status="rendering", path=rel, name=name, key=new_key, retry_after_ms=_DECK_POLL_MS)
      )


  @router.get(
      "/sessions/{chat_id}/files/deck/slide",
      response_class=_PngResponse,
      responses={200: {"content": {"image/png": {}}, "description": "One rendered slide."}},
  )
  async def deck_preview_slide(
      chat_id: str,
      request: Request,
      path: str = Query(..., description="Session-relative file path of the deck."),
      key: str = Query(..., pattern=r"^[0-9a-f]{64}$"),
      n: int = Query(..., ge=1, le=deck_preview.MAX_SLIDES),
      user: dict = Depends(require_chat_access),
  ) -> Response:
      """One rendered slide. Only for a key the caller resolved through a deck they own."""
      user = _owned_session_or_404(request, chat_id, user)
      rel = _validate_rel_path(path)
      if deck_preview.read_ref(str(user.get("email") or ""), chat_id, rel) != key:
          raise HTTPException(status_code=404, detail="slide not found")
      png = deck_preview.slide_path(key, n)
      if png is None:
          raise HTTPException(status_code=404, detail="slide not found")
      data = await asyncio.to_thread(png.read_bytes)
      headers = _inline_headers(f"slide-{n}.png")
      # Content-addressed: this URL can only ever mean these bytes.
      headers["Cache-Control"] = "private, max-age=86400, immutable"
      return _PngResponse(content=data, headers=headers)
  ```

  Check `_inline_headers` (chat_session_files.py:1154). If it does not set `Content-Disposition: inline`, add that header here too.

  `_preview_bytes` for a host file falls back to the saved copy when the live file is gone. That is the behaviour this route wants, so do not bypass it.

- [ ] **Step 5: Declare the audit posture.** Add to `READ_POSTURE` in `src/audit_posture.py`, beside `"GET /api/chat/sessions/{chat_id}/files/preview": "exempt:self"`:

  ```python
      # A rendering of what /files/preview already returns as text, to the
      # file's owner: the same disclosure, so the same posture.
      "GET /api/chat/sessions/{chat_id}/files/deck": "exempt:self",
      "GET /api/chat/sessions/{chat_id}/files/deck/slide": "exempt:self",
  ```

- [ ] **Step 6: Regenerate the OpenAPI snapshot and run the guards.**

  ```bash
  make update-openapi-snapshot
  python -m pytest tests/test_chat_deck_preview_routes.py tests/test_chat_session_files.py \
    tests/test_chat_artifact_harvest.py tests/test_audit_read_posture.py \
    tests/test_api_response_typing_ratchet.py -q
  python scripts/list_untyped_api_routes.py | grep -c 'files/deck' || true
  ```

  Expected:
  - All tests pass.
  - The `grep` prints `0`: neither new route is untyped.
  - If the ratchet still lists the slide route, `_PngResponse` did not reach the schema. Check `tests/snapshots/openapi.json` for `"image/png"` under that path.

- [ ] **Step 7: Commit.**

  ```bash
  git add app/api/chat_session_files.py src/audit_posture.py tests/snapshots/openapi.json \
    tests/test_chat_deck_preview_routes.py tests/test_chat_artifact_harvest.py
  git commit -m "feat(chat): deck preview routes; saved-copy lookup prefers the newest"
  ```

---

### Task 5: Fonts that make decks render like decks

**Files:**
- Modify: `Dockerfile:19-23` (the `base` stage apt line)

**Interfaces:** none. This changes the image, not the code.

Today `fonts-liberation` is the only font package. A deck set in Calibri or Cambria, the defaults of most Office decks, renders with substituted metrics, and the text then overflows its boxes. `fonts-crosextra-carlito` and `fonts-crosextra-caladea` are metric-compatible substitutes for those two fonts. `fonts-dejavu-core` covers non-Latin scripts. All three are Debian packages and add a few MB to the image. The change improves every LibreOffice conversion, not only this one.

- [ ] **Step 1: Edit the apt line.**

  ```dockerfile
  RUN apt-get update && apt-get install -y --no-install-recommends \
          curl git \
          libreoffice-core libreoffice-writer libreoffice-calc libreoffice-impress \
          fonts-liberation fonts-crosextra-carlito fonts-crosextra-caladea fonts-dejavu-core \
      && rm -rf /var/lib/apt/lists/*
  ```

- [ ] **Step 2: Build the image and check the fonts are present.**

  Run: `docker build --target app -t agnes-deck-fonts . && docker run --rm agnes-deck-fonts fc-list | grep -Ei 'carlito|caladea|dejavu' | head -3`
  Expected: three font lines.

- [ ] **Step 3: Commit.**

  ```bash
  git add Dockerfile
  git commit -m "build: metric-compatible Office fonts for LibreOffice renders"
  ```

---

### Task 6: Island hosting — a second Vite input and a Jinja global

**Files:**
- Modify:
  - `web/vite.config.ts` (`build.rollupOptions.input`)
  - `app/web/spa.py` (next to `_entry_tags` :230 and `asset_tags` :266)
  - `app/web/router.py:375` (register the global next to `static_url`)
- Create: `web/src/islands/deck-preview/main.tsx`. A minimal placeholder that mounts nothing; Task 7 fills it in.
- Test: `tests/test_spa_islands.py` (new)

**Interfaces:**
- Consumes: `read_manifest()` (spa.py:181), `_entry_tags(entry) -> Markup | None`, `dev_server_from_env()`, `_dev_server_base(url)`, and `brand_tokens_css()`.
- Produces:

  ```python
  ISLAND_ENTRIES: Final = frozenset({"src/islands/deck-preview/main.tsx"})

  def island_tags(entry: str) -> Markup
  ```

  `island_tags` is registered as the Jinja global `spa_island_tags`.
  - It returns the entry's `<link>`/`<script>` tags, and `<style data-agnes-island-tokens>` holding the brand tokens when an operator brand is active.
  - When the build or the entry is missing, it returns `Markup("")` and logs one warning. The host page must never show the SPA's missing-build banner.
  - An entry that is not in `ISLAND_ENTRIES` raises `ValueError`.

- [ ] **Step 1: Write the failing tests.**

  ```python
  # tests/test_spa_islands.py
  import pytest

  from app.web import spa

  ENTRY = "src/islands/deck-preview/main.tsx"


  def test_emits_the_entry_tags_from_the_manifest(monkeypatch) -> None:
      monkeypatch.setattr(spa, "dev_server_from_env", lambda: None)
      monkeypatch.setattr(spa, "brand_tokens_css", lambda: "")
      monkeypatch.setattr(
          spa,
          "read_manifest",
          lambda: {ENTRY: {"file": "assets/deck-preview-abc.js", "css": ["assets/deck-preview-abc.css"]}},
      )
      html = str(spa.island_tags(ENTRY))
      assert '<script type="module" src="/static/spa/assets/deck-preview-abc.js"></script>' in html
      assert '<link rel="stylesheet" href="/static/spa/assets/deck-preview-abc.css">' in html


  def test_a_missing_build_emits_nothing(monkeypatch) -> None:
      monkeypatch.setattr(spa, "dev_server_from_env", lambda: None)
      monkeypatch.setattr(spa, "read_manifest", lambda: None)
      assert str(spa.island_tags(ENTRY)) == ""


  def test_an_unlisted_entry_is_refused() -> None:
      with pytest.raises(ValueError):
          spa.island_tags("src/main.tsx")


  def test_brand_tokens_ride_along_when_an_operator_brand_is_active(monkeypatch) -> None:
      monkeypatch.setattr(spa, "dev_server_from_env", lambda: None)
      monkeypatch.setattr(spa, "brand_tokens_css", lambda: "[data-agnes-spa-portal]{--ds-primary:red}")
      monkeypatch.setattr(spa, "read_manifest", lambda: {ENTRY: {"file": "a.js"}})
      assert "<style data-agnes-island-tokens>" in str(spa.island_tags(ENTRY))


  def test_the_global_is_registered() -> None:
      from app.web.router import templates

      assert templates.env.globals["spa_island_tags"] is spa.island_tags


  def test_every_island_entry_is_a_vite_input() -> None:
      from pathlib import Path

      config = (Path(__file__).resolve().parents[1] / "web" / "vite.config.ts").read_text()
      for entry in spa.ISLAND_ENTRIES:
          assert f"'{entry}'" in config, f"{entry} is listed in ISLAND_ENTRIES but is not a Vite input"
  ```

  Check how `read_manifest` is defined at spa.py:181, whether it takes arguments or is cached. If it is `functools.cache`d, monkeypatching the module attribute still works, because `island_tags` calls it by module-global name.

  Run: `python -m pytest tests/test_spa_islands.py -q`
  Expected: FAIL, `AttributeError: island_tags`.

- [ ] **Step 2: Implement it in `app/web/spa.py`,** after `asset_tags`.

  ```python
  # Widget islands (ADR-FE-7): React widgets mounted into pages that are still
  # Jinja. An entry not listed here cannot be emitted — the list is the
  # registry, and `tests/test_spa_islands.py` holds it to the Vite inputs.
  ISLAND_ENTRIES: Final = frozenset({"src/islands/deck-preview/main.tsx"})


  def island_tags(entry: str) -> Markup:
      """Tags that load one island's bundle into a Jinja page — or nothing.

      Unlike ``asset_tags`` a missing build is silent on the page: the host
      page owns its fallback (ADR-FE-7 rule 4), and a missing-build banner in
      the middle of a working legacy page would be the bigger regression.
      """
      if entry not in ISLAND_ENTRIES:
          raise ValueError(f"not a registered island entry: {entry!r}")
      tokens = brand_tokens_css()
      style = Markup(f"<style data-agnes-island-tokens>{tokens}</style>") if tokens else Markup("")
      dev_server = dev_server_from_env()
      if dev_server:
          base = _dev_server_base(dev_server)
          if base is not None:
              # A page may carry the shell's preamble already; injecting the
              # refresh runtime twice is harmless, loading @vite/client twice is not.
              return style + Markup(
                  '<script type="module">'
                  "if(!window.__vite_plugin_react_preamble_installed__){"
                  f"const m=await import('{base}@react-refresh');"
                  "m.default.injectIntoGlobalHook(window);"
                  "window.$RefreshReg$=()=>{};window.$RefreshSig$=()=>(t)=>t;"
                  "window.__vite_plugin_react_preamble_installed__=true;}"
                  "</script>"
                  f'<script type="module" src="{base}@vite/client"></script>'
                  f'<script type="module" src="{base}{escape(entry)}"></script>'
              )
      tags = _entry_tags((read_manifest() or {}).get(entry))
      if tags is None:
          log.warning("SPA island bundle missing: no usable %s in %s", entry, MANIFEST_PATH)
          return Markup("")
      return style + tags
  ```

  `brand_spa_tokens_css` already targets `[data-agnes-spa-portal][data-agnes-spa-portal]` (`app/branding.py:395`), so the tokens reach the island's mount without a new selector.

- [ ] **Step 3: Register the global** in `app/web/router.py`, directly under line 375:

  ```python
  from app.web.spa import island_tags as _island_tags

  templates.env.globals["spa_island_tags"] = _island_tags
  ```

  Put the import with the module's other imports if `app.web.spa` does not import `app.web.router` (check for a cycle with `grep -n "^from app.web\|^import app.web" app/web/spa.py`). If it does, keep the import local to this spot, as written above.

- [ ] **Step 4: Add the Vite input and a placeholder entry.**

  `web/vite.config.ts`, inside `build.rollupOptions`:

  ```ts
      rollupOptions: {
        input: {
          main: 'src/main.tsx',
          // Widget islands (ADR-FE-7) — each also listed in app/web/spa.py::ISLAND_ENTRIES.
          'deck-preview': 'src/islands/deck-preview/main.tsx',
        },
      },
  ```

  `web/src/islands/deck-preview/main.tsx`:

  ```tsx
  // Filled in by the deck preview widget task.
  export {}
  ```

  Run:

  ```bash
  pnpm --dir web build && python -c "import json;m=json.load(open('app/web/static/spa/.vite/manifest.json'));print(sorted(k for k in m if k.startswith('src/')))"
  ```

  Expected: both `src/main.tsx` and `src/islands/deck-preview/main.tsx` are listed.

  `app/web/static/spa/` is build output. Check `git status` to see whether it is tracked. If it is gitignored, the step only proves the build.

- [ ] **Step 5: Run the tests to confirm they pass.**

  Run: `python -m pytest tests/test_spa_islands.py tests/test_spa_shell.py -q && pnpm --dir web check`
  Expected: all pass. The shell's own entry is unchanged.

- [ ] **Step 6: Commit.**

  ```bash
  git add web/vite.config.ts web/src/islands/deck-preview/main.tsx app/web/spa.py app/web/router.py tests/test_spa_islands.py
  git commit -m "feat(web): widget islands — second Vite input + spa_island_tags"
  ```

---

### Task 7: The deck preview widget

**Files:**
- Create in `web/src/islands/deck-preview/`:
  - `events.ts`
  - `api.ts`
  - `useDeck.ts`
  - `DeckPreviewPane.tsx`
  - `DeckPreviewIsland.tsx`
  - `deck-preview.css`
  - `DeckPreviewIsland.test.tsx`
- Modify: `web/src/islands/deck-preview/main.tsx`
- Modify: `web/src/api/schema.d.ts`. Regenerate it with `pnpm --dir web gen:api`, never by hand.

**Interfaces:**
- Consumes:
  - `createApiClient(csrfToken: string, baseUrl = '')` from `web/src/api/client.ts`. `main.tsx` builds it and passes it in as a prop, as the pilot page does. The island only GETs, so the CSRF token is `''`.
  - `components['schemas']['DeckPreviewResponse']` from the regenerated schema.
  - `window.openFilePreview(opts)` from `file_preview.js`, for the text fallback.
- Produces: the host contract. `chat.js` in Task 8 relies on exactly these names.

  | Direction | Event / attribute | Detail |
  |---|---|---|
  | host → island | `agnes:deck-preview-open` | `{ chatId: string, path: string, name: string, auto?: boolean }` |
  | host → island | `agnes:deck-preview-close` | none |
  | host → island | `agnes:turn-end` (existing) | none. The island refetches the open deck. |
  | host → island | `agnes:session-open` (existing) | `{ chatId }`. The island closes when the chat differs. |
  | both | `chat:side-panel-open` (existing) | `"deck-preview"` when the island opens; any other value closes it |
  | island → host | `data-ready="1"` on the mount | set once React has mounted |
  | island → host | `.has-preview-pane` on `.cloud-chat-shell` | present while open |

- [ ] **Step 1: Regenerate the API types.**

  Run: `pnpm --dir web gen:api && grep -c "DeckPreviewResponse" web/src/api/schema.d.ts`
  Expected: a count ≥ 1.

- [ ] **Step 2: Write the failing tests.**

  They stub `fetch` with a handler map, following `web/src/features/knowledge-digests/KnowledgeDigestsPage.test.tsx`. Read that file first and reuse its stubbing idiom if it differs from the one below.

  ```tsx
  // web/src/islands/deck-preview/DeckPreviewIsland.test.tsx
  import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
  import { act, render, screen, waitFor } from '@testing-library/react'
  import userEvent from '@testing-library/user-event'
  import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
  import { createApiClient } from '../../api/client'
  import { DeckPreviewIsland } from './DeckPreviewIsland'
  import { OPEN } from './events'

  const KEY = 'a'.repeat(64)
  const slide = (n: number) => ({ index: n, width: 1600, height: 900, image_url: `/img/${n}` })
  const ready = { status: 'ready', path: 'outputs/q3.pptx', name: 'q3.pptx', key: KEY, slides: [slide(1), slide(2), slide(3)], slide_total: 3, truncated: false }
  const rendering = { status: 'rendering', path: 'outputs/q3.pptx', name: 'q3.pptx', key: KEY, slides: [], slide_total: 0, truncated: false, retry_after_ms: 10 }

  // Same idiom as the pilot's KnowledgeDigestsPage.test.tsx: a queue of bodies,
  // and every request's path + query recorded.
  let responses: unknown[]
  const calls: string[] = []
  let shell: HTMLElement
  let mount: HTMLElement

  beforeEach(() => {
    responses = [ready]
    calls.length = 0
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(new Request(input, init).url)
      calls.push(url.pathname + url.search)
      const body = responses.length > 1 ? responses.shift() : responses[0]
      return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
    })
    shell = document.createElement('div')
    shell.className = 'cloud-chat-shell'
    mount = document.createElement('div')
    mount.dataset.agnesIsland = 'deck-preview'
    mount.hidden = true
    shell.appendChild(mount)
    document.body.appendChild(shell)
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    shell.remove()
  })

  function renderIsland() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    // Node's Request rejects relative URLs, hence the absolute base in tests only.
    const api = createApiClient('', 'http://localhost')
    return render(
      <QueryClientProvider client={client}><DeckPreviewIsland mount={mount} api={api} /></QueryClientProvider>,
      { container: mount },
    )
  }
  function open(detail: Record<string, unknown> = { chatId: 'c1', path: 'outputs/q3.pptx', name: 'q3.pptx' }) {
    act(() => { document.dispatchEvent(new CustomEvent(OPEN, { detail })) })
  }

  describe('DeckPreviewIsland', () => {
    it('stays hidden until opened, then shows slide 1 of 3 and marks the shell', async () => {
      renderIsland()
      expect(mount.hidden).toBe(true)
      open()
      expect(await screen.findByRole('img', { name: 'Slide 1 of 3' })).toBeInTheDocument()
      expect(mount.hidden).toBe(false)
      expect(shell.classList.contains('has-preview-pane')).toBe(true)
      expect(calls[0]).toBe('/api/chat/sessions/c1/files/deck?path=outputs%2Fq3.pptx')
    })

    it('polls while rendering, then shows the slides', async () => {
      responses = [rendering, ready]
      renderIsland()
      open()
      expect(await screen.findByText('Rendering slides…')).toBeInTheDocument()
      expect(await screen.findByRole('img', { name: 'Slide 1 of 3' })).toBeInTheDocument()
      expect(calls[1]).toContain(`key=${KEY}`)
    })

    it('pages with the buttons and the arrow keys', async () => {
      const user = userEvent.setup()
      renderIsland()
      open()
      await screen.findByRole('img', { name: 'Slide 1 of 3' })
      await user.click(screen.getByRole('button', { name: 'Next slide' }))
      expect(screen.getByRole('img', { name: 'Slide 2 of 3' })).toBeInTheDocument()
      await user.keyboard('{ArrowRight}')
      expect(screen.getByRole('img', { name: 'Slide 3 of 3' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Next slide' })).toBeDisabled()
    })

    it('offers the text preview when the render failed', async () => {
      responses = [{ ...ready, status: 'failed', slides: [], reason: 'The deck took too long to render.' }]
      const openFilePreview = vi.fn()
      vi.stubGlobal('openFilePreview', openFilePreview)
      const user = userEvent.setup()
      renderIsland()
      open()
      expect(await screen.findByText('The deck took too long to render.')).toBeInTheDocument()
      await user.click(screen.getByRole('button', { name: 'Show slide text' }))
      expect(openFilePreview).toHaveBeenCalledWith(expect.objectContaining({
        previewUrl: '/api/chat/sessions/c1/files/preview?path=outputs%2Fq3.pptx',
        filename: 'q3.pptx',
      }))
    })

    it('closes on another side-panel tenant and on Close, and clears the shell class', async () => {
      const user = userEvent.setup()
      renderIsland()
      open()
      await screen.findByRole('img', { name: 'Slide 1 of 3' })
      act(() => { document.dispatchEvent(new CustomEvent('chat:side-panel-open', { detail: 'files' })) })
      await waitFor(() => expect(mount.hidden).toBe(true))
      expect(shell.classList.contains('has-preview-pane')).toBe(false)
      open()
      await user.click(await screen.findByRole('button', { name: 'Close deck preview' }))
      expect(mount.hidden).toBe(true)
    })

    it('ignores an automatic open after the user closed the pane in that chat', async () => {
      const user = userEvent.setup()
      renderIsland()
      open()
      await user.click(await screen.findByRole('button', { name: 'Close deck preview' }))
      open({ chatId: 'c1', path: 'outputs/q4.pptx', name: 'q4.pptx', auto: true })
      expect(mount.hidden).toBe(true)
      open({ chatId: 'c1', path: 'outputs/q4.pptx', name: 'q4.pptx' })
      await waitFor(() => expect(mount.hidden).toBe(false))
    })

    it('closes when a different chat opens', async () => {
      renderIsland()
      open()
      await screen.findByRole('img', { name: 'Slide 1 of 3' })
      act(() => { document.dispatchEvent(new CustomEvent('agnes:session-open', { detail: { chatId: 'c2' } })) })
      await waitFor(() => expect(mount.hidden).toBe(true))
    })
  })
  ```

  Run: `pnpm --dir web test -- src/islands`
  Expected: FAIL, because `./DeckPreviewIsland` does not exist.

- [ ] **Step 3: Write `events.ts` and `api.ts`.**

  ```ts
  // web/src/islands/deck-preview/events.ts
  /** The host contract with the Jinja chat page (ADR-FE-7 rule 2). chat.js
   *  dispatches OPEN / CLOSE; the rest are events the page already emits. */
  export const OPEN = 'agnes:deck-preview-open'
  export const CLOSE = 'agnes:deck-preview-close'
  export const TURN_END = 'agnes:turn-end'
  export const SESSION_OPEN = 'agnes:session-open'
  export const SIDE_PANEL_OPEN = 'chat:side-panel-open'
  export const TENANT = 'deck-preview'

  export type DeckTarget = { chatId: string; path: string; name: string; auto?: boolean }

  export function asDeckTarget(detail: unknown): DeckTarget | null {
    if (typeof detail !== 'object' || detail === null) return null
    const d = detail as Record<string, unknown>
    if (typeof d.chatId !== 'string' || typeof d.path !== 'string' || typeof d.name !== 'string') return null
    return { chatId: d.chatId, path: d.path, name: d.name, auto: d.auto === true }
  }

  export function filesUrl(target: DeckTarget, verb: 'preview' | 'download'): string {
    return `/api/chat/sessions/${encodeURIComponent(target.chatId)}/files/${verb}?path=${encodeURIComponent(target.path)}`
  }
  ```

  ```ts
  // web/src/islands/deck-preview/api.ts
  import type { createApiClient } from '../../api/client'
  import type { components } from '../../api/schema'

  export type DeckPreview = components['schemas']['DeckPreviewResponse']
  /** Injected, as the pilot page does, so tests can give it an absolute base URL. */
  export type DeckApi = ReturnType<typeof createApiClient>

  export async function fetchDeck(api: DeckApi, chatId: string, path: string, key?: string): Promise<DeckPreview> {
    const { data, error, response } = await api.GET('/api/chat/sessions/{chat_id}/files/deck', {
      params: { path: { chat_id: chatId }, query: key ? { path, key } : { path } },
    })
    if (error !== undefined || !response.ok || data === undefined) {
      throw new Error(response.status === 404 ? 'This file is no longer in the session.' : `Deck preview failed (${response.status}).`)
    }
    return data
  }
  ```

- [ ] **Step 4: Write `useDeck.ts`.**

  ```ts
  // web/src/islands/deck-preview/useDeck.ts
  import { useQuery, useQueryClient } from '@tanstack/react-query'
  import { fetchDeck, type DeckApi, type DeckPreview } from './api'
  import type { DeckTarget } from './events'

  /** Fetch a deck, polling while the server renders it. A poll passes the key
   *  the previous answer carried, so the server skips re-reading the file.
   *  `revision` bumps on every turn end: the file may have been rewritten, and
   *  a new query key has no cached answer, so that fetch goes without a key. */
  export function useDeck(api: DeckApi, target: DeckTarget | null, revision: number) {
    const queryClient = useQueryClient()
    const queryKey = ['deck-preview', target?.chatId, target?.path, revision] as const
    return useQuery({
      queryKey,
      enabled: target !== null,
      queryFn: () => {
        if (!target) throw new Error('no deck selected')
        const known = queryClient.getQueryData<DeckPreview>(queryKey)?.key ?? undefined
        return fetchDeck(api, target.chatId, target.path, known)
      },
      refetchInterval: (query) => (query.state.data?.status === 'rendering' ? (query.state.data.retry_after_ms ?? 1500) : false),
    })
  }
  ```

- [ ] **Step 5: Write `DeckPreviewPane.tsx`.** It is presentational only.

  ```tsx
  // web/src/islands/deck-preview/DeckPreviewPane.tsx
  import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
  import type { DeckPreview } from './api'
  import { filesUrl, type DeckTarget } from './events'

  type Props = {
    target: DeckTarget
    deck: DeckPreview | undefined
    error: Error | null
    onClose: () => void
  }

  declare global {
    interface Window { openFilePreview?: (opts: Record<string, unknown>) => void }
  }

  export function DeckPreviewPane({ target, deck, error, onClose }: Props) {
    const [current, setCurrent] = useState(0)
    const heading = useRef<HTMLHeadingElement>(null)
    const slides = deck?.status === 'ready' ? deck.slides : []
    useEffect(() => { setCurrent(0) }, [deck?.key])
    useEffect(() => { heading.current?.focus() }, [target.path])

    const go = (to: number) => setCurrent(Math.max(0, Math.min(slides.length - 1, to)))
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'ArrowRight' || e.key === 'PageDown') { e.preventDefault(); go(current + 1) }
      else if (e.key === 'ArrowLeft' || e.key === 'PageUp') { e.preventDefault(); go(current - 1) }
      else if (e.key === 'Escape') { e.preventDefault(); onClose() }
    }
    const showText = () => window.openFilePreview?.({
      previewUrl: filesUrl(target, 'preview'),
      filename: target.name,
      downloadHref: filesUrl(target, 'download'),
      downloadName: target.name,
    })

    const slide = slides[current]
    return (
      <aside className="deck-pane" aria-label="Deck preview" onKeyDown={onKeyDown}>
        <header className="deck-pane__head">
          <h2 className="deck-pane__title" ref={heading} tabIndex={-1} title={target.path}>{target.name}</h2>
          {slides.length > 0 && (
            <span className="deck-pane__count" aria-live="polite">{current + 1} / {slides.length}</span>
          )}
          <a className="deck-pane__action" href={filesUrl(target, 'download')} download={target.name}>Download</a>
          <button type="button" className="deck-pane__icon" aria-label="Close deck preview" onClick={onClose}>×</button>
        </header>

        <div className="deck-pane__body">
          {error && <p className="deck-pane__note" role="alert">{error.message}</p>}
          {!error && (!deck || deck.status === 'rendering') && (
            <div className="deck-pane__stage deck-pane__stage--loading" role="status">
              <span className="deck-pane__spinner" aria-hidden="true" />
              <span>Rendering slides…</span>
            </div>
          )}
          {!error && deck && (deck.status === 'failed' || deck.status === 'too_large') && (
            <div className="deck-pane__note">
              <p>{deck.reason ?? 'This deck could not be rendered.'}</p>
              <button type="button" className="deck-pane__action" onClick={showText}>Show slide text</button>
            </div>
          )}
          {slide && (
            <>
              <figure className="deck-pane__stage">
                <img
                  className="deck-pane__slide"
                  src={slide.image_url}
                  width={slide.width}
                  height={slide.height}
                  alt={`Slide ${slide.index} of ${slides.length}`}
                />
              </figure>
              <nav className="deck-pane__nav" aria-label="Slides">
                <button type="button" className="deck-pane__icon" aria-label="Previous slide" disabled={current === 0} onClick={() => go(current - 1)}>‹</button>
                <ol className="deck-pane__strip">
                  {slides.map((s, i) => (
                    <li key={s.index}>
                      <button
                        type="button"
                        className="deck-pane__thumb"
                        aria-label={`Go to slide ${s.index}`}
                        aria-current={i === current ? 'true' : undefined}
                        onClick={() => go(i)}
                      >
                        <img src={s.image_url} alt="" loading="lazy" width={s.width} height={s.height} />
                      </button>
                    </li>
                  ))}
                </ol>
                <button type="button" className="deck-pane__icon" aria-label="Next slide" disabled={current === slides.length - 1} onClick={() => go(current + 1)}>›</button>
              </nav>
              {deck?.truncated && (
                <p className="deck-pane__note">Showing the first {slides.length} of {deck.slide_total} slides.</p>
              )}
            </>
          )}
        </div>
      </aside>
    )
  }
  ```

- [ ] **Step 6: Write `DeckPreviewIsland.tsx`.** It owns the host contract.

  ```tsx
  // web/src/islands/deck-preview/DeckPreviewIsland.tsx
  import { useEffect, useRef, useState } from 'react'
  import type { DeckApi } from './api'
  import { DeckPreviewPane } from './DeckPreviewPane'
  import { CLOSE, OPEN, SESSION_OPEN, SIDE_PANEL_OPEN, TENANT, TURN_END, asDeckTarget, type DeckTarget } from './events'
  import { useDeck } from './useDeck'

  export function DeckPreviewIsland({ mount, api }: { mount: HTMLElement; api: DeckApi }) {
    const [target, setTarget] = useState<DeckTarget | null>(null)
    const [revision, setRevision] = useState(0)
    const dismissed = useRef(new Set<string>())
    const returnFocus = useRef<HTMLElement | null>(null)
    const deck = useDeck(api, target, revision)

    useEffect(() => {
      const onOpen = (e: Event) => {
        const next = asDeckTarget((e as CustomEvent).detail)
        if (!next) return
        if (next.auto && dismissed.current.has(next.chatId)) return
        if (!next.auto) dismissed.current.delete(next.chatId)
        returnFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
        setTarget(next)
        document.dispatchEvent(new CustomEvent(SIDE_PANEL_OPEN, { detail: TENANT }))
      }
      const onClose = () => setTarget(null)
      const onTenant = (e: Event) => { if ((e as CustomEvent).detail !== TENANT) setTarget(null) }
      const onSession = (e: Event) => {
        const chatId = ((e as CustomEvent).detail as { chatId?: string } | null)?.chatId
        setTarget((t) => (t && t.chatId !== chatId ? null : t))
      }
      const onTurnEnd = () => setRevision((r) => r + 1)
      document.addEventListener(OPEN, onOpen)
      document.addEventListener(CLOSE, onClose)
      document.addEventListener(SIDE_PANEL_OPEN, onTenant)
      document.addEventListener(SESSION_OPEN, onSession)
      document.addEventListener(TURN_END, onTurnEnd)
      return () => {
        document.removeEventListener(OPEN, onOpen)
        document.removeEventListener(CLOSE, onClose)
        document.removeEventListener(SIDE_PANEL_OPEN, onTenant)
        document.removeEventListener(SESSION_OPEN, onSession)
        document.removeEventListener(TURN_END, onTurnEnd)
      }
    }, [])

    useEffect(() => {
      const shell = mount.closest('.cloud-chat-shell')
      mount.hidden = target === null
      if (target) shell?.classList.add('has-preview-pane')
      // The data-app pane shares the class; only drop it when that pane is gone too.
      else if (!shell?.querySelector('.cloud-chat-preview-pane')) shell?.classList.remove('has-preview-pane')
    }, [target, mount])

    const close = () => {
      if (target) dismissed.current.add(target.chatId)
      setTarget(null)
      returnFocus.current?.focus()
    }

    if (!target) return null
    return <DeckPreviewPane target={target} deck={deck.data} error={deck.error} onClose={close} />
  }
  ```

- [ ] **Step 7: Write the stylesheet and the entry.**

  `deck-preview.css` uses `--ds-*` tokens only: no raw hex and no `:root`. Every rule is scoped under the mount, so nothing leaks into the chat page.

  Before writing it, check the token names in `.claude/skills/agnes-conventions/references/design-system.md`. The names below are the ones the pilot uses (`--ds-text-muted`). If any other name is not in that reference, replace it with the nearest one the reference lists.

  ```css
  /* web/src/islands/deck-preview/deck-preview.css — scoped to the island mount. */
  [data-agnes-island='deck-preview'] { min-width: 0; min-height: 0; }
  [data-agnes-island='deck-preview'][hidden] { display: none; }
  [data-agnes-island='deck-preview'] .deck-pane {
    display: flex; flex-direction: column; height: 100%; min-height: 0;
    background: var(--ds-surface); border-left: 1px solid var(--ds-border); color: var(--ds-text);
  }
  [data-agnes-island='deck-preview'] .deck-pane__head {
    display: flex; align-items: center; gap: var(--ds-space-2); padding: var(--ds-space-3) var(--ds-space-4);
    border-bottom: 1px solid var(--ds-border);
  }
  [data-agnes-island='deck-preview'] .deck-pane__title {
    flex: 1; min-width: 0; margin: 0; font-size: var(--ds-text-sm); font-weight: 600;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap; outline: none;
  }
  [data-agnes-island='deck-preview'] .deck-pane__count { color: var(--ds-text-muted); font-size: var(--ds-text-xs); font-variant-numeric: tabular-nums; }
  [data-agnes-island='deck-preview'] .deck-pane__action {
    border: 1px solid var(--ds-border); border-radius: var(--ds-radius-sm); padding: var(--ds-space-1) var(--ds-space-2);
    background: transparent; color: var(--ds-text); font-size: var(--ds-text-xs); text-decoration: none; cursor: pointer;
  }
  [data-agnes-island='deck-preview'] .deck-pane__icon {
    border: 0; background: transparent; color: var(--ds-text-muted); font-size: var(--ds-text-lg);
    width: 2rem; height: 2rem; border-radius: var(--ds-radius-sm); cursor: pointer;
  }
  [data-agnes-island='deck-preview'] .deck-pane__icon:disabled { opacity: 0.35; cursor: default; }
  [data-agnes-island='deck-preview'] :is(.deck-pane__icon, .deck-pane__action, .deck-pane__thumb):focus-visible {
    outline: 2px solid var(--ds-focus-ring); outline-offset: 2px;
  }
  [data-agnes-island='deck-preview'] .deck-pane__body {
    flex: 1; min-height: 0; overflow: auto; display: flex; flex-direction: column; gap: var(--ds-space-3); padding: var(--ds-space-4);
  }
  [data-agnes-island='deck-preview'] .deck-pane__stage {
    margin: 0; display: grid; place-items: center; background: var(--ds-surface-sunken);
    border-radius: var(--ds-radius-md); aspect-ratio: 16 / 9; overflow: hidden;
  }
  [data-agnes-island='deck-preview'] .deck-pane__stage--loading { gap: var(--ds-space-2); color: var(--ds-text-muted); font-size: var(--ds-text-sm); }
  [data-agnes-island='deck-preview'] .deck-pane__slide {
    max-width: 100%; max-height: 100%; height: auto; box-shadow: var(--ds-shadow-md); background: var(--ds-surface);
  }
  [data-agnes-island='deck-preview'] .deck-pane__spinner {
    width: 1.25rem; height: 1.25rem; border-radius: 50%;
    border: 2px solid var(--ds-border); border-top-color: var(--ds-primary); animation: deck-pane-spin 0.8s linear infinite;
  }
  @keyframes deck-pane-spin { to { transform: rotate(360deg); } }
  @media (prefers-reduced-motion: reduce) { [data-agnes-island='deck-preview'] .deck-pane__spinner { animation: none; } }
  [data-agnes-island='deck-preview'] .deck-pane__nav { display: flex; align-items: center; gap: var(--ds-space-2); }
  [data-agnes-island='deck-preview'] .deck-pane__strip {
    flex: 1; display: flex; gap: var(--ds-space-2); overflow-x: auto; list-style: none; margin: 0; padding: var(--ds-space-1);
  }
  [data-agnes-island='deck-preview'] .deck-pane__thumb {
    display: block; width: 5.5rem; padding: 0; border: 2px solid transparent; border-radius: var(--ds-radius-sm);
    background: var(--ds-surface-sunken); cursor: pointer;
  }
  [data-agnes-island='deck-preview'] .deck-pane__thumb[aria-current='true'] { border-color: var(--ds-primary); }
  [data-agnes-island='deck-preview'] .deck-pane__thumb img { display: block; width: 100%; height: auto; border-radius: calc(var(--ds-radius-sm) - 2px); }
  [data-agnes-island='deck-preview'] .deck-pane__note { margin: 0; color: var(--ds-text-muted); font-size: var(--ds-text-sm); }
  ```

  `main.tsx`:

  ```tsx
  // web/src/islands/deck-preview/main.tsx — widget island (ADR-FE-7).
  // The Jinja chat page owns the mount; this entry only renders into it.
  import '../../styles.css'
  import './deck-preview.css'
  import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
  import { StrictMode } from 'react'
  import { createRoot } from 'react-dom/client'
  import { createApiClient } from '../../api/client'
  import { DeckPreviewIsland } from './DeckPreviewIsland'

  const mount = document.querySelector<HTMLElement>('[data-agnes-island="deck-preview"]')
  if (mount) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } })
    createRoot(mount).render(
      <StrictMode>
        <QueryClientProvider client={client}>
          {/* GET-only: the CSRF header carries nothing the server checks here. */}
          <DeckPreviewIsland mount={mount} api={createApiClient('')} />
        </QueryClientProvider>
      </StrictMode>,
    )
    // The host falls back to its text modal until it sees this (ADR-FE-7 rule 4).
    mount.dataset.ready = '1'
  }
  ```

- [ ] **Step 8: Run the tests to confirm they pass, then the full web check.**

  Run: `pnpm --dir web test -- src/islands && pnpm --dir web check && pnpm --dir web build`
  Expected: 7 island tests pass, lint and typecheck are clean, and the build succeeds.

- [ ] **Step 9: Commit.**

  ```bash
  git add web/src/islands web/src/api/schema.d.ts
  git commit -m "feat(web): deck preview island — slide pane with polling, paging, text fallback"
  ```

---

### Task 8: Wire the chat page to the island

**Files:**
- Modify:
  - `app/web/templates/chat.html`: the mount goes as the last child of `.cloud-chat-shell`, which opens at :92; the tags go in `{% block scripts %}`, :1021–1048.
  - `app/web/static/js/chat.js`: `openPreview` at :12132, `buildFileChip` at :12634, the turn-end handler at :12588–12605, and `_ensurePreviewPane` at :9047.
  - `app/web/static/css/chat.css`: one rule next to the preview-pane grid rules at :4846.
- Test: `tests/test_chat_file_preview_ui.py`, which is the existing template/JS contract test file. Read how it asserts on `chat.js` and `chat.html` and follow that idiom.

**Interfaces:**
- Consumes: the host contract from Task 7.
- Produces: user-visible behaviour.
  1. The eye button in the files drawer opens a deck in the pane.
  2. A deck chip on an answer gets a **Preview** action.
  3. A deck the turn just wrote opens by itself, unless the user closed the pane in that chat.
  4. Opening the data-app preview closes the deck pane, and vice versa.
  5. Without the bundle, everything above falls back to today's text modal.

- [ ] **Step 1: Write the failing contract tests.**

  ```python
  # append to tests/test_chat_file_preview_ui.py
  from pathlib import Path

  _ROOT = Path(__file__).resolve().parents[1]
  _CHAT_HTML = (_ROOT / "app/web/templates/chat.html").read_text()
  _CHAT_JS = (_ROOT / "app/web/static/js/chat.js").read_text()


  def test_chat_page_hosts_the_deck_preview_island() -> None:
      assert 'data-agnes-island="deck-preview"' in _CHAT_HTML
      assert "data-agnes-spa-portal" in _CHAT_HTML
      assert "spa_island_tags('src/islands/deck-preview/main.tsx')" in _CHAT_HTML


  def test_chat_js_only_hands_decks_to_a_ready_island() -> None:
      assert '[data-agnes-island="deck-preview"][data-ready]' in _CHAT_JS
      assert '"agnes:deck-preview-open"' in _CHAT_JS
      assert '"agnes:deck-preview-close"' in _CHAT_JS
  ```

  Run: `python -m pytest tests/test_chat_file_preview_ui.py -q`
  Expected: the two new tests FAIL.

- [ ] **Step 2: Add the mount and the tags to `chat.html`.**

  Put the mount as the last child of `<div class="cloud-chat-shell">`, directly before that div's closing tag. Find the matching `</div>` by reading down from :92. The data-app pane is appended in the same position, so the grid rules at `chat.css:68-70` and `:3344-3372` already place it.

  ```jinja
      {# Deck preview widget island (ADR-FE-7). Hidden until chat.js opens a
         deck; hidden elements take no grid track. #}
      <div data-agnes-island="deck-preview" data-agnes-spa-portal class="tailwindcss-preflight" hidden></div>
  ```

  At the end of `{% block scripts %}`, after the `chat.js` line:

  ```jinja
  {{ spa_island_tags('src/islands/deck-preview/main.tsx') }}
  ```

- [ ] **Step 3: Route decks to the island in `chat.js`.**

  Inside the files closure, directly above `function openPreview(chatId, f)` at :12132:

  ```js
    // Deck preview widget island (ADR-FE-7). Decks go to the React pane when
    // it is on the page and mounted; otherwise to the text modal as before.
    const DECK_ISLAND = '[data-agnes-island="deck-preview"][data-ready]';
    function isDeck(f) {
      return /\.pptx$/i.test(f.name || f.path || "");
    }
    function openDeckPreview(chatId, f, auto) {
      if (!isDeck(f) || !document.querySelector(DECK_ISLAND)) return false;
      document.dispatchEvent(new CustomEvent("agnes:deck-preview-open", {
        detail: { chatId: chatId, path: f.path, name: f.name, auto: !!auto },
      }));
      return true;
    }
  ```

  The first line of `openPreview`'s body:

  ```js
      if (openDeckPreview(chatId, f, false)) return;
  ```

  In `buildFileChip`, between `const save = …` and `actions.appendChild(dl);`:

  ```js
    let preview = null;
    if (isDeck(f)) {
      preview = document.createElement("button");
      preview.type = "button";
      preview.className = "cloud-chat-file-chip-action";
      preview.textContent = "Preview";
      preview.addEventListener("click", () => openPreview(chatId, f));
    }
  ```

  Then append it first, so the order is Preview · Download · Save to Library:

  ```js
    if (preview) actions.appendChild(preview);
    actions.appendChild(dl);
  ```

  In the turn-end handler, after `renderFileChips(chatId, fresh);`:

  ```js
    // A deck the turn just wrote is shown, not only mentioned — unless the
    // user closed the pane in this chat (the island ignores `auto` then).
    const newestDeck = fresh.filter(isDeck).pop();
    if (newestDeck) openDeckPreview(chatId, newestDeck, true);
  ```

- [ ] **Step 4: Keep the two right-hand panes exclusive.**

  `_ensurePreviewPane` at :9047 is module-level. Its first statement, `if (previewPaneEl) return previewPaneEl;`, returns early, so put the new line after that `if`, before `const shell = …`:

  ```js
    // One right-hand pane at a time: the deck preview island yields to an app preview.
    document.dispatchEvent(new CustomEvent("agnes:deck-preview-close"));
  ```

  In the other direction, register a listener once, directly after the definition of `_teardownPreviewPane` at :9096:

  ```js
  document.addEventListener("chat:side-panel-open", (e) => {
    if (e.detail === "deck-preview" && previewPaneEl) _teardownPreviewPane();
  });
  ```

- [ ] **Step 5: Size the island's grid cell.** The deck pane must fill its track the way the data-app pane does. Add this next to the `.cloud-chat-preview-pane` rules at `chat.css:4846`:

  ```css
  /* Deck preview island (ADR-FE-7): occupies the same track as the app preview pane. */
  .cloud-chat-shell > [data-agnes-island="deck-preview"] { min-width: 0; min-height: 0; overflow: hidden; }
  ```

  Then read `chat.css:4900-4931`, the `<768px` block that makes `.cloud-chat-preview-pane` `position: fixed; inset: 72px 0 0 0`. Add `.cloud-chat-shell > [data-agnes-island="deck-preview"]` to that block's selector list, so the deck pane becomes the same bottom sheet on a phone.

- [ ] **Step 6: Run the tests to confirm they pass.**

  Run: `python -m pytest tests/test_chat_file_preview_ui.py tests/test_design_system_contract.py tests/test_spa_islands.py -q`
  Expected: all pass.

- [ ] **Step 7: Verify in the browser.**

  1. Start the local dev server from `.claude/launch.json` (preview tools), with `pnpm --dir web build` done first.
  2. Open `/chat` and ask the agent for a three-slide deck. For a quick check without a model, copy a `.pptx` into the session's `outputs/` directory under `${DATA_DIR}/users/<slug>/sessions/<chat_id>/` and send any message so a turn ends.
  3. Check each behaviour:
     - The pane opens with "Rendering slides…", then shows slide 1.
     - ←/→ and the thumbnails page through the slides.
     - Download works.
     - Close returns focus.
     - The deck chip's **Preview** reopens the pane.
     - Opening the files drawer closes the pane.
  4. Check the browser console and the server log for errors.
  5. Resize to 375 px: the pane becomes a bottom sheet.
  6. Reload with the island's `<script>` blocked (DevTools → Network → block `deck-preview-*.js`): the eye button opens the old text modal.
  7. Take a screenshot of the ready pane for the PR.

- [ ] **Step 8: Run the gates for `/chat`.** The closed island is `hidden`, so the pixel parity and axe results for `/chat` must not change.

  Run: `pnpm --dir web gates -- --grep "/chat"`
  Expected: parity and a11y green for `/chat`. If `/chat`'s a11y entry changes, the island leaked markup while closed. Fix that; do not re-record the baseline.

- [ ] **Step 9: Commit.**

  ```bash
  git add app/web/templates/chat.html app/web/static/js/chat.js app/web/static/css/chat.css tests/test_chat_file_preview_ui.py
  git commit -m "feat(chat): open decks in the preview island; Preview on deck chips"
  ```

---

### Task 9: Changelog, docs, lanes, PR

**Files:**
- Create: `changelog.d/chat-deck-preview.md`
- Modify: `docs/frontend-gates.md`, only if it lists the Vite inputs or the page kinds. Add one line saying that islands ride the host page's gates.

- [ ] **Step 1: Write the changelog fragment.**

  ```markdown
  ### Added
  - Chat: a PowerPoint deck the agent writes now opens in a side pane showing the rendered slides — page through them with the arrows or thumbnails, download the deck, or fall back to the slide text. Deck chips on an answer gain a **Preview** action. Rendering uses the server's LibreOffice and is cached per file content.

  ### Fixed
  - Chat file previews and downloads that fall back to the saved copy of a deliverable now use the newest copy, not the first one saved under that name.

  ### Internal
  - Web frontend: widget islands (ADR-FE-7) — a React widget can mount into a page that is still Jinja as a second input of the one Vite build (`spa_island_tags`, registry `app/web/spa.py::ISLAND_ENTRIES`).
  - Server image: metric-compatible Office fonts (Carlito, Caladea, DejaVu) so LibreOffice renders keep their layout.
  ```

  Run: `python -m pytest tests/test_changelog_integrity.py -q`
  Expected: passes.

- [ ] **Step 2: Run the verification loop.**

  ```bash
  source .venv/bin/activate
  python scripts/verify_syncmap.py
  .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
  .venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q
  pnpm --dir web check
  ```

  Expected: all green. If a failure is unrelated to this diff, reproduce it on a detached worktree at `origin/main` and note it in the PR body.

- [ ] **Step 3: Commit, push, and open the PR ready.**

  ```bash
  git add changelog.d/chat-deck-preview.md docs/frontend-gates.md
  git commit -m "docs: changelog fragment for the chat deck preview"
  git push -u origin HEAD
  ```

  The PR body must include:
  - `Refs TEAG-24`.
  - The screenshot from Task 8.
  - The in-process-render decision and its trigger for moving it into a worker job.
  - The `ADR-FE-7` link.

  Then bind the PR through `ccd_pr` and arm the CI monitor. Do not arm auto-merge unless asked.

---

## Self-review notes

**Spec coverage:**

| Constraint | Where it is covered |
|---|---|
| ADR-FE-5 (no migration pulled forward) | Chat stays Jinja; the island is the recorded exception (Task 1). |
| §3 (one build) | Task 6 |
| §7.2 (no new legacy contract) | No new `static/js`/`static/css` file; edits only (Task 8). |
| §7.2 (typed endpoints) | Task 4 steps 4 and 6 |
| §9 (tokens and portals) | Mount carries `data-agnes-spa-portal` + `tailwindcss-preflight` (Task 8); brand tokens ride `island_tags` (Task 6). |
| §12 (security) | Untrusted-deck caps (Tasks 3 and 4); key-to-owner refs (Tasks 3 and 4); escaped names (Tasks 7 and 8). |
| §13 (accessibility) | Labelled controls, `aria-live` counter, focus return, keyboard paging (Task 7); `/chat` axe unchanged (Task 8). |

**Known limits, stated for the reviewer:**
- **Font substitution** still happens for fonts outside the added set.
- **Cache size.** The cache is bounded by deck count (200), not bytes. At 60 slides × ~300 KB the worst case is ~3.6 GB. If that matters on small disks, lower `MAX_CACHED_DECKS` or add a byte bound in `_prune`.
- **Multiple processes.** An API running several processes may render the same deck once per process. The atomic publish makes that harmless, only wasteful.
