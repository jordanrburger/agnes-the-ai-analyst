# Agenti, kteří pracují za vás

**V Agnes:** Agents

Nastavte si jednou úzce zaměřeného asistenta a nechte ho pomáhat, když se ho někdo zeptá, pouštět se do práce podle plánu nebo reagovat na dění v jiném systému.

> **Stav:** Dostupné

**Předpoklady:** webový chat zapnutý pro vaše skupiny (agent odpovídá jako chat) a klíč k poskytovateli AI na serveru

Nevíte, jestli potřebujete chat, agenta, artifact, nebo datovou aplikaci? Podívejte se na [Co kdy použít](p00-front#which).

## Proč na tom záleží {#why}

Velká část práce s AI v týmu je stále stejná úloha: stejné pokyny, stejné
tabulky, stejné pondělní shrnutí. Chat pokaždé začíná od nuly a sám od sebe
se nespustí, když u počítače nikdo nesedí.

Agent je užší, pojmenovaná verze chatu: jedna role, jen data a nástroje,
které mu připojíte. Odpoví každému, kdo se zeptá, běží podle plánu, nebo se
pustí do práce, když mu ji pošle jiný systém.

**Příklad.** Analytička si postaví agenta „Pipeline digest“ nad datovým
balíčkem obchodu, naplánuje ho na každý pracovní den v 7:00 UTC a sdílí ho
se skupinou obchodníků. Shrnutí je hotové před ranní poradou a kdokoli ze
skupiny se může agenta v chatu doptat. Pokud mají obchodní data pravidla na
úrovni řádků, vidí každý jen svoje řádky.

## Co můžete dělat {#can-do}

### Jednou nastavit

**Postavit agenta v rozhovoru** · Dostupné — Popíšete, co má dělat, a
průvodce (builder) navrhne roli, pokyny i co připojit. Každé pole jde upravit,
nebo můžete začít ze šablony.

**Určit, kam dosáhne** · Dostupné — Připojíte datové balíčky, soubory,
skills a propojení se systémy, třeba s tiketovacím nástrojem. Na nic jiného
agent nesáhne a řekne, že s tím nepomůže.

**Vyzkoušet a pustit do provozu** · Dostupné — **Preview** je skutečný
rozhovor s agentem v aktuálním nastavení. **Mark ready** ho přidá do nabídky
chatu a zafixuje krátký název, přes který ho volají skripty.

**Hlídat spotřebu** · Dostupné — Měsíční limit používání agenta zastaví do
konce měsíce, jakmile vyčerpá svůj díl práce AI, takže nenarostou náklady.
Agenta můžete také připnout k jednomu modelu AI.

**Nechat ho dělat si poznámky** · Dostupné — Nové poznámky, které se agent
naučí, ve výchozím stavu čekají na vaše schválení.

### Pomáhat na požádání

**Chatovat s ním a sdílet ho** · Dostupné — Agenta vyberete v chatu, nebo ho
nasdílíte svým skupinám. Kolegové ho mohou používat, ale ne měnit, a agent
jim hned na začátku řekne, které jeho nástroje nemohou použít.

**Odpovídat ve slackovém kanálu** · Zapíná admin — Zmínky bota Agnes
v kanálu, ke kterému je agent přiřazený, jdou přímo jemu. Předpokladem je
aplikace Agnes nainstalovaná ve Slacku a kanál povolený adminem.

**Mluvit s ním hlasem** · Experimentální — Agentovi můžete zavolat
z prohlížeče nebo telefonem. Viz [Ptejte se Agnes](p01-ask-agnes).

**Předat dílčí úkol** · Dostupné — Agent může jeden požadavek předat jinému
agentovi, kterého smíte spustit; ten pak pracuje pod vaší identitou.

### Pracovat podle plánu

**Plány (Schedules)** · Dostupné — Každých pár hodin, denně v daný čas nebo
ve vybrané dny v týdnu (vždy v UTC), až 20 plánů na agenta. **Run now** plán
jednou vyzkouší. Běh, který selhal nebo potřeboval odpověď, když se nikdo
nedíval, najdete na záložce **Schedules** s navrženým dalším krokem.

### Reagovat na události

**Spustit se z jiného systému** · Zapíná admin — GitHub, Linear nebo
jakýkoli skript pošle agentovi práci na podepsanou webovou adresu: přijde
tiket a agent se do něj pustí. **Předpoklady:** nastavuje váš provozovatel.

**Odpovídat jinému programu** · Dostupné — Skript se agenta zeptá s tokenem
agenta a dostane odpověď jako text, nebo jako data ve formátu, který
určíte. U delší práce dostane odkaz, kde si výsledek vyzvedne později.

### Mít přehled o bězích

**Historie běhů** · Dostupné — Každý běh se stavem, cenou, důvodem, proč
skončil, a tím, co agent dělal.

**Zastavit běh** · Zapíná admin — Čekající nebo běžící běh zrušíte;
odpověď řekne, jestli je zastavení potvrzené a co už běh stihl nakoupit.

## Jak to vypadá {#looks}

```screenshot
path: /agents
state: seznam se 4+ agenty — jeden vlastní a připravený, jeden koncept, jeden sdílený kolegou (s uvedeným vlastníkem), jeden s plánem; patičky karet ukazují "Only you", "Shared · 2" a "Waiting · 1"
crop: jen karty agentů, bez bočního panelu
caption: Vaši agenti i ti, které s vámi někdo sdílí, s vlastníkem a stavem sdílení.
```

```screenshot
path: /agents (builder otevřený na jednom agentovi)
state: vlevo rozhovor s builderem a navrženou konfigurací; vpravo panel konfigurace s Identity, Data & resources s jedním datovým balíčkem, Capabilities s jedním propojením
crop: oblast builderu, oba panely
caption: Builder spojuje rozhovor s konfigurací, kterou můžete upravit.
```

```screenshot
path: /agents (builder, otevřené Preview)
state: Preview odpovídá na otázku, stavový řádek "Thinking… · ran agnes_catalog, agnes_schema"
crop: panel Preview
caption: Preview je skutečný rozhovor s agentem v jeho aktuálním nastavení.
```

```screenshot
path: /agents/schedules
state: tři plány u dvou agentů, jeden na pracovní dny v 07:00 UTC, karta "needs you" se selhaným během a akcí "Try again"
crop: seznam plánů a karta, která vyžaduje pozornost
caption: Všechny plány na jednom místě, včetně běhů, které potřebují člověka.
```

**Postup.** Na stránce **Agents** založte agenta, řekněte builderu, co má
dělat, připojte jen to, co potřebuje, vyzkoušejte ho v **Preview**, dejte
**Mark ready** a pak přidejte plán nebo ho přes **Share** nasdílejte.

## Kdo to řídí {#controls}

- **Kam agent dosáhne.** Na přístup svého vlastníka, zúžený na to, co mu
  vlastník připojil; když vlastník přístup ztratí, ztratí ho i agent. Jediná
  výjimka: admin může agentovi udělit položku přímo.
- **Sdílení agenti.** Kolegové používají dosah agenta, který vychází z jeho
  vlastníka, ne z jejich vlastního přístupu. Proto před sdílením zkontrolujte,
  co jste připojili. Pravidla na úrovni řádků ale platí pro toho, kdo se ptá:
  každý vidí jen svoje řádky.
- **Vlastník** nastavuje všechno; ostatní vidí obsah běhu, jen pokud ho sami
  spustili.
- **Admini** schvalují každou novou skupinu, se kterou chce vlastník agenta
  sdílet (pokud instance schvalování nevypnula), mohou smazat kteréhokoli
  agenta a zneplatnit jeho tokeny, registrují propojení, rozhodují, jestli
  nástroje smějí měnit data, nastavují každému denní limit výdajů na AI a
  omezují běhy bez dozoru.
- **Co se zapíná.** Agenti jsou zapnutí ve výchozím stavu. Rušení běhů a
  hlasové hovory zapíná admin; spouštění agentů z jiných systémů nastavuje
  ten, kdo vaši instanci provozuje.
- **Citlivé akce** jako založení nebo smazání agenta, přidání plánu nebo
  vydání tokenu vyžadují interaktivní přihlášení.

---

*Níže: pro vývojáře*

## Jak to funguje {#how}

```diagram
title: Kam agent dosáhne
kind: layers
nodes: Přístup vlastníka (skupiny a granty); Rozsah agenta (co vlastník připojil); Grant admina přímo agentovi (volitelný); Výsledné oprávnění; Identita tazatele (pravidla na úrovni řádků)
edges: Přístup vlastníka -> Výsledné oprávnění: horní mez; Rozsah agenta -> Výsledné oprávnění: zužuje; Grant admina přímo agentovi (volitelný) -> Výsledné oprávnění: může přidat položku, kterou vlastník nemá; Výsledné oprávnění -> Identita tazatele: řádky filtrované pro toho, kdo se ptá
caption: Dosah agenta je přístup vlastníka zúžený rozsahem agenta, plus položky, které mu admin udělil přímo; pravidla na úrovni řádků se vážou na tazatele.
```

```diagram
title: Jak se běh agenta spouští
kind: flow
nodes: Webový chat; Slackový kanál; Plán; Příchozí spouštěč; Agentní API; CLI; Delegace; Běh agenta; Sandbox; Broker; Poskytovatel LLM; Data
edges: Webový chat -> Běh agenta; Slackový kanál -> Běh agenta; Plán -> Běh agenta; Příchozí spouštěč -> Běh agenta; Agentní API -> Běh agenta; CLI -> Běh agenta; Delegace -> Běh agenta: jeden krok, pod identitou volajícího; Běh agenta -> Sandbox: tah; Sandbox -> Broker: každé volání nástroje a modelu; Broker -> Poskytovatel LLM: kontrola připnutého modelu a měsíčního rozpočtu; Broker -> Data: vynucení výsledného oprávnění
caption: Každý vstup končí stejným typem běhu; sandbox nemá žádné přihlašovací údaje a broker kontroluje každé volání.
```

**Oprávnění se vynucuje průběžně.** Každý požadavek agenta běží pod omezenou
identitou (`AgentPrincipal`), jejíž oprávnění je průnikem aktuálních grantů
vlastníka a rozsahu agenta, plus položky, které agentovi přímo udělil jiný
admin než vlastník. Přepočítává se při každém volání přes broker, takže
odebraný grant platí od dalšího volání nástroje. Agent nikdy nezdědí
administrátorská práva vlastníka. Když sdíleného agenta používá někdo jiný,
nese identita i toho, kdo se ptá, a pravidla přístupu k tabulkám se vážou na
něj.

**Sandbox nemá přihlašovací údaje.** Každé volání modelu, Agnes nebo MCP jde
přes broker, který na straně serveru přidá skutečný klíč a nejdřív ověří
připnutý model (`model_not_allowed`) a měsíční rozpočet tokenů
(`token_budget_monthly`, `429 budget_exhausted`). Denní limit výdajů na AI
pro každého člověka je samostatný strop, který se nuluje o půlnoci UTC.

**Každý běh má záznam.** Ať ho spustil chat, plán, spouštěč, API nebo CLI,
běh má jeden záznam se stavem, spotřebou, `end_reason` (`completed`,
`max_turns`, `context_exhausted`, `budget_exhausted`, `unknown`, …) a odkazem
na konverzaci. Přepis běhu obsahuje volání nástrojů i případné nákupy
z peněženky. U sdíleného agenta vidí kolega obsah jen svých běhů: cizí běhy
mají `content_withheld: true` a jejich přepis vrátí
`403 run_transcript_forbidden`. Přepisy a důvody ukončení vyžadují app-state
na Postgresu.

**Běhy ve frontě mají lhůtu na start.** Běhy na pozadí, podle plánu a ze
spouštěčů čekají ve frontě. Běh, který čeká déle než 15 minut od přijetí, se
vůbec nespustí a skončí chybou `start_deadline_passed` (lhůtu může admin
změnit v Server configuration).

**Trvalé běhy (durable runs).** Se zapnutým `agent_job_durable_runs` se běhy
z agentního API, plánů, spouštěčů a sledování artifactů zakládají jako trvalé
úlohy `agent_run`. Dokončí je gateway, která drží danou session, když tah
skončí, a nemusí kvůli tomu čekat obsazený slot workeru. Vyžaduje Postgres a
zapnutý chat; zapínejte až ve chvíli, kdy všechny gatewaye a workery běží na
verzi, která tyto úlohy zpracuje.

**Delegace má jednu úroveň a běží pod volajícím.** Když agent A deleguje,
agent B začne jako nová podřízená konverzace pod identitou původního
volajícího. Podřízený agent už dál delegovat nemůže a jeden tah deleguje
nejvýš jednou.

**Spouštěče jsou podepsané a mají limit.** Každý spouštěč má vlastní URL,
podpisový klíč zobrazený jen jednou, šablonu promptu, filtry událostí a
obsahu a hodinový limit počtu spuštění. Hodnoty z příchozích dat jsou
zabalené do značky `<untrusted_external_content>`, aby je agent bral jako
data, ne jako pokyny. Odesílatel dostane jen `202` a id běhu, nikdy odpověď.
Běh probíhá pod identitou vlastníka agenta.

**Poznámky k nastavení.**

| Funkce | Přepínač | Kdo ji zapíná | Vyžaduje |
|---|---|---|---|
| Agenti | `agent_profiles` (zapnuto) | Jen provozovatel (`editable=False`, restart) | — |
| Příchozí spouštěče | `agent_inbound_triggers` (vypnuto) | Jen provozovatel (`editable=False`; v `instance.yaml` `agents.inbound_triggers.enabled`) | Postgres |
| Trvalé běhy | `agent_job_durable_runs` (vypnuto) | Admin, Server configuration | Postgres, zapnutý chat |
| Zastavení běhu | `agent_run_cancel` (vypnuto) | Admin, Server configuration | Postgres |
| Hlasové hovory | `voice_calls` (vypnuto) | Admin, Server configuration | Postgres, klíče pro hlas |

## Jak na tom stavět {#build}

### Kompletní příklad: shrnutí na pracovní dny, na které se zeptá i váš skript

**Předpoklady.** Webový chat je zapnutý pro vaše skupiny. Vlastníte agenta
s adresou `pipeline-digest`, jeho rozsah je plně vybraný (u nového agenta
výchozí stav), má připojený obchodní datový balíček a je označený jako
připravený. Příkazy pro nastavení níže vyžadují interaktivní přihlášení;
s osobním přístupovým tokenem server odpoví `403` a tyto kroky pak udělejte
na stránce **Agents**.

```bash
agnes agent scope set pipeline-digest --data-package <sales-package-id>
agnes agent schedule add pipeline-digest --name weekday-digest \
  --schedule "cron 0 7 * * 1-5" --prompt "Summarise yesterday's pipeline changes"
agnes agent token pipeline-digest --name digest-script
```

Plán se spustí od pondělí do pátku v 7:00 UTC; poprvé v nejbližší čas, který
mu odpovídá. Token se vypíše jen jednou a smí jednat jen za tohoto agenta.
Váš skript se pak zeptá stejného agenta:

```bash
curl -sS -X POST https://<your-agnes>/api/v1/agents/pipeline-digest/responses \
  -H "Authorization: Bearer $AGENT_TOKEN" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: $(uuidgen)" \
  -d '{"input": "Which five deals moved stage yesterday?", "timeout_s": 120}'
```

**Očekávaný výsledek.** `200` s poli `answer`, `session_id`, `response_id` a
`usage`. Když agent v čase `timeout_s` ještě pracuje, přijde `202` s `job_id`
(obvykle i s `run_id`): požadavek neposílejte znovu, výsledek si vyzvedněte
přes `GET /api/v1/jobs/{job_id}` se stejným tokenem. S
`"response_format": {"type": "json_schema", "schema": {...}}` dostanete
ověřený objekt `parsed`.

**Běžné chyby.** `403 agent_pat_wrong_agent` (token patří jinému agentovi),
`403 chat_access_denied` (účet nesmí používat chat),
`403 agent_not_selected_mode` při vydání tokenu pro agenta, jehož rozsah není
plně vybraný, a `429 concurrency_cap` s poli `open`, `cap` a seznamem
konverzací, které drží sloty. Opakování se stejným `Idempotency-Key` nikdy
nespustí druhý běh.

### Přehled

Tělo požadavku: `input` (povinné), `background`, `timeout_s`, `metadata`,
`response_format`, `mandate` (rozpočet na útratu pro jeden běh, viz
[Agenti, kteří umí platit](p11-agent-wallet)).

| Potřeba | Cesta |
|---|---|
| Správa agentů, rozsahu, tokenů a paměti | `/api/v1/agents`, `PUT /api/v1/agents/{agent_id}/scope`, `POST /api/v1/agents/{agent_id}/tokens`, `/api/v1/agents/{agent_id}/memories` |
| Plány | `/api/v1/agents/{slug}/schedules` |
| Spouštěče (vlastník) a jejich spuštění (odesílatel) | `/api/v1/agents/{slug}/triggers`, `POST /api/v1/triggers/{trigger_id}/fire` |
| Odchozí webhooky po dokončení úlohy | `/api/v1/agents/{slug}/webhooks` |
| Běhy a jejich přepisy | `GET /api/v1/agents/{slug}/runs`, `.../runs/{run_id}/transcript` |
| Zrušení běhu | `POST /api/v1/agent-runs/{run_id}/cancel` |
| Admin: smazání agenta, zneplatnění tokenů | `DELETE /api/admin/agents/{agent_id}`, `POST /api/admin/agents/{agent_id}/revoke-tokens` |

CLI:

```bash
agnes agent list
agnes agent create "Pipeline digest" --description "Weekday pipeline summary" --status draft
agnes chat pipeline-digest
agnes agent ask pipeline-digest "What changed since Friday?" --background
agnes agent job <job-id> --wait
agnes agent runs pipeline-digest
agnes agent run show pipeline-digest <run-id> --transcript
agnes agent run cancel <run-id>
agnes agent memory list pipeline-digest
agnes agent scope set pipeline-digest --slack-channel <channel-id>
agnes agent trigger create pipeline-digest --name tickets --verifier agnes --prompt-file ./prompt.j2 --event ticket.created
```

MCP (z Claude, Cursoru nebo jiného klienta připojeného k Agnes): `agent_ask`,
u delších běhů pak `agent_job_get`, dále `agent_runs`, `agent_run_transcript`,
`agent_run_cancel` a `agent_session_files` pro stažení souborů, které běh
vytvořil.

## Jak to rozšířit {#extend}

- **Propojení (MCP zdroje)** — v **Capabilities** připojíte jakýkoli MCP
  server, který admin zaregistroval; nástroje, které mění data, potřebují od
  admina grant pro zápis.
- **Přihlašovací údaje agenta** — agent může mít vlastní token k MCP zdroji
  nebo token pro github.com omezený na vyjmenované repozitáře, takže běhy bez
  dozoru jednají pod identitou agenta (`agnes agent credential set`).
- **Příchozí spouštěče** — ověřovače pro `agnes` (obecné HMAC), `github` a
  `linear`; běh může spustit každý systém, který umí podepsat webhook.
- **Odchozí webhooky** — události `job.completed` / `job.failed` podepsané
  hlavičkou `x-agnes-signature`, kterými agenta zapojíte do dalších procesů.
- **Recepty** — hotové příklady v repozitáři: autonomní agent, který z tiketu
  udělá pull request, agent na přípravu oznámení přiřazený ke slackovému
  kanálu a retrospektivní smyčka, ve které se programovací agent učí z toho,
  jak jeho pull requesty dopadly.

## Co chystáme {#next}

Navrženo, **zatím není k dispozici**:

- Vlastní stránka každého agenta (`/agents/<slug>`) s jeho běhy, připnutí
  agenti v bočním panelu a vložený chat.
- Uložení otázky, kterou položil běh bez dozoru, aby na ni mohl člověk
  odpovědět a běh pokračoval, včetně push notifikací.
- Stránka pro kontrolu poznámek agenta; dnes se kontrolují v CLI nebo přes
  API.

## Kde se dozvědět víc {#more}

- Uživatelská příručka: `/documentation/agents`; hlas: `/documentation/voice-calls`
- [Ptejte se Agnes](p01-ask-agnes) — chat, Slack a hlas
- [Firemní data a přístup](p02-trusted-data) — co může agent připojit
- [Skills a pluginy](p08-skills-and-plugins) — schopnosti agenta
- [Připojte své nástroje](p09-your-tools) — CLI a MCP
- [Řízení, soukromí a náklady](p10-governance)
- [Agenti, kteří umí platit](p11-agent-wallet)
- [Technický průvodce](t-technical-deep-dive) — běhové prostředí agentů
