# Technický průvodce

> Jak je Agnes postavená, jak spolu její části mluví a kde se na ni napojit. Pro inženýry a hackathonové týmy: než začnete proti Agnes stavět nebo ji rozšiřovat, nahrajte Markdown zdroj této stránky svému coding agentovi.

**Jak stránku číst.** Stav k 2026-10-09; cesty, routy, příkazy CLI a názvy MCP nástrojů jsme ověřili proti commitu `9010741966`. Kód se mění: než se na nějakou cestu spolehnete, nechte ji svého agenta ověřit. Cesty k souborům jsou relativní ke kořeni repozitáře. `<your-agnes>` znamená host vaší instance, `$PAT` osobní přístupový token (personal access token). Štítky stavu: **Dostupné** (zapnuto ve výchozím stavu, může vyžadovat předpoklady), **Zapíná admin** (dodáno, ve výchozím stavu vypnuto), **Experimentální**.

Pro jednu komponentu vypíše `python3 scripts/c4.py show <id>`, co dělá, co používá a co používá ji (id jako `api`, `gateway`, `worker`, `scheduler`, `appState`, `coordination`). Model za tím je `docs/c4/MODEL.md`.

---

## 0. Začněte tady

### Rejstřík vnitřností funkcí

Tahle stránka popisuje sdílené mechanismy. Každá stránka funkce má vlastní vývojářskou část s tím, co je specifické jen pro ni; když pracujete na jedné funkci, začněte tam.

