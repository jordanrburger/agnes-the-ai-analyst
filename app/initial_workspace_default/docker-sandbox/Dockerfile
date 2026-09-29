# Agnes chat sandbox image. Runs claude-agent-sdk + the agnes CLI inside a
# local Docker container.
#
# Build (from the repo root):
#   docker build -t agnes-chat-sandbox:latest app/initial_workspace_default/docker-sandbox
# then set `chat.docker_image` in instance.yaml. See README.md here and
# docs/cloud-chat.md → "Docker provider (self-hosted)".
#
# Base: `python:3.13-slim`. What the runner actually depends on is a Debian
# userland with python3 + pip installing into /usr/local, which this gives
# directly.
#
# NOT baked in (deliberate trade-offs):
#   - `app/chat/runner.py` — staged per spawn (as a plain host write into the
#     bind-mounted session dir, so runner changes need no image rebuild).
#   - the `agnes` CLI wheel — staged per spawn from the server's own build so
#     the in-sandbox CLI version always matches the running server exactly.
#   - the user workspace — bind-mounted, not copied.
#   - firewall rules — egress policy is the Docker network
#     (`chat.docker_egress_mode`) plus the workspace PreToolUse hook.
FROM python:3.13-slim

# Marks the filesystem contract below. Bump when the contract changes so an
# operator can tell a stale image from a current one:
#   docker inspect -f '{{ index .Config.Labels "agnes.chat-sandbox.contract" }}' agnes-chat-sandbox:latest
# v2: added `matplotlib` to the pip install block below (charts) — an image
# still reporting "1" predates that dependency and cannot draw a chart.
# v3: added `python-pptx` / `python-docx` / `openpyxl` to the pip install
# block below (office-document skills) — an image still reporting "2" or
# earlier predates them and such a skill silently cannot work.
# v4: pinned `mcp` in the pip install block below to pyproject's range (and
# copied pyproject's `sqlglot` cap) — an image still reporting "3" or earlier
# resolved mcp 2.x through claude-agent-sdk's floor-only requirement, so its
# `agnes mcp` stdio server fails to import and the agent runs without any
# Agnes foundation or Universal-MCP passthrough tool.
# v5: added `jq` to the apt install below — the catalog-discovery rails the
# agent is handed are pipes through it, so on an image still reporting "4" or
# earlier every turn that follows one dies at `jq: command not found` (#2691).
# v6: added `libreoffice-impress` / `poppler-utils` to the apt install below
# (TEAG-26) — an agent authors a `.pptx` with `python-pptx` but had no way to
# look at what it built, so a deck that parses as valid OOXML could still
# render with an overflowing title or a stretched image with nobody noticing
# before delivery. `soffice --headless --convert-to pdf` + `pdftoppm -png`
# gives it the same self-review loop as the chart/document rules above; an
# image still reporting "5" or earlier predates both binaries.
# v7: added `libreoffice-writer` / `libreoffice-calc` to the apt install below
# (TEAG-220) — the same conversion binary (`soffice`) also drives `.docx`/
# `.xlsx` self-review, but only the Impress component was installed, so a
# `.docx` an agent authored with `python-docx` could not be converted for a
# visual check the same way a `.pptx` can. An image still reporting "6" or
# earlier has no Writer/Calc component and such a check silently fails.
LABEL agnes.chat-sandbox.contract="7"

# Node.js is required by claude-agent-sdk: it shells out to the
# `@anthropic-ai/claude-code` CLI for its MCP handshake, and without that
# binary the SDK fails with "Control request timeout: initialize".
# git: the optional marketplace bootstrap (`agnes refresh-marketplace
# --bootstrap`) clones plugin repos.
# jq: TWO surfaces hand the agent a piped catalog rail — the workspace
# CLAUDE.md (`agnes catalog --json | jq '.tables[] | select(.id=="<id>")'`)
# and the built-in `agnes-analyst` marketplace skill, which the workspace
# convergence lays into the sandbox as a plugin tree — so retiring one rail
# is NOT on its own a reason to drop this package. Same trap as
# matplotlib below, with an apt package instead of a pip one: the container
# has no root (the provider runs it as the host uid owning the session dir)
# and under `chat.docker_egress_mode: none` no route to the apt mirrors, so
# the agent cannot install it mid-turn. It just degrades to a worse discovery
# path, with one `command not found` line in the transcript as the only
# trace (#2691).
# libreoffice-impress / poppler-utils (TEAG-26): back the slide render-review
# loop the workspace CLAUDE.md teaches (`soffice --headless --convert-to pdf`
# then `pdftoppm -png`) so an agent can look at a `.pptx` it authored with
# python-pptx before delivering it. Same constraint as jq above — no root, no
# apt mirror under `chat.docker_egress_mode: none` — so this has to be baked
# in or the workflow can never run. `--no-install-recommends` keeps out the
# GUI/help-browser/Java deps, same as the main app image's own LibreOffice
# install (Dockerfile, for the unrelated ingest document converter).
# fonts-liberation rides along with them: without it, `--no-install-recommends`
# leaves only DejaVu/OpenSymbol, so LibreOffice substitutes a font for
# python-pptx's default Calibri theme on every conversion. Substituted glyphs
# have different widths, so the preview can wrap or overflow differently than
# the delivered deck actually will in Office — defeating the review it exists
# for. `fonts-liberation` is metric-compatible with Calibri/Cambria/Arial, same
# reason the main app image installs it for its own LibreOffice conversion.
# libreoffice-writer / libreoffice-calc (TEAG-220): the same `soffice`
# conversion the Impress component backs above also drives a `.docx`/`.xlsx`
# self-review, but only Impress was installed — an agent authoring a `.docx`
# with python-docx had no Writer component able to convert it, so the same
# review loop that catches an overflowing slide silently could not run for a
# document at all.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gnupg git jq libreoffice-impress libreoffice-writer libreoffice-calc poppler-utils fonts-liberation \
    && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