| Stránka funkce | Co popisuje její vývojářská část | Kde začít v kódu |
|---|---|---|
| [Ptejte se Agnes → Jak to funguje](p01-ask-agnes#how) | jeden chatový tah od začátku do konce, broker, sdílené chaty (co-drive) a průnik jejich oprávnění, příklad přes REST | `app/chat/manager.py`, `app/api/chat.py` |
| [Firemní data a přístup → Jak to funguje](p02-trusted-data#how) | kontrakt extract.duckdb, režimy dotazů, cenové pojistky podle enginu, tabulky jen na serveru a filtrované snapshoty | `src/orchestrator.py`, `src/remote_engines.py`, `app/api/query.py` |
| [Metriky a byznysové definice → Jak to funguje](p03-trusted-numbers#how) | projekce sémantické vrstvy, validace dotazů a její varování (jen doporučující), adaptéry zdrojů | `src/semantic/`, `src/semantic/adapters/`, `src/semantic_validation.py` |
| [Firemní znalosti → Jak to funguje](p04-company-knowledge#how) | dvě úložiště paměti, dvě generace firemní paměti, vytěžování paměti, kolekce dokumentů, extrakce znalostního grafu, SharePoint | `src/corporate_memory/`, `app/api/collections.py`, `app/api/graph.py`, `app/api/memory_mining.py`, `connectors/sharepoint/` |
| [Agenti, kteří pracují za vás → Jak to funguje](p05-agents#how) | výsledné oprávnění agenta, záznamy běhů a důvody ukončení, lhůta pro start, trvalé běhy, delegace, podepsané spouštěče, přepínače | `app/api/agent_runtime.py`, `src/agent_runs.py`, `app/api/agent_triggers.py` |
| [Publikujte a spolupracujte → Jak to funguje](p06-artifacts#how) | verze a head, čtecí host, živá data, komentáře, formuláře a agenti, přepínače | `src/artifacts/service.py`, `app/api/artifacts*.py` |
| [Datové aplikace → Jak to funguje](p07-data-apps#how) | registr a nasazení, izolace na vlastní subdoméně, datová identita vlastníka a diváka, tabulky patřící aplikaci | `src/data_apps/`, `services/apps_runner/`, `app/api/data_apps*.py` |
| [Skills a pluginy → Jak to funguje](p08-skills-and-plugins#how) | zdroje marketplace, jeden marketplace pro každého, model Library, stavy kontroly ve Store | `app/library_model.py`, `app/api/store.py`, `src/marketplace.py` |
| [Připojte své nástroje → Jak to funguje](p09-your-tools#how) | MCP konektor, CLI, nastavení Claude Code a Codexu, odchozí provoz | `app/api/mcp/foundation_tools.py`, `cli/` |
| [Řízení, soukromí a náklady → Jak to funguje](p10-governance#how) | identita a přístup, omezená identita agenta, přístupové politiky tabulek, broker, auditní záznamy, řízení vytěžování paměti | `app/auth/access.py`, `src/access_policy.py`, `src/audit_events.py`, `app/api/broker.py` |
| [Agenti, kteří umí platit → Jak to funguje](p11-agent-wallet#how) | platební protokol, nákupy přes broker, limity peněženky, účetní kniha, Purchased Access | `src/wallet/`, `src/repositories/wallet_pg.py` |

### Dvě cesty, jak hackovat

| | **Stavět nad Agnes** | **Měnit samotnou Agnes** |
|---|---|---|
| Co vytvoříte | skript, klienta, bota, workflow přes MCP, artefakt nebo datovou aplikaci, která používá běžící instanci | nový konektor, endpoint, job, stránku nebo funkci uvnitř tohoto repozitáře |
| Co potřebujete | URL instance, účet na ní a osobní přístupový token (PAT) | klon repozitáře, Docker (nebo Python 3.11+) a Postgres pro jakýkoli nový app state |
| Povrchy | REST `/api/*`, agentní API `/api/v1/*`, MCP `/api/mcp/http`, CLI `agnes`, artefakty, datové aplikace (sekce 7) | všechno v sekcích 1–9 plus domácí pravidla v sekci 10 |
| Domácí pravidla | žádná — jste klient | všechna (sekce 10), hlídá je review i CI |
| Začněte | startovním projektem níže | dokumentem `docs/local-development.md`, pak startovním projektem proti lokální instanci |

**Stavíte nad Agnes.** Požádejte admina o účet, jednou se přihlaste v prohlížeči, vytvořte si token (viz startovní projekt) a nasměrujte CLI na instanci přes `AGNES_SERVER` a `AGNES_TOKEN`. Dosáhnete přesně na to, co mají povoleno vaše skupiny (sekce 8).

**Měníte samotnou Agnes.** `make local-dev` spustí Docker stack s `LOCAL_DEV_MODE=1`: jste přihlášení jako `dev@localhost` s právy admina a nepotřebujete `.env`, OAuth ani SMTP (`docs/local-development.md`). Tento stack drží app state ve zmrazeném DuckDB backendu, takže funkce jen pro Postgres (artefakty, běhy agentů, cokoli nového) odpoví `501 requires_postgres_backend`. Pro ně spusťte Agnes nad Postgresem: výchozí `docker compose up` zahrne Postgres side-car, jakmile v `.env` nastavíte `POSTGRES_PASSWORD` (`docs/QUICKSTART.md` → Docker Deployment), nebo nastavte `DATABASE_URL` pro nativní `uvicorn app.main:app --reload`. Při nativní instalaci ve venv použijte `uv pip install ".[dev,server,extraction,session-analysis]"` (`CLAUDE.md` → Development). Před pushem spusťte jen impacted lane testů; zbytek obstará CI.

### Dokumenty k nastavení

Všechny cesty existují v commitu `9010741966`:

- `docs/local-development.md` — `make local-dev`, obejití přihlášení ve vývojovém režimu, co se nesimuluje.
- `docs/QUICKSTART.md` — nativní instalace, Docker s Postgresem, postup analytika s CLI.
- `docs/HEADLESS_USAGE.md` — osobní přístupové tokeny pro skripty a CI, `agnes auth status` / `whoami`.
- `docs/api-reference.md` — reference REST API (živá verze je na `/docs` každé instance).
- `CONTRIBUTING.md` — sync-mapa: které povrchy se musí měnit společně, testovací lanes.
- `CLAUDE.md` — domácí pravidla a vývojové příkazy.

### Startovní projekt: zavolejte agenta ze skriptu

**Co postavíte.** Shellový skript, který se přes agentní API zeptá jednoho z vašich agentů a pak si přečte zaznamenaný běh. V repozitáři se nic nemění; funguje proti každé instanci, kde platí předpoklady, i proti lokální.

**Předpoklady.**

| Co je potřeba | Stav na výchozí instanci | Jak to získat | Když chybí |
|---|---|---|---|
| URL instance a přihlášení v prohlížeči | — | od admina | — |
| Profily agentů (`agent_profiles`) | Dostupné (zapnuto) | vypínač pro provozovatele, v `/admin/server-config` ho změnit nejde | každé volání `/api/v1/agents*`: `403 {"kind": "agent_profiles_disabled"}` |
| Cloudový chat (`chat.enabled`) | Zapíná admin | admin v `/admin/server-config`; projeví se po restartu. Chatového providera (výchozí `kai-agent`, nebo `docker`) a klíč k poskytovateli AI nastavuje provozovatel | `503 chat_disabled` |
| Grant na cloudový chat | ve výchozím stavu žádný (admin projde) | admin v `/admin/access` přidělí jedné z vašich skupin zdroj `chat` / `chat` | `403 chat_access_denied` |
| App state v Postgresu | výchozí u nových instalací v Dockeru | provozovatel | odpověď přijde, ale běh se nezaznamená (chybí `run_id`, `/runs` nefunguje) |
| Osobní přístupový token s plným rozsahem (full-surface) | — | `/me/profile` → **Personal Authentication Tokens**; token se zobrazí jen jednou | `401` |

K tokenům: `POST /auth/tokens` (a tedy i `agnes auth token create`) vyžaduje interaktivní přihlášení, takže CLI přihlášené samo přes PAT dostane `403 interactive_session_required`; token vytvořte v prohlížeči. `agnes auth login` uloží token s rozsahem stack, který stačí na čtení agentů a na dotazy, ne na změnu nastavení agenta.

**Krok 1 — vytvořte agenta.** Na stránce `/agents` vytvořte agenta (třeba „Hello agent“) s krátkou instrukcí. Vytvoření agenta vyžaduje interaktivní přihlášení; s PAT odpoví `POST /api/v1/agents` kódem `403 interactive_session_required`.

**Krok 2 — zjistěte jeho slug.**

```bash
export AGNES=https://<your-agnes>
export PAT=<your-token>
curl -s -H "Authorization: Bearer $PAT" "$AGNES/api/v1/agents" | jq '.data[] | {id, slug, name}'
```

Očekávaný výsledek: `{"data": [{"id": "…", "slug": "hello-agent", "name": "Hello agent", …}], "has_more": false, "next_cursor": null}`. Slug je jedinečný v rámci vlastníka; při shodě jmen se připojí `-2`, `-3`.

**Krok 3 — zeptejte se ho.**

```bash
curl -s -X POST "$AGNES/api/v1/agents/hello-agent/responses" \
  -H "Authorization: Bearer $PAT" -H 'Content-Type: application/json' \
  -H "Idempotency-Key: starter-$(date +%s)" \
  -d '{"input": "In one sentence, what can you help me with?", "timeout_s": 120}'
```

Očekávaná odpověď `200`:

```json
{"answer": "…", "session_id": "…", "response_id": "…", "usage": {…}, "agent_config_hash": "…", "request_id": "…"}
```

`timeout_s` se omezí na 1–600 sekund (výchozí 120). Pokud tah trvá déle, dostanete místo toho `202 {"job_id": "…", "run_id": "…"}`; tah dál běží a `GET $AGNES/api/v1/jobs/<job_id>` vrací `{"id", "status", "result", "error", "session_id", "created_at", "finished_at"}`, kde `status` postupuje `queued` → `in_progress` → `completed` nebo `failed`. S `"background": true` dostanete `202` hned.

**Krok 4 — prohlédněte si běh.**

```bash
curl -s -H "Authorization: Bearer $PAT" "$AGNES/api/v1/agents/hello-agent/runs?limit=1" | jq '.data[0]'
```

Očekávaný výsledek: běh s `"id": "run_…"`, `"trigger_kind": "api"` (každé volání s PAT je `api`), `"status": "succeeded"` a dále `session_id`, `usage`, `cost_usd`, `started_at`, `finished_at`, `duration_ms`. `GET …/runs/<run_id>` přidá i `prompt`. Totéž v CLI: `agnes agent ask hello-agent "…"`, `agnes agent runs hello-agent`, `agnes agent run show hello-agent <run_id>`.

**Dvě chyby, na které narazíte.**

- `403 {"detail": {"code": "chat_access_denied"}}` — vaše skupiny nemají grant na cloudový chat. Jiný token nepomůže; požádejte admina o grant `chat`.
- `503 {"detail": {"code": "chat_disabled"}}` — proces, který volání přijal, nemá zapnutý cloudový chat. Admin zapne `chat.enabled` a instance se restartuje.

Může přijít i `404 agent_not_found` (špatný slug, nebo agent, který není váš ani s vámi sdílený), `429 concurrency_cap` (příliš mnoho otevřených sezení) nebo `409 idempotency_key_in_flight` (požadavek se stejným `Idempotency-Key` ještě běží).

**Ověření.** Běh uvidíte na stránce `/agents` v části **Runs** daného agenta a volání najdete v auditním logu jako `agent.invoke`.

**Úklid.** Agenta smažte na `/agents` (mazání vyžaduje interaktivní přihlášení a zároveň odvolá tokeny agenta). Token odvolejte na `/me/profile` nebo příkazem `agnes auth token revoke <name>`.

**Varianta: agentní token.** Pokud má klient dostat jen oprávnění tohoto agenta, nastavte všechny čtyři režimy scope agenta (pluginy, připojení, tabulky, paměť) na `selected` a pak vydejte agentní PAT z přihlášeného prohlížeče: `POST /api/v1/agents/{agent_id}/tokens` s `{"name": "…", "expires_in_days": 30}` vrátí token jen jednou. Agentní PAT dosáhne jen na `/api/v1/agents/`, `/api/v1/sessions/`, `/api/v1/jobs/` a několik rout peněženky a jen na svého agenta (jinak `403 agent_pat_wrong_agent`). Pro agenta v režimu `all` skončí vydání chybou `403 agent_not_selected_mode`.

---

## 1. Systémový kontext

Agnes je self-hosted AI harness. Na jedné straně stojí datové zdroje organizace a poskytovatelé LLM, na druhé lidé, agenti a klientské aplikace. Agnes extrahuje data do DuckDB, hlídá, kdo smí vidět co, spouští agentní sezení v sandboxu bez jakýchkoli přihlašovacích údajů uvnitř a vše vystavuje přes REST, MCP, CLI a webové stránky.

```diagram
title: Kdo do Agnes přichází
kind: context
nodes: Analytik (CLI + Claude Code); Business uživatel nebo administrátor (prohlížeč); MCP klienti; Klientská aplikace (PAT + webhooky); Slack / Telegram / Jira / Twilio; Agnes (Caddy, api, gateway, worker, scheduler)
edges: Analytik -> Agnes (Caddy, api, gateway, worker, scheduler): manifest, parquet, query (PAT); Business uživatel nebo administrátor -> Agnes (Caddy, api, gateway, worker, scheduler): web, chat (cookie); MCP klienti -> Agnes (Caddy, api, gateway, worker, scheduler): /api/mcp/http nebo /api/mcp/sse; Klientská aplikace -> Agnes (Caddy, api, gateway, worker, scheduler): agentní API /api/v1; Slack / Telegram / Jira / Twilio -> Agnes (Caddy, api, gateway, worker, scheduler): podepsané webhooky, boti
caption: Všechno vchází jedním image přes HTTPS: analytici s PAT, prohlížeče se session cookie, MCP klienti přes /api/mcp/http (OAuth) nebo /api/mcp/sse (PAT).
```

```diagram
title: Co běží vedle Agnes
kind: context
nodes: Agnes (Caddy, api, gateway, worker, scheduler); Chatové prostředí (turn engine kai-agent se sandboxem E2B, nebo Docker); Postgres (app state); Redis (koordinace); Extrakty + analytická DuckDB/DuckLake; Object store (S3-kompatibilní)
edges: Agnes (Caddy, api, gateway, worker, scheduler) -> Chatové prostředí: spuštění pro každé sezení; Chatové prostředí -> Agnes (Caddy, api, gateway, worker, scheduler): broker, jen tickety; Agnes (Caddy, api, gateway, worker, scheduler) -> Postgres: app state (SQL); Agnes (Caddy, api, gateway, worker, scheduler) -> Redis: leasy, pub/sub, tickety; Agnes (Caddy, api, gateway, worker, scheduler) -> Extrakty + analytická DuckDB/DuckLake: přestavba views; Agnes (Caddy, api, gateway, worker, scheduler) -> Object store: zrcadlo parquetů, bloby artefaktů
caption: Sandbox se ven dostane jen přes broker.
```

```diagram
title: Kam Agnes sahá ven
kind: context
nodes: Agnes (Caddy, api, gateway, worker, scheduler); Datové zdroje (Keboola, BigQuery, Databricks, Snowflake, SharePoint, Jira, upstream MCP servery); Poskytovatelé LLM (Anthropic, Vertex, OpenAI-kompatibilní); Poskytovatelé identity (Google, Microsoft Entra, OIDC); Git repozitáře marketplace
edges: Agnes (Caddy, api, gateway, worker, scheduler) -> Datové zdroje: extrakce, remote dotazy; Agnes (Caddy, api, gateway, worker, scheduler) -> Poskytovatelé LLM: broker doplní klíč; Agnes (Caddy, api, gateway, worker, scheduler) -> Poskytovatelé identity: přihlášení, synchronizace skupin; Agnes (Caddy, api, gateway, worker, scheduler) -> Git repozitáře marketplace: noční klon
caption: Data, modely a identity zůstávají za Agnes; konektory extrahují nebo posílají remote dotazy a broker doplní skutečný klíč k modelu.
```

Všechno níže určují dvě skutečnosti. Zaprvé **jeden image, jeden entrypoint** (FastAPI/Uvicorn, `app/main.py`) obsluhuje všechny role. Zadruhé stejný kód běží na spravované cloudové flotile i na infrastruktuře zákazníka (on-prem parita), takže každá platformní závislost jde přes přenositelný šev: Postgres, overlay `instance.yaml`, vault, S3-kompatibilní object storage (`src/object_store.py`), koordinační backend (`app/coordination/`) a LLM klient nezávislý na poskytovateli (`connectors/llm/`).

## 2. Jeden image, tři role

`AGNES_ROLE` (lze oddělit čárkou) určuje, které roviny proces spouští: `api`, `gateway`, `worker`, nebo všechny tři (výchozí). Viz `app/roles.py` (enum `Role`: `api`, `gateway`, `worker`).

- **Každý router a middleware je připojený v každé roli.** Role řídí jen práci na pozadí: smyčka workeru běží v roli `worker`; `ChatManager` (živé chatové a agentní sezení) vzniká v roli `gateway`; WebSocket notifikací odpovídá jen v roli `gateway`.
- **api** — REST routery, serverem renderované stránky, shell React SPA (`app/web/spa.py`, routy ve `web/spa-routes.json`), MCP servery, čtecí host Artifacts, proxy datových aplikací (každá aplikace běží na vlastní subdoméně; servírování přes `/apps/<slug>` na hlavní doméně je ve výchozím stavu odmítnuto, viz oddíl 7).
- **gateway** — `ChatManager` (`app/chat/manager.py`), pumpa tahů, rámce WebSocket/SSE, Slack a hlas.
- **worker** — trvalé joby s leasem a heartbeatem (sekce 5). Druhá compose služba `extraction-worker` je tentýž worker jen s lane `extraction`.
- **scheduler** — `services/scheduler/__main__.py`, sidecar bez přístupu k databázi. V daných intervalech volá REST (`POST /api/jobs`, `/api/admin/run-*`, `/api/v1/agents/run-due`) a ověřuje se tokenem `SCHEDULER_API_TOKEN`.
- **apps-runner** — `services/apps_runner/`, jediný kontejner s Docker socketem. Vytváří, probouzí a uspává kontejnery datových aplikací a s Docker providerem i chatové sandboxy.

```diagram
title: Směrování požadavků mezi rolemi
kind: layers
nodes: Caddy; scheduler; api repliky; gateway; apps-runner
edges: Caddy -> gateway: chat, notifikace, Slack; Caddy -> api repliky: všechno ostatní; scheduler -> api repliky: REST podle rozvrhu; gateway -> apps-runner: sandboxy (Docker provider)
caption: Caddy posílá /api/chat/*, /api/notifications/ws a /api/slack/* do gateway a všechno ostatní do api replik. Scheduler jen volá REST.
```

```diagram
title: Koordinace mezi rolemi
kind: layers
nodes: api repliky; gateway; worker (a extraction-worker); Postgres (fronta jobů); Redis (koordinace)
edges: api repliky -> Postgres: zařazení jobu + NOTIFY; gateway -> Postgres: agentní joby; worker -> Postgres: claim, heartbeat; api repliky -> Redis: tickety, pub/sub; gateway -> Redis: lease chat:{id}, chat-out; worker -> Redis: notify:{user}
caption: Workery si joby berou přes SKIP LOCKED; gateway drží routovací lease pro každý chat a zapisuje stream chat-out. Jeden proces spouští všechny tři role s koordinací v paměti; rozdělení rolí přidává Redis, Postgres a směrování v Caddy podle cesty.
```

**Topologie.** Jeden proces (`docker-compose.yml`: `app` se všemi rolemi + `scheduler`, volitelně `caddy`, `extraction-worker`, `apps-runner`, egress proxy, `telegram-bot`) používá koordinaci v paměti. `docker-compose.postgres.yml` přidá Postgres a jednorázový `migrate`. Rozdělení rolí (`docker-compose.mtier.yml`) běží se dvěma api replikami, gatewayí, workerem, Redisem a Caddy (`deploy/caddy/Caddyfile.mtier` posílá `/api/chat/*`, `/api/notifications/ws` a `/api/slack/*` na gateway). `app/startup_guards.py` odmítne víceprocesovou topologii, pokud app state není v Postgresu, sdílená tajemství nejsou explicitní a koordinace neběží na Redisu.

## 3. Datová rovina

### Kontrakt extract.duckdb

Každý datový zdroj vyrábí stejný výstup a to je celý kontrakt konektoru:

```
/data/extracts/{source_name}/
├── extract.duckdb     ← tabulka _meta + views
└── data/*.parquet     ← jen local a materialized tabulky
```

`_meta(table_name, description, rows, size_bytes, extracted_at, query_mode)` je povinná. Volitelná tabulka `_remote_attach(alias, extension, url, token_env)` dovolí remote views odkazovat na rozšíření DuckDB (BigQuery, Keboola); přihlašovací údaje se do souboru nikdy neukládají. Název zdroje musí být bezpečný identifikátor (bez pomlček).

### Režimy dotazů

| `query_mode` | Kde data leží | Kdo dotaz vykoná |
|---|---|---|
| `local` | parquet na serveru i na notebooku analytika | lokální DuckDB po `agnes pull` |
| `materialized` | parquet vyrobený serverem z SQL registrovaného adminem | stejně jako local |
| `remote` | zůstávají u zdroje (BigQuery, Databricks, Snowflake) | při každém dotazu u zdroje, s pojistkou podle enginu |

Jiné režimy dotazů nejsou. Jak se tabulka `local` aktualizuje, je samostatná otázka: dávkovým stahováním podle rozvrhu (Keboola), nebo webhooky, které parquet průběžně přepisují (Jira zapisuje své tabulky jako `local`, `connectors/jira/extract_init.py`, a pak volá `rebuild_source`).

`server_only=true` je nezávislý příznak: tabulku lze dotazovat na serveru a její sdílený soubor se nikdy nedistribuuje. `agnes pull` přesto může stáhnout snímek vhodné tabulky chráněné access policy, filtrovaný pro volajícího a omezený velikostí (`cli/lib/pull.py`).

**Remote enginy.** `src/remote_engines.py` rozhoduje, který engine remote dotaz vykoná, a odmítne dotaz, který zasahuje do dvou (`remote_cross_engine_unsupported`). BigQuery má strop skenu přes dry-run a push-down (`app/api/query.py`); Databricks dry-run nemá, proto omezuje vrácené bajty a oříznutý výsledek odmítne (`connectors/databricks/remote.py`).

### Tok synchronizace

```diagram
title: Synchronizace dat: obnova
kind: layers
nodes: Scheduler nebo admin; tabulka jobs; worker (heavy lane); Konektor; Strom extraktů; SyncOrchestrator; Analytika (DuckDB nebo DuckLake)
edges: Scheduler nebo admin -> tabulka jobs: job data-refresh; tabulka jobs -> worker (heavy lane): NOTIFY agnes_jobs, claim; worker (heavy lane) -> Konektor: extrakce; Konektor -> Strom extraktů: extract.duckdb + parquet, atomicky; worker (heavy lane) -> SyncOrchestrator: rebuild() pod mutexem; SyncOrchestrator -> Analytika: ATTACH, views, md5
caption: Synchronizace je job ve frontě: POST /api/jobs nebo /api/sync/trigger zařadí data-refresh. Konektory publikují atomicky; orchestrátor připojí extrakty jen pro čtení, vytvoří hlavní views a zapíše md5 do sync_state.
```

```diagram
title: Synchronizace dat: výdej
kind: layers
nodes: worker; Analytika (DuckDB nebo DuckLake); Zrcadlo v object store; /api/query; /api/sync/manifest; agnes pull (notebook)
edges: worker -> Zrcadlo v object store: distribution-mirror (light lane); Analytika -> /api/query: SQL, RBAC + politiky; Analytika -> /api/sync/manifest: md5 po tabulkách; /api/sync/manifest -> agnes pull (notebook): jen změněné parquety
caption: SQL na serveru čte jednu sadu views pod RBAC a politikami; analytici stahují jen to, co se změnilo.
```

- `POST /api/sync/trigger` jen zařadí `data-refresh`; spouští ho worker.
- `SyncOrchestrator` (`src/orchestrator.py`): `rebuild()` projde strom extraktů, každý `extract.duckdb` připojí read-only, vytvoří hlavní views a aktualizuje `sync_state`; `rebuild_source(name)` udělá jeden zdroj (Jira webhook, MCP materializace). Souběh hlídá zámek v procesu plus advisory lease v Postgresu.
- Analytický backend: `legacy` (přestaví dočasnou DuckDB a atomicky ji prohodí) nebo `ducklake` (katalog v Postgresu, copy-ingest po zdrojích).
- Distribuce: `GET /api/sync/manifest` vrátí tabulky volajícího (filtrované přes RBAC a datové balíčky) s md5 a, pokud je objekt v zrcadle, krátkodobé podepsané URL. `agnes pull` stáhne změněné parquety a přestaví lokální views. Za Caddy se parquet servíruje rovnou z disku po volání `forward_auth` na `GET /api/data/{table_id}/check-access`.
- Dotaz na serveru: `POST /api/query` s `{"sql": "...", "limit": 1000}`. Jen SELECT, RBAC tabulek podle jmen v dotazu, řádkové a sloupcové access policies dosazené podle volajícího.

## 4. App state

- **Kanonický je Postgres.** DuckDB backend pro app state (`system.duckdb`) je zmrazený: existující páry repozitářů DuckDB↔Postgres se udržují, dokud nebudou smazány, ale nic nového tam nepřibývá. Analytické DuckDB, `extract.duckdb` a rozšíření DuckDB se to netýká.
- **Volba backendu**: je-li nastaveno `DATABASE_URL` → Postgres (SQLAlchemy 2.0, engine v `src/db_pg.py`, modely v `src/models/`); jinak DuckDB.
- **Továrna repozitářů**: `src/repositories/__init__.py` drží deklarativní `_REGISTRY`; volající vždy používají továrny jako `users_repo()`, `jobs_repo()`, `agents_repo()`, `audit_repo()`. Repozitář nikdy neinstancujte přímo (hlídá `tests/test_backend_split_guard.py`).
- **Recept na novou funkci s app state**: (1) SQLAlchemy model a `Base.metadata` v `src/db_pg.py`; (2) Alembic revize v `migrations/versions/` (její id doplněné do `migrations/shipped_revision_ids.txt`); (3) jen `src/repositories/<name>_pg.py`; (4) položka `_REGISTRY` jen pro Postgres; (5) na instanci s DuckDB vyhodí rozlišení repozitáře `RequiresPostgresBackend` a aplikace z toho udělá `501 {"error": "requires_postgres_backend"}`. Celý recept: `docs/migrations.md`.
- **Migrace** běží v procesu při startu a v jednorázovém kontejneru `migrate`.
- **Co tam žije**: uživatelé, skupiny, členství, granty, registr tabulek, stav synchronizace, joby, chatová sezení a zprávy, agenti a jejich scope, běhy, triggery, webhooky a paměti, hashe PAT, tickety brokeru, účetní knihy spotřeby LLM, artefakty, MCP zdroje a registr nástrojů, datové aplikace, vault (`system_secrets`), audit log.

## 5. Asynchronní práce: joby, lanes, scheduler, koordinace

### Trvalá fronta jobů

Frontou je tabulka `jobs` (`jobs_repo()`). Worker si job vezme přes `SELECT … FOR UPDATE SKIP LOCKED` a dostane čerstvý lease token; posílá heartbeat; reaper vrací do fronty joby s prošlým leasem a pozdní zápis z prošlého slotu token odmítne. Na Postgresu zařazení jobu vyšle `NOTIFY agnes_jobs` a workery poslouchají přes `LISTEN` (`app/worker/wakeup.py`); polling zůstává jako záchranná síť. Handler je obyčejná synchronní funkce spuštěná ve vlákně; dostane payload a vrátí `None` nebo slovník s výsledkem; výjimka znamená opakování až do `max_attempts` daného druhu. Druhy jobů se registrují v `app/worker/kinds.py::register_all_kinds()` jako položky `JobKind` (`app/worker/registry.py`).

```diagram
title: Fronta jobů a lanes
kind: flow
nodes: api (POST /api/jobs, /api/sync/trigger); gateway (agent_response, agent_run); scheduler; tabulka jobs (Postgres); heavy lane (1); light lane (2); agent lane (4); extraction lane (1–24); interactive lane (2)
edges: api -> tabulka jobs: zařazení + NOTIFY; gateway -> tabulka jobs: agentní joby; scheduler -> api: REST podle rozvrhu; tabulka jobs -> heavy lane: data-refresh, jira-refresh, analytics-rebuild; tabulka jobs -> light lane: distribution-mirror, marketplaces-sync, doručování webhooků a artefaktů, corporate-memory; tabulka jobs -> agent lane: agent_response, agent_run; tabulka jobs -> extraction lane: corpus-extraction, sharepoint-facts-extraction; tabulka jobs -> interactive lane: sharepoint-folder-reindex
caption: Jedna tabulka, několik lanes s pevnou souběžností, takže dlouhá extrakce nikdy nezablokuje doručení webhooku.
```

Lanes (`app/worker/runtime.py`, volí se přes `AGNES_WORKER_LANES`): `heavy` (souběžnost 1), `light` (2), `agent` (4), `extraction` (výchozí 1, rozsah 1–24). Výchozí lanes jsou heavy, light a agent. Spuštění extraction lane přidá i lane `interactive` (2). Agentní druhy jobů se registrují jen v procesu, který zároveň provozuje `ChatManager`.

Ruční zařazení (admin): `POST /api/jobs` s `{"kind": "...", "payload": {...}, "idempotency_key": "..."}` → 202; `GET /api/jobs/{id}`; CLI `agnes admin jobs enqueue|list|show`; MCP `admin_job_enqueue`, `admin_jobs_list`, `admin_job_get`. Neznámý druh vrátí 400 se seznamem registrovaných druhů. `agent_run` takto zařadit nejde — spouští se přes agentní API.

### Koordinační backend

`app/coordination/base.py::CoordinationBackend` má dvě implementace: v paměti (výchozí, jeden proces) a Redis (`coordination.backend` / `AGNES_COORDINATION_BACKEND`). Primitiva: klíč-hodnota s TTL (`kv_set`, `kv_get`, `kv_delete` — get-and-delete dává jednorázové tickety), čítače (`incr`), leasy (`lease_acquire`, `lease_renew`, `lease_release`) a pub/sub (`publish`, `subscribe`) plus omezené streamy. Leasy jobů tu nejsou; ty žijí v tabulce `jobs`.

Klíče, na které narazíte: `chat:{id}` (která replika gatewaye vlastní živé sezení), `chat-out:{id}` (stream pro přehrání rámců), `chat-in:{id}` (příkazy přeposílané vlastnící replice), `notify:{user}` (rozesílání notifikací), leader leasy pro Telegram poller a Slack Socket Mode, čítače brokeru pro jednotlivé tahy a cache měsíčního rozpočtu.

### Notifikace

Producenti volají `app/notifications.py::publish_notification(user, payload)`. Ta uloží řádek do inboxu a publikuje na `notify:{user}`. Spotřebitelé: WebSocket `/api/notifications/ws` (jen role gateway; první zpráva ověřuje), REST `GET /api/notifications`, `GET /api/notifications/unread-count`, `POST /api/notifications/read-all`, `POST /api/notifications/{id}/read`, MCP `notifications_list`, CLI `agnes notifications`, plus kanály Telegram, Slack a e-mail.

## 6. Agentní runtime

**Stav.** Profily agentů: **Dostupné** (`agent_profiles` je ve výchozím stavu zapnuté; vypínač pro provozovatele, v `/admin/server-config` ho změnit nejde). Samotný cloudový chat: **Zapíná admin** (`chat.enabled` je ve výchozím stavu vypnuté; výchozí provider je `kai-agent`); bez něj agent neodpoví. Příchozí triggery: **Zapíná admin** (`agents.inbound_triggers.enabled`; nastavuje provozovatel, v `/admin/server-config` to změnit nejde).

### Profily agentů

Pojmenovaný agent s omezeným rozsahem (scope) nad vlastním stackem svého vlastníka. Stránka builderu `/agents`, CLI `agnes agent …`, správcovské API pod `/api/v1/agents` (`app/api/agents_admin.py`). Přihlášení se liší podle operace:

| Operace | Routa | Přijatý přihlašovací údaj | Kdo |
|---|---|---|---|
| Seznam agentů | `GET /api/v1/agents` | session, nebo uživatelský PAT (rozsah all i stack) | vlastní a sdílení agenti |
| Detail agenta | `GET /api/v1/agents/{agent_id}` | session, nebo uživatelský PAT (rozsah all i stack) | vlastník, příjemce sdílení (čtení), admin (čtení) |
| Vytvoření | `POST /api/v1/agents` | jen interaktivní session | kdokoli |
| Úprava nastavení | `PUT /api/v1/agents/{agent_id}` | session, nebo uživatelský PAT s rozsahem all | vlastník |
| Nahrazení grantů scope | `PUT /api/v1/agents/{agent_id}/scope` | jen interaktivní session | vlastník |
| Vydání agentního PAT | `POST /api/v1/agents/{agent_id}/tokens` | jen interaktivní session | vlastník; všechny čtyři režimy scope musí být `selected` |
| Smazání | `DELETE /api/v1/agents/{agent_id}` | jen interaktivní session | vlastník; výchozího agenta smazat nelze |
| Smazání adminem | `DELETE /api/admin/agents/{agent_id}` (`app/api/admin_agents.py`) | admin | kterýkoli agent kromě výchozího a agentů platformy (vlastněných systémem) |
| Odvolání tokenů adminem | `POST /api/admin/agents/{agent_id}/revoke-tokens` | admin | kterýkoli agent |

Agentní PAT a všechny omezené identity jsou na všech správcovských routách výše odmítnuty. Kdo není vlastník, admin ani příjemce sdílení, dostane `404`, takže se nedozví ani to, že agent existuje. Admin smí cizího agenta číst, ale při změně nebo vydání tokenu dostane `403`; výjimkou je několik systémových profilů, které admin spravovat smí. Routy jen pro session odpovídají na PAT kódem `403 interactive_session_required`.

Efektivní oprávnění = granty vlastníka ∩ scope agenta, vynucované při každém požadavku přes omezený `AgentPrincipal` (`app/auth/session_principal.py`, resolver `src/agent_scope_intersection.py::resolve_agent_authority`). Podrobnosti včetně jediné výjimky jsou v sekci 8.

### Životní cyklus chatového tahu

```diagram
title: Chatový tah (webový chat)
kind: sequence
nodes: Prohlížeč; api/gateway; Koordinace (Redis); ChatManager; Sandbox (runner + relay); Broker; Poskytovatel LLM; Agnes REST/MCP (v procesu)
edges: Prohlížeč -> api/gateway: POST /api/chat/sessions; api/gateway -> ChatManager: vytvoření řádku sezení; Prohlížeč -> api/gateway: POST /api/chat/sessions/{id}/ticket; api/gateway -> Koordinace (Redis): jednorázový ticket (kv_set); Prohlížeč -> ChatManager: WS /api/chat/sessions/{id}/stream?ticket=&last_seq=; ChatManager -> Koordinace (Redis): spotřeba ticketu, lease chat:{id}; ChatManager -> Sandbox (runner + relay): příprava workspace, spuštění, předání ticketů brokeru; Prohlížeč -> ChatManager: rámec user_msg; Sandbox (runner + relay) -> Broker: POST /api/broker/anthropic (ticket); Broker -> Poskytovatel LLM: kontrola modelu a rozpočtu, doplnění skutečného klíče; Sandbox (runner + relay) -> Broker: /api/broker/agnes-mcp nebo agnes-api (volání nástroje); Broker -> Agnes REST/MCP (v procesu): přehrání pod čerstvým identity JWT, RBAC živě; ChatManager -> Koordinace (Redis): rámce se seq do chat-out:{id}; ChatManager -> Prohlížeč: token, tool_call, tool_result, done
caption: Prohlížeč nikdy nemluví se sandboxem; sandbox nikdy nedrží přihlašovací údaje; každé volání nástroje se přehraje přes vlastní routy Agnes pod identitou sezení.
```

1. `POST /api/chat/sessions` zapíše řádek `chat_sessions` (kontrola RBAC a limitu souběhu).
2. `POST /api/chat/sessions/{id}/ticket` uloží jednorázový WebSocket ticket do koordinace.
3. Prohlížeč otevře `WS /api/chat/sessions/{id}/stream?ticket=…&last_seq=N`. `ChatManager` si vezme routovací lease `chat:{id}`, připraví workspace pro identitu sezení (`CLAUDE.md` filtrovaný přes RBAC, pluginy ze stacku uživatele, firemní paměť jako `.claude/rules/km_*.md`, poznámky do paměti, profil agenta), spustí sandbox a předá tickety brokeru relayi uvnitř sandboxu.
4. Klientský rámec `user_msg` → zpráva se uloží → runner volá LLM přes broker.
5. Volání nástrojů jdou přes broker do vlastního REST/MCP Agnes; schvalování se objeví jako rámec `approval_request` a vrátí jako `approval_decision`.
6. Rámce dostanou monotónní pořadová čísla a jdou do `chat-out:{id}`; při znovupřipojení s `last_seq` klient dostane chybějící úsek nebo kompletní obnovu.
7. Po `done`: uloží se odpověď asistenta, spotřeba se připíše k ceně sezení, sklidí se artefakty (klienti si je stáhnou; ve streamu žádná událost o artefaktu není).

Provideři (`chat.provider`): `kai-agent` (výchozí; externí turn engine, `app/chat/kai_engine_provider.py`) nebo `docker` (`app/chat/docker_provider.py` s runnerem uvnitř sandboxu `app/chat/runner.py`).

### Broker a tok přihlašovacích údajů

```diagram
title: Broker a tok přihlašovacích údajů
kind: flow
nodes: ChatManager; Úložiště ticketů (chat_broker_tickets); Relay v sandboxu (loopback); Broker /api/broker/*; Agentní politika (pin modelu, rozpočet); Vault + konfigurace; Poskytovatel LLM; Aplikace Agnes (ASGI replay v procesu)
edges: ChatManager -> Úložiště ticketů: vydá neprůhledné tickety pro každý scope (uložen jen sha256); ChatManager -> Relay v sandboxu: předá tickety přes stdin; Relay v sandboxu -> Broker /api/broker/*: požadavek + ticket; Broker /api/broker/* -> Agentní politika: check_model, check_budget; Broker /api/broker/* -> Vault + konfigurace: získá skutečný klíč; Broker /api/broker/* -> Poskytovatel LLM: přepošle s klíčem; Broker /api/broker/* -> Aplikace Agnes: replay agnes-api / agnes-mcp / agnes-foundation pod vydanou identitou
caption: Sandbox drží jen odvolatelné tickety s omezeným rozsahem; klíče zůstávají na serveru a politika se kontroluje před přeposláním.
```

Routy brokeru (`app/api/broker.py`, prefix `/api/broker`): `/anthropic[/{subpath}]` (LLM), `/agnes-api`, `/agnes-mcp`, `/agnes-foundation` (obálka přehraná v procesu proti téže FastAPI aplikaci pod čerstvě vydaným identity JWT, takže RBAC i access policies platí živě), `/data-apps`, `/otlp/v1/{signal}` a git broker. Tickety jsou náhodné řetězce; ukládá se jen jejich sha256, výchozí TTL je 3600 s, při obnovení nebo ukončení sezení se odvolávají. Politika (`app/api/broker_agent_policy.py`): připnutý model mimo povolenou sadu → `403 model_not_allowed`; vyčerpaný měsíční rozpočet tokenů → `429 budget_exhausted`.

Egress sandboxu (`chat.docker_egress_mode`): výchozí `none`, `allowlist` přes egress proxy, která při chybě zavírá, nebo `open` jako výslovná volba provozovatele.

### Životní cyklus běhu agenta

Každé spuštění agenta dostane jeden řádek v `agent_runs` (jen Postgres; slovník v `src/agent_runs.py`, repozitář `src/repositories/agent_runs_pg.py`). `trigger_kind` říká, co běh spustilo: `manual`, `chat`, `schedule`, `webhook` (příchozí triggery a watches artefaktů), `api`. `delegation` je rezervovaný: delegované podřízené sezení dnes žádný běh nezapisuje.

**Stavy.** `queued` (založen při odeslání) → `running` (převzat) → jeden koncový stav: `succeeded`, `failed`, `needs_attention` (odpověď vznikla, ale běh automaticky zamítl aspoň jedno volání nástroje, které neměl kdo schválit), `cancelled`. `needs_input` a `expired` ve slovníku jsou a všechna čtecí rozhraní je umí zobrazit, ale v tomto commitu je žádná cesta v kódu nezapisuje. Dokončený běh dostane také `end_reason` odvozený ze stavu a chyby (`completed`, `not_started`, `waiting_for_input`, `cancelled`, `timed_out`, `budget_exhausted`, `max_turns`, `context_exhausted`, `error`, `refused`, `interrupted`, `unknown`, …; úplný seznam `src/agent_runs.py::END_REASONS`).

**Dvě cesty provedení.** Ve výchozím stavu zařadí volání API na pozadí, rozvrh, trigger i watch job `agent_response` do agentní lane (souběh 4 na worker); worker otevře headless sezení a čeká na odpověď, ve výchozím stavu nejdéle 30 minut. Se zapnutým přepínačem `agent_job_durable_runs` (ve výchozím stavu **vypnutý**, mění ho admin, projeví se hned; vyžaduje Postgres a zapnutý chat) vytvoří tytéž zdroje místo toho trvalý job `agent_run`: worker tah jen předá gatewayi a uvolní slot, a job dokončí gateway, na které sezení běží, ve chvíli, kdy tah skončí (`app/worker/kinds_agent_run.py`, `app/chat/agent_jobs.py`). Zapněte ho, až když všechny gatewaye a workery běží na verzi, která joby `agent_run` zpracovává.

**Lhůta pro start.** Běh, který ve frontě čeká od přijetí déle než `agents.run_start_deadline_seconds` (výchozí 900 s, tedy 15 minut; `0` kontrolu vypne; mění se v `/admin/server-config`), se nespustí: job skončí chybou `start_deadline_passed` a `end_reason` běhu je `not_started` (`app/chat/agent_start_deadline.py`). Obě cesty to kontrolují při převzetí jobu; trvalá cesta ještě jednou po vytvoření sezení, které pak ukončí.

**Zrušení.** Se zapnutým přepínačem `agent_run_cancel` (ve výchozím stavu **vypnutý**, mění ho admin; Postgres): `POST /api/v1/agent-runs/{run_id}/cancel`, CLI `agnes agent run cancel <run_id>`, MCP `agent_run_cancel`. Smí to ten, kdo běh spustil, vlastník agenta u běhů pod jeho vlastními oprávněními a admin; kdokoli jiný a jakýkoli agentní přihlašovací údaj dostane `404 run_not_found`. Odpovědi: `200 stopped` (běh se ještě nedostal k runneru a je uzavřený), `202 requested` (zastavení bylo vysláno; za potvrzené se hlásí jen na základě důkazu), `200 already_cancelled`, `409 run_already_finished`, `409 run_is_chat_turn` (použijte Stop v konverzaci), `409 feature_disabled`, dokud je přepínač vypnutý.

**Záznamy a přepisy.** `GET /api/v1/agents/{slug}/runs`, `…/runs/{run_id}`, `…/runs/{run_id}/transcript`; CLI `agnes agent runs <slug>`, `agnes agent run show <slug> <run_id> [--transcript]`; MCP `agent_runs`, `agent_run_get`, `agent_run_transcript`. U sdíleného agenta přijdou běhy ostatních lidí s `content_withheld: true` a jejich přepisy odpoví `403 run_transcript_forbidden`.

**Limity souběhu.** Na osobu: `chat.concurrency_per_user` živých sezení (výchozí 3), počítaných pro identitu, pod kterou běh probíhá, takže rozvrh se počítá jeho vlastníkovi. Běh z fronty, který na limit narazí, skončí chybou `concurrency_cap` a nezkouší se znovu; synchronní volání odpoví `429 concurrency_cap`. Na proces gatewaye pustí trvalé běhy nejvýš 8 aktivních tahů a ostatní odloží o 5 sekund. Na worker běží v agentní lane 4 joby najednou. Na agenta nejvýš 20 rozvrhů.

### Jak spolu agenti komunikují

Mezi agenty **neexistuje žádná message bus**. Agenti se koordinují těmito výslovnými mechanismy a každý má vlastní pravidlo identity:

| Mechanismus | Vstup | Pod kým běží |
|---|---|---|
| **Delegace** (uprostřed tahu, hloubka 1) | nástroj v sandboxu `delegate_to_agent` → `POST /api/v1/agents/{slug}/delegate` `{"message": "..."}` → `ChatManager.handle_delegation` | pod **původním volajícím**, nikdy pod vlastníkem žádného z agentů |
| **Agentní API** | `POST /api/v1/agents/{slug}/responses`, AG-UI sezení | pod volajícím API (uživatelský PAT) nebo agentem samým (agentní PAT, jen vlastní agent) |
| **Triggery** | `POST /api/v1/triggers/{trigger_id}/fire` (podepsané; verifikátory `agnes`, `github`, `linear`) | pod vlastníkem agenta |
| **Rozvrhy** | `/api/v1/agents/{slug}/schedules`, scheduler je prochází přes `POST /api/v1/agents/run-due` | pod vlastníkem agenta |
| **Watches** | watch kanál artefaktu s `target_kind` `agent` při změně spustí běh agenta (`src/artifacts/watches.py`; vyžaduje zapnutý chat) | agent, kterého smí vlastník kanálu spouštět |
| **Odchozí webhooky** | `/api/v1/agents/{slug}/webhooks`, události `job.completed`, `job.failed`, hlavička `x-agnes-signature` (HMAC těla) | — (doručení) |
| **Notifikace** | `publish_notification` → `notify:{user}` | — (lidem, ne agentům) |

Asynchronním médiem mezi nimi je sdílený stav (artefakty s komentáři a rozhodnutími, firemní paměť, tabulky datových aplikací).

```diagram
title: Delegace mezi agenty
kind: sequence
nodes: Volající (uživatel); Sezení agenta A; Sandbox A; Delegační endpoint; ChatManager; Podřízené sezení agenta B
edges: Volající (uživatel) -> Sezení agenta A: zpráva; Sandbox A -> Delegační endpoint: delegate_to_agent(slug=B, message); Delegační endpoint -> ChatManager: handle_delegation(identita volajícího); ChatManager -> Podřízené sezení agenta B: create_session(user=volající, agent=B, depth=1); Podřízené sezení agenta B -> ChatManager: odpověď; ChatManager -> Sandbox A: {status: ok|denied|degraded, answer}; Sezení agenta A -> Volající (uživatel): finální odpověď
caption: B běží se scope B průnikovým s granty volajícího; řádkové politiky se vážou na volajícího; podřízené sezení už delegovat nemůže.
```

Pojistky delegace: jedna delegace na tah, podřízené sezení delegovat nemůže (`delegation_depth`), cílem musí být agent, kterého volající smí spustit (vlastní nebo sdílený přes `ResourceType.AGENT`), platí rozpočty a limity souběhu a volání vrací stav místo výjimky. Jde záměrně o RPC uvnitř sandboxu: žádný příkaz CLI ani MCP nástroj „delegate“ neexistuje.

Agentní PAT smí volat jen svého agenta: použití proti `/responses` jiného agenta vrátí `403 agent_pat_wrong_agent`. Agentní PAT je omezený na `/api/v1/agents/`, `/api/v1/sessions/`, `/api/v1/jobs/` a několik rout peněženky (`app/auth/pat_resolver.py`).

### Když běh bez dozoru potřebuje člověka

Běh spuštěný agentním API (jednorázově nebo v AG-UI sezení), rozvrhem, triggerem nebo watchem má `Surface.API`: nikdy k němu není připojený klient, který by uměl ukázat kartu se schválením. `ChatManager._resolve_if_unattended` (`app/chat/manager.py`) takové žádosti vyřídí hned, místo aby čekal:

- **Žádost o schválení (`approval_request`).** Pokud vlastník agenta nástroj předem schválil, karta se vyřídí jako `allow`. Předběžná schválení: `GET|PUT /api/v1/agents/{agent_id}/tool-approvals` (nastavuje je vlastník a potřebuje k tomu interaktivní přihlášení), CLI `agnes agent approvals list|set`, klíče `tool:<id>`, `source:<id>`, `agnes:<tool>` (`app/chat/tool_approvals.py`). Předběžné schválení přeskočí jen kartu; granty, kontroly zápisu a rozsah připojení platí dál. Schválení plánu a konverzace nad artefakty se automaticky neschvalují nikdy. Jinak je žádost zamítnuta s rozhodnutím `unattended`, agent se dozví, že akce potřebuje člověka a že má volajícího požádat, ať ji udělá sám nebo použije chatové sezení, a zapíše se auditní záznam `chat.approval_decision`. Tah pokračuje.
- **Otázka (`question_request`).** Vyřídí se hned jako `unattended`, bez odpovědi; agent pokračuje bez ní. Žádný běh dnes nečeká na odpověď (`needs_input` se nezapisuje).
- **Výsledek.** Běh, který by po jednom či více automatických zamítnutích skončil `succeeded`, skončí místo toho `needs_attention` a `attention_reason` uvede jejich počet a první zamítnutý nástroj. Běh, který už selhal, zůstane `failed`.

**Kde se to objeví.** V záznamu běhu u každého typu spuštění. Jen u běhů z **rozvrhu**, které nikdo nespustil ručně (ne Run now) a jejichž rozvrh pořád existuje, se běh ve stavu `failed` nebo `needs_attention` dostane i k vlastníkovi: odznak pozornosti v postranním panelu, filtr a panel **Needs you** na `/agents/schedules`, `GET /api/v1/agent-runs/attention` (`agnes agent runs --attention`) a jedna notifikace typu `agent_schedule_attention` u prvního takového běhu daného rozvrhu (`app/services/agent_attention_notify.py`). Vyřeší to Dismiss (`POST /api/v1/agent-runs/attention/acknowledge` nebo `…/runs/{run_id}/acknowledge`) nebo pozdější úspěšný běh téhož rozvrhu. Běhy z triggerů, watches a API v odznaku nejsou a notifikaci neposílají: podívejte se do historie běhů, nebo si na `job.completed` / `job.failed` přihlaste odchozí webhook.

**Se živým klientem je to jinak.** Ve webovém chatu nebo ve Slacku žádost čeká až `chat.approval_timeout_seconds` (výchozí 300 s), takže prohlížeč, který se včas připojí (třeba přes „Continue on web“ ze Slacku), ji může vyřídit. Po vypršení se agent dozví, že člověk odešel, a tah ukončí.

## 7. Integrační povrchy

| Povrch | Vstupní soubor(y) | Autentizace | Minimální volání |
|---|---|---|---|
| REST | routery v `app/api/`, registrace v `app/main.py`; reference na `/docs`, `docs/api-reference.md` | PAT (`Authorization: Bearer`) nebo session cookie + CSRF | `curl -H "Authorization: Bearer $PAT" https://<your-agnes>/api/v2/catalog` |
| Dotaz | `app/api/query.py` | PAT | `curl -X POST -H "Authorization: Bearer $PAT" -H 'Content-Type: application/json' -d '{"sql":"SELECT 1","limit":10}' https://<your-agnes>/api/query` |
| MCP (Streamable HTTP) | `app/api/mcp_streamable.py`, nástroje v `app/api/mcp/foundation_tools.py` | OAuth 2.1 + PKCE, nebo PAT jako bearer | URL konektoru `https://<your-agnes>/api/mcp/http`; nástroje `catalog`, `schema`, `describe`, `query`, `whoami` |
| MCP (SSE) | `app/api/mcp_http.py` | PAT | `https://<your-agnes>/api/mcp/sse` s `Authorization: Bearer $PAT` |
| CLI | `cli/main.py`, `cli/commands/` | PAT (`AGNES_SERVER`, `AGNES_TOKEN`) | `agnes catalog`, `agnes query "SELECT …"`, `agnes pull` |
| Agentní API | `app/api/agent_runtime.py` | uživatelský nebo agentní PAT | `curl -X POST -H "Authorization: Bearer $PAT" -H 'Content-Type: application/json' -d '{"input":"Shrň Q3","timeout_s":120}' https://<your-agnes>/api/v1/agents/<slug>/responses` |
| AG-UI SSE | `app/api/agent_sessions.py`, `app/api/agent_sse.py` | uživatelský nebo agentní PAT | viz níže |
| Příchozí webhooky | `app/api/agent_triggers.py`, `app/api/jira_webhooks.py`, `app/api/slack.py` | podpis podle odesílatele | `POST /api/v1/triggers/{trigger_id}/fire` |
| Odchozí webhooky | `app/api/agent_webhooks.py`, `app/api/artifacts.py`, `app/chat/webhook_delivery.py` | HMAC hlavička pro příjemce | `POST /api/v1/agents/{slug}/webhooks`, `POST /api/artifacts/{id}/webhooks` |
| Konektory | `connectors/<name>/extractor.py` | přihlašovací údaj ke zdroji | vyrobit `extract.duckdb` + `_meta` |
| Marketplace | `app/marketplace_server/` | PAT | `GET /marketplace.zip`, `/marketplace.git/*` |
| Artifacts | `app/api/artifacts.py`, `app/api/artifacts_reader.py`, `app/web/static/artifacts/agnes-artifact.js` | PAT / odkaz pro čtenáře | `agnes artifact create --html page.html --title "…"` |
| Datové aplikace | `app/api/data_apps*.py`, `services/apps_runner/` | PAT; hlavičky s identitou diváka | `agnes app create`, `PUT /api/data-apps/{slug}/tables/{table}` |

**Tokeny.** PAT vytvoříte na `/me/profile` → **Personal Authentication Tokens** nebo přes `POST /auth/tokens` (`app/api/tokens.py`; jen interaktivní session; token se vrátí jen jednou). `agnes auth token create --name ci --ttl 90d --raw` (nejvýše 365 dní) volá tutéž routu, takže funguje jen tam, kde CLI drží interaktivní session; s PAT skončí `403 interactive_session_required`. PAT má rozsah (surface): `all` (výchozí pro tokeny, které si vytvoříte) nebo `stack` (ten ukládá `agnes auth login`). Jen pro session je mimo jiné vytvoření tokenu a operace s agenty označené tak v sekci 6; než budete s PAT počítat, podívejte se na závislost dané routy.

**REST.** Swagger na `/docs`, ReDoc na `/redoc`; snapshot OpenAPI hlídá CI. Nový endpoint je nový `APIRouter` v `app/api/<name>.py`, registrovaný v `app/main.py`, chráněný přes `Depends(require_admin)` nebo `Depends(require_resource_access(ResourceType.X, "{path}"))`, s deklarovaným auditním postojem.

**MCP.** Oba transporty obsluhují stejné foundation nástroje z jednoho registru a každý nástroj volá REST přes loopback s bearerem volajícího, takže RBAC je totožné. Rodiny nástrojů zahrnují catalog/query, `agent_ask` + `agent_job_get`, `artifact_*`, `data_app_*`, `knowledge_search`, `notifications_list`, `admin_*`. Admin může také zaregistrovat upstream MCP servery (`/api/admin/mcp-sources`) v režimu `passthrough` (nástroje se servírují živě) nebo `materialize` (výsledky přistanou jako tabulky). `agnes mcp` spustí lokální stdio MCP server.

**AG-UI SSE (vícetahová agentní sezení).**

```
SID=$(curl -s -X POST -H "Authorization: Bearer $PAT" \
  https://<your-agnes>/api/v1/agents/<slug>/sessions | jq -r .session_id)
curl -N -X POST -H "Authorization: Bearer $PAT" -H 'Content-Type: application/json' \
  -d '{"input":"ahoj"}' https://<your-agnes>/api/v1/sessions/$SID/messages
```

Události: `RUN_STARTED`, `TEXT_MESSAGE_CONTENT` (delta), `TEXT_MESSAGE_END`, `TOOL_CALL_START`, `TOOL_CALL_END`, `APPROVAL_REQUEST`, `QUESTION_REQUEST`, `RUN_FINISHED`, `RUN_ERROR`. Další routy: `GET /api/v1/sessions/{id}`, `POST …/cancel`, `POST …/approvals/{request_id}`, `POST …/questions/{request_id}`, `GET …/artifacts`. Druhý tah během běžícího vrátí `409 turn_in_flight`; odpojení klienta tah nezruší. `agnes chat <slug>` je terminálový klient nad stejným API.

**Agentní API, jedním voláním.** `/responses` přijímá `input`, `background`, `timeout_s`, `metadata` a `response_format` (`{"type": "json_schema", "schema": {…}}`) a hlavičku `Idempotency-Key`. Dlouhý běh se změní na job, který se dotazuje přes `GET /api/v1/jobs/{job_id}` (MCP `agent_job_get`). CLI: `agnes agent ask <slug> "<prompt>"`.

**Artifacts** (**Zapíná admin**, jen Postgres). HTML nebo Markdown publikované na vyhrazeném čtecím hostu s verzemi, sdílením, komentáři a webhooky. Vytvoření: `POST /api/artifacts` (`title`, `html` nebo `markdown`, `markdown_source`, `visibility`, `queries`, …) nebo `agnes artifact create --html … --markdown-source …`; MCP `artifact_create`. Živá data: verze nese pojmenované SELECT dotazy; stránka je čte přes vložený helper — `Agnes.data(name)`, `Agnes.refresh()`, `Agnes.onData(cb)`, `Agnes.bind(el, name, key)` — a se zapnutými odpověďmi z formuláře i `Agnes.respond({title, body})`. Datový režim `shared` běží pod servisním účtem a ukládá snapshot; `viewer` běží pod čtenářem, takže access policies se vážou na něj.

**Datové aplikace** (**Zapíná admin**). Aplikace ve Flasku, Dash nebo statické stránky v kontejnerech, dostupné jen přes proxy s kontrolou RBAC (`app/api/data_apps_proxy.py`) a probouzené na požádání. Uživatelé otevírají vlastní URL aplikace na izolované subdoméně (`data_apps.subdomain_base`); na hlavním originu se aplikace nezobrazí, pokud nejde o náhled v chatu nebo pokud to provozovatel výslovně nepovolí. Aplikace dostane podepsanou hlavičku identity `X-Agnes-Viewer`; volitelný režim viewer přidá token, jehož dotazy běží jako vlastník ∩ divák. Tabulky vlastněné aplikací: `PUT /api/data-apps/{slug}/tables/{table}`, `POST …/rows`, `DELETE`; MCP `data_app_table_*`; CLI `agnes app …`.

**Marketplace.** Admin zaregistruje git repozitáře marketplace pro Claude Code; noční job je naklonuje; Agnes je znovu servíruje jako jeden marketplace filtrovaný přes RBAC na `GET /marketplace.zip` a `/marketplace.git/*`. Vestavěné pluginy leží v `src/_builtin_marketplace/plugins/`.

## 8. Bezpečnostní model

- **Skupiny a granty** (`docs/RBAC.md`): `user_groups` (systémové skupiny `Admin` — zkratka přes všechny kontroly — a `Everyone`), `user_group_members(user_id, group_id, source)` (source odděluje členy přidané adminem od synchronizovaných z IdP), `resource_grants(group, resource_type, resource_id)`. Žádná hierarchie, žádné negativní granty; přístup je sjednocení přes skupiny. Viditelnost tabulek jde přes datové balíčky. Nový typ zdroje = rozšíření enumu `ResourceType` a registrace `ResourceTypeSpec` v `app/resource_types.py` — bez migrace.
- **Access policies** (**Zapíná admin**, `access_policies.enabled`; `src/access_policy.py`): jeden SQL SELECT na tabulku, která nikdy neopouští server (`remote` nebo `server_only`), dosazený při každém čtení na serveru, s `$user_email`, `$user_id`, `$user_groups` navázanými na volajícího.
- **Kdo co vidí** — jeden model, pět případů:
  - **Váš vlastní přístup.** Sjednocení toho, co mají povoleno vaše skupiny: lidé → skupiny → granty. Artefakty lze navíc sdílet s konkrétními lidmi (`artifact_user_grants`).
  - **Agent** (`AgentPrincipal`). Aktuální explicitní granty vlastníka ∩ scope agenta: agent pracuje v mezích přístupu vlastníka a scope ho může dál zúžit. Nikdy nedostane administrátorskou zkratku, ani když je vlastník admin. Jediná výjimka: položka, kterou agentovi přímo přidělí *jiný* admin (`agent_scope.granted_by` ≠ vlastník), je vlastním oprávněním agenta a může přesáhnout to, co má vlastník. Když vlastník agenta nasdílí (grant `ResourceType.AGENT`), kolegové ho používají s oprávněním agenta odvozeným od vlastníka, ale řádkové access policies se vážou na toho, kdo se právě ptá (`caller_user_id` / `caller_email`), takže každý vidí své řádky. Podřízené sezení při delegaci běží pod původním volajícím.
  - **Sdílený chat** (`SessionPrincipal`, co-drive). Průnik grantů všech živých účastníků (`chat_session_participants` s `left_at IS NULL`), nikdy plná sada jednoho člověka.
  - **Datová aplikace.** Režim vlastníka (výchozí, „sdílet znamená publikovat“): kontejner se dotazuje tokenem vlastníka, takže diváci vidí, co dovolí přístup vlastníka. Režim diváka (`data_identity = 'viewer'`, `DataAppViewerPrincipal`): vlastník ∩ divák, řádkové politiky se vážou na diváka a žádná výjimka pro interní tabulky neplatí.
  - **Pravomoci admina nad agenty.** Nastavuje vlastník; admin může kteréhokoli agenta číst, smazat a odvolat jeho tokeny (sekce 6).

  Všechny omezené identity se skládají znovu při každém požadavku; JWT nenese žádné granty, takže odebraný grant platí od dalšího volání.
- **Auditní postoj**: každá routa deklaruje katalogizovanou auditní akci nebo důvod výjimky (`src/audit_posture.py`, `src/audit_events.py`); zápisy jdou přes `log_safe` a nikdy neshodí požadavek; tajemství se do auditu nedostanou. Jednotná časová osa: `GET /api/admin/activity`.
- **Sandbox a egress**: v sandboxu nejsou přihlašovací údaje; Docker sandboxy běží bez roota, se zahozenými capabilities a limity zdrojů; egress je ve výchozím stavu `none`. Datové aplikace se ven dostanou jen přes vlastní egress proxy. Stránky artefaktů běží v CSP sandboxu a dosáhnou jen na čtecí host. Odchozí webhooky jsou jen HTTPS s ochranou proti SSRF (resolve-and-pin). Payloady triggerů se před vložením do promptu ohraničí jako nedůvěryhodný obsah.
- **Playbook pro nedůvěryhodný vstup**: `.claude/skills/agnes-conventions/references/security.md` — escapovat SQL identifikátory, markdown sanitizovat jediným sanitizérem, Jinja v sandboxu, cesty k souborům držet uvnitř povoleného adresáře, tajemství nikdy na příkazovou řádku ani do URL.

## 9. Konfigurace

- **Nastavení**: `config/instance.yaml` plus overlay administrátora ve stavovém adresáři, slučované po listech a znovu načtené, když se overlay změní. Kód čte `get_value("section", "key", default=...)` (`app/instance_config.py`) uvnitř funkce, která hodnotu používá, při každém volání. Admin upravuje na `/admin/server-config`; nový klíč se deklaruje v `_KNOWN_FIELDS` v `app/api/admin.py`.
- **Switches**: `app/switches.py::SWITCHES` — název, konfigurační klíče, druh, výchozí hodnota, efekt (live, restart, deploy). Nové funkce viditelné uživatelům jsou ve výchozím stavu vypnuté. Viz `docs/feature-flags.md`.
- **Tajemství**: vault, řádky `system_secrets` pojmenované `<feature>/<name>`, šifrované Fernetem s `AGNES_VAULT_KEY`, čtené přes `system_secrets_repo().get(...)` při každém volání (`None` = funkce vypnutá), nastavované přes admin endpoint, který hodnotu jen přijímá a nikdy nevrací (šablona: `app/api/admin_slack_secrets.py`).
- **Tier 0 (prostředí)**, jen hodnoty potřebné před otevřením úložiště: `DATA_DIR`/`STATE_DIR`/`CONFIG_DIR`, `DATABASE_URL`, `AGNES_VAULT_KEY`, `AGNES_OAUTH_ENC_KEY`, `AGNES_ROLE`/`AGNES_WORKER_LANES`, `AGNES_COORDINATION_BACKEND`/`AGNES_REDIS_URL`, `JWT_SECRET_KEY`/`SESSION_SECRET`, `AGNES_BOOTSTRAP_TOKEN`.
- Past: proměnná prostředí, která hodnotu napevno nastaví, přebije administrátorské UI.

## 10. Startovní balíček pro hackathon

Každý nápad uvádí bod rozšíření, kde začít číst a jaká domácí pravidla platí. Zkratky pravidel: **PG** = nový app state jen v Postgresu (Alembic + repozitář `_pg.py` + továrna); **NC** = žádné komentáře v přidaném kódu; **RC** = nastavení v overlayi `instance.yaml`, tajemství ve vaultu, čtení při každém volání, žádná nová proměnná prostředí; **OP** = on-prem parita, žádná nová služba cloudového poskytovatele; **CL** = fragment `changelog.d/<slug>.md`; **T** = testy pro novou logiku (lokálně jen impacted lane).

1. **Nový datový konektor** (třeba HTTP API nebo provozní databáze).
   Bod rozšíření: kontrakt extract.duckdb. Začněte u `connectors/keboola/extractor.py` (batch pull) nebo `connectors/bigquery/extractor.py` (remote), `.claude/skills/agnes-connectors/SKILL.md`, `src/orchestrator.py` (číst, neměnit). Správně vyplňte `_meta` a přidejte fixture test, který ji ověří. Pravidla: RC (přihlašovací údaje ke zdroji ve vaultu), OP, NC, T, CL.

2. **Agent řízený událostmi** (událost z GitHubu nebo Linearu probudí agenta, ten publikuje souhrnný artefakt a po dokončení zavolá webhook).
   Bod rozšíření: příchozí triggery + odchozí agentní webhooky + artefakty, bez změny jádra. Začněte u `app/api/agent_triggers.py`, `src/agent_triggers.py` (`VERIFIERS`), `app/api/agent_webhooks.py`, `docs/agent-recipes/`. Nový odesílatel = nový verifikátor v `src/agent_triggers.py`. Pravidla: ohraničení nedůvěryhodného vstupu zůstává, RC pro sdílená tajemství, NC, T, CL.

3. **Živý dashboard s formulářem pro zpětnou vazbu** jako artefakt.
   Bod rozšíření: živá data a formuláře artefaktů. Začněte u `docs/artifacts.md`, skillů vestavěného pluginu `artifact-publisher`, `app/web/static/artifacts/agnes-artifact.js` (`Agnes.data`, `Agnes.bind`, `Agnes.respond`). Serverový kód není potřeba; pokud helper rozšíříte, musí dál mířit jen na čtecí host. Pravidla: režim viewer potřebuje schváleného autora živých dat; datová nastavení se mění jen přes `ArtifactsService.set_data_settings`.

4. **Nová schopnost napříč REST, CLI a MCP** (třeba zdroj „kontrola kvality dat“).
   Bod rozšíření: endpoint + příkaz CLI + foundation MCP nástroj. Začněte u `app/api/` (jakýkoli malý router), `cli/commands/`, `app/api/mcp/foundation_tools.py`, `app/resource_types.py`, pokud potřebuje vlastní granty, a sync-mapy v `CONTRIBUTING.md`. Pravidla: PG, auditní postoj + položka katalogu, záznam v API referenci, smoke pokrytí, NC, RC, T, CL.

5. **Externí klient nad agentním API** (rozšíření IDE, bot v chatovacím nástroji, mobilní klient).
   Bod rozšíření: AG-UI SSE sezení a `/responses`, mimo repozitář. Začněte u `app/api/agent_sessions.py`, `app/api/agent_sse.py`, `docs/cli-chat-jsonl.md` a `agnes chat` jako referenčního klienta. Použijte agentní PAT, aby klient nedosáhl za scope daného agenta. Pravidla platí, jen pokud měníte samotnou Agnes.

6. **Datová aplikace se zpětným zápisem** (plánovací nebo anotační nástroj, jehož úpravy se stanou dotazovatelnými tabulkami).
   Bod rozšíření: hostované datové aplikace + tabulky vlastněné aplikací. Začněte u `.claude/rules/hosted-data-apps.md`, `src/data_apps/`, `app/api/data_apps_tables.py` a vestavěného pluginu `data-app-builder`. Pravidla: datové aplikace se ven dostanou jen přes svou egress proxy; PG; NC; T; CL.

7. **Nový job na pozadí** (třeba noční přehled, který upozorní vlastníky).
   Bod rozšíření: `JobKind` v `app/worker/kinds.py`, volba lane, řádek scheduleru v `services/scheduler/__main__.py::build_jobs()`, notifikace přes `publish_notification`. Pravidla: handlery jsou synchronní a idempotentní (opakování se dějí), PG pro každý nový stav, RC pro interval a limity, NC, T, CL.

### Pravidla pro přispěvatele

- **On-prem parita**: nová závislost na vlastní službě cloudového poskytovatele potřebuje předem schválení; používejte přenositelné švy.
- **Žádné komentáře v kódu**: přidané řádky nenesou komentáře; „proč“ patří do popisu PR. Docstringy, ze kterých se stává OpenAPI, popis MCP nástroje nebo text `--help`, jsou v pořádku.
- **Konfigurace a tajemství za běhu**: klíč v overlayi nebo switch pro nastavení, řádek ve vaultu pro tajemství, čtení při každém volání; žádná nová proměnná prostředí, Terraform proměnná ani řádek v `.env`.
- **Postgres na prvním místě**: žádný nový DuckDB repozitář pro app state ani krok schématu; k repozitářům jen přes továrny `*_repo()`.
- **Existující kód není precedens**: soused, který porušuje pravidlo, je věc k migraci, ne vzor ke kopírování (`REVIEW.md` → Paved paths).
- **Webové stránky**: Jinja stránky dědí z `base_page.html` nebo `base_ds.html` s tokeny `--ds-*`; nové stránky jsou v Reactu (`web/`, `docs/frontend-spa.md`).
- **Changelog**: změna viditelná uživatelům → jeden fragment `changelog.d/<slug>.md`; `CHANGELOG.md` nikdy needitovat.
- **Testy**: lokálně jen impacted lane (`pytest tests/ connectors/ --lane impacted`); zbytek spustí CI. Nestavte aplikaci pro každý test — použijte fixture `shared_app`.
- **Žádný obsah specifický pro zákazníka** v ničem, co se dostane do image.
- **Glosář**: pojmy viditelné uživatelům pojmenovávejte termíny z `GLOSSARY.md`.

### Nahrajte svému agentovi

Dejte svému coding agentovi Markdown zdroj této stránky a z repozitáře: `CLAUDE.md`, `docs/c4/MODEL.md`, `REVIEW.md`, `CONTRIBUTING.md` (sync-mapa), dokumenty k nastavení ze sekce 0 a skill pro oblast, na kterou sáhnete (`.claude/skills/agnes-conventions/`, `agnes-connectors`, `agnes-rbac`, `agnes-orchestrator`). Řekněte mu: „Stránka byla ověřena proti commitu 9010741966; každou cestu před použitím ověř proti aktuálnímu kódu a dodržuj domácí pravidla ze sekce 10.“

<!-- checked against commit 9010741966 (2026-10-09). sources: docs/product/product-pages/REVISION-1.md; docs/product/product-pages/research/astra-review-1.md; docs/local-development.md; docs/QUICKSTART.md; docs/HEADLESS_USAGE.md; app/api/admin_agents.py (admin delete, revoke-tokens); app/auth/dependencies.py (require_session_token, require_session_or_user_pat); app/auth/access.py (require_agent_profiles_enabled); app/auth/session_principal.py; src/data_apps/identity.py; app/api/data_apps_proxy.py (same-origin refusal); connectors/jira/extract_init.py (query_mode local); cli/lib/pull.py (policy auto-snapshot); src/agent_runs.py (run statuses); app/resource_types.py (CHAT); app/user_docs/agents.md; app/user_docs/connect-your-tools.md; docs/product/product-pages/research/km-technical.md; docs/c4/MODEL.md (scripts/c4.py show worker); CLAUDE.md; app/roles.py; app/main.py (MCP mounts L3494-3548, marketplace L3727); app/startup_guards.py; deploy/caddy/Caddyfile.mtier; app/worker/runtime.py (lanes L174-222); app/worker/registry.py; app/worker/kinds.py; app/worker/wakeup.py; src/repositories/jobs_pg.py; app/api/jobs.py; app/coordination/base.py; app/notifications.py; app/api/notifications_inbox.py; app/api/notifications_ws.py; app/switches.py (chat, data_apps, artifacts, agent_profiles, agent_inbound_triggers, access_policies); app/chat/config.py; app/chat/manager.py (handle_delegation L7731); app/api/agent_delegation.py; app/api/agent_runtime.py (responses L501, agent_pat_wrong_agent, jobs L2575); app/api/agent_sessions.py; app/api/agent_sse.py; app/api/agent_triggers.py (public /api/v1/triggers); src/agent_triggers.py; app/api/agent_schedules.py (run-due); app/api/agent_webhooks.py; app/chat/webhook_delivery.py; app/api/agents_admin.py; app/auth/pat_resolver.py; app/auth/access.py; src/agent_scope_intersection.py; app/api/broker.py; app/api/broker_agent_policy.py; src/repositories/ticket.py; app/api/query.py; app/api/v2_catalog.py; app/api/sync.py; app/api/data.py; app/api/tokens.py; cli/commands/tokens.py; cli/commands/agent.py; cli/commands/artifact.py; cli/commands/admin_jobs.py; cli/main.py; app/api/mcp_http.py; app/api/mcp/foundation_tools.py; app/api/artifacts.py; app/web/static/artifacts/agnes-artifact.js; src/artifacts/watches.py; app/api/data_apps_tables.py; app/marketplace_server/router.py; services/scheduler/__main__.py; migrations/; app/chat/agent_start_deadline.py; app/worker/kinds_agent_run.py; app/chat/agent_jobs.py; app/chat/agent_job_turns.py; app/chat/agent_run_close.py; src/repositories/agent_runs_pg.py; app/chat/tool_approvals.py; app/api/agent_tool_approvals.py; app/chat/runner.py (unattended copy); app/services/agent_attention_notify.py -->