RUN npm install -g @anthropic-ai/claude-code

# claude-agent-sdk + the agnes CLI's *runtime dependency closure* — NOT the
# agnes package itself (staged per spawn, see above). cli/main.py imports every
# command module eagerly, so a missing dep breaks the whole `agnes` binary, not
# one subcommand. Keep in sync with the CLI-relevant entries of
# [project.dependencies] in pyproject.toml.
#
# `matplotlib` is the one entry here that the CLI never imports. It is baked in
# because the agent is asked to draw charts and had no way to obtain it: under
# `chat.docker_egress_mode: none`
# an in-sandbox `pip install matplotlib` cannot reach PyPI at all, and even on
# an open egress it is a slow download inside every session that wants a plot.
# Without it the agent improvises — the reported failure was an SVG written to
# `/tmp` and a user told to open a path that does not exist on their machine.
# The workspace CLAUDE.md pairs this with the delivery half of the rule: a
# chart is returned as inline SVG in the reply, never as a file.
#
# `python-pptx` / `python-docx` / `openpyxl` are the same story for a curated
# marketplace skill that authors a deck, a document or a workbook (#1977): the
# skill ships a `requirements.txt` naming them, and nothing installs it — a
# mid-turn `pip install` in front of the user at best, and under
# `chat.docker_egress_mode: none` no route to PyPI at all, so such a skill
# would simply never work. Baking them here is the only way it can. Costs
# roughly 6 MB of wheels (python-docx pulls in lxml); accepted since it buys
# every present and future office-document skill, not just one. Hand-
# maintained by deliberate choice, NOT derived from the requirements.txt files
# installed marketplace plugins actually ship: auto-baking whatever a curated
# plugin asks for would let publishing a plugin change what code runs,
# unreviewed, in every OTHER user's sandbox on their next spawn — a supply-
# chain lever this image must not hand a plugin author.
#
# `mcp` is pinned here although claude-agent-sdk already requires it: the
# SDK's requirement is a floor only, so left to it pip resolves mcp 2.x, which
# removed `mcp.server.fastmcp` — the module the `agnes mcp` stdio server
# (cli/mcp/server.py) is built on. That server is what the runner registers
# as the sandbox agent's `agnes` MCP server; when it dies at import Claude
# Code drops it without a word and the agent keeps only its built-in tools —
# no Agnes foundation tools, no Universal-MCP passthrough tools. Same range as
# pyproject; `tests/test_chat_answer_provenance_and_charts.py` keeps this pin
# (and every other pyproject-capped pin below) identical to pyproject's.
RUN pip install --no-cache-dir \
    "claude-agent-sdk>=0.2.87,<0.3.0" \
    "mcp>=1.28.1,<2" \
    "duckdb>=1.5.2" \
    "httpx>=0.27.0" \
    "pyyaml>=6.0" \
    "PyJWT>=2.13.0" \
    "typer>=0.12.0" \
    "rich>=13.0.0" \
    "filelock>=3.13,<4" \
    "pyarrow>=12.0.0" \
    "pandas>=2.0.0" \
    "numpy>=1.24.0" \
    "sqlglot>=30.17.0,<31.0.0" \
    "matplotlib>=3.8" \
    "python-pptx>=1.0" \
    "python-docx>=1.1" \
    "openpyxl>=3.1"

# --- Filesystem contract ----------------------------------------------------
# ChatManager pins the sandbox env (app/chat/manager.py::_spawn_runner):
#   HOME=/home/user            must exist and be writable
#   PATH=/usr/local/bin:/usr/bin:/bin
#   cwd  /work                 the bind-mounted session dir
# and the runner installs the staged wheel with `pip install --no-deps
# --break-system-packages` (no --user), so the console script has to land in
# /usr/local/bin.
#
# The world-writable modes are what make that work for ANY uid: the provider
# runs the container as the uid owning the bind-mounted session dir on the host
# (docker's standard answer to bind-mount ownership), which is almost never
# 1000. Everything here is a single-process, cap-dropped,
# no-new-privileges container with no setuid binaries and no root process to
# escalate to, so a writable /usr/local buys an attacker nothing they don't
# already have as the agent user.
RUN useradd --create-home --shell /bin/bash --uid 1000 user \
    && mkdir -p /work \
    && chmod 0777 /work /home/user \
    && chmod -R a+rwX "$(python3 -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')" /usr/local/bin

# Fallback only — the provider always passes an explicit non-root `user`.
USER user
WORKDIR /work
ENV HOME=/home/user \
    PYTHONUNBUFFERED=1

# No ENTRYPOINT/CMD: the container's command is the runner argv the manager
# builds (`python3 /work/runner.py --session-id …`), passed at create time.
