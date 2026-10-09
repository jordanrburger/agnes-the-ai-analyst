# Ptejte se Agnes

**V Agnes:** Chat, Slack

Zeptejte se na data své organizace běžnou řečí a dostanete odpověď, u které je vidět, z čeho vznikla.

> **Stav:** Zapíná admin

**Předpoklady:** admin zapne webový chat a přidělí ho vaší skupině; instance potřebuje klíč k poskytovateli AI.

## Proč na tom záleží {#why}

Většina pracovních otázek je drobná: kolik nových zákazníků přibylo minulý
měsíc, proč v březnu klesl jeden region. Odpovědět na ně obvykle umí jen ten,
kdo ví, kterou tabulku a kterou definici použít – a kdo se ptal, často nevidí,
jak číslo vzniklo.

V chatu se ptáte vlastními slovy. Agnes vyhledá tabulky, definice a dokumenty,
ke kterým máte přístup **vy**, spustí dotazy a odpoví číslem, grafem nebo
souborem. Pod odpovědí uvede zdroje, o které se podle svých slov opírá,
a upozorní, když u čísla žádný zdroj není. Víte tak, co si ověřit, než číslo
pošlete dál.

**Příklad.** Vedoucí obchodu se zeptá: „Jak se vyvíjely tržby za posledních
12 měsíců podle regionů?“ Agnes použije zaregistrovanou definici tržeb,
nakreslí graf a pod něj uvede tabulku tržeb i metriku. Pak se doptá: „Proč
Evropa v březnu klesla? Zkontroluj vratky.“ a „Vyexportuj to do Excelu.“
Později se z telefonu doptá ve Slacku; obě konverzace najde v jednom seznamu.

Chat, agent, artefakt, nebo datová aplikace? Viz
[Co kdy použít?](p00-front#which).

## Co můžete dělat {#can-do}

**Ptát se ve webovém chatu** · Zapíná admin — Napíšete otázku a sledujete,
jaké kroky Agnes dělá. Úvodní otázky pod polem pro zprávu napoví, na co se
ptát.

**Ověřit, z čeho odpověď vznikla** · Zapíná admin — Odpověď s číslem má řádek
**Sources** (zdroje): tabulky, definice a dokumenty, které uvádí. Uvedený
zdroj, na který odpověď vůbec nesáhla, je označený jako neověřený; číslo bez
uvedeného zdroje ukazuje **none declared** (nic neuvedeno).

**Používat oficiální definice** · Dostupné — Definice jsou zapnuté na každé
instanci (viz [Metriky a byznysové definice](p03-trusted-numbers)). V chatu
Agnes před výpočtem metriky hledá zaregistrovanou definici; definice odpověď
vede, ale nezaručuje. **Předpoklady:** webový chat, který zapíná admin.

**Začít přehledem vašich dat** · Zapíná admin — Nový chat začne krátkým
přehledem tabulek, které používáte nejčastěji, metrik a sémantických modelů,
ke kterým máte přístup, takže odpověď naplánuje rychleji. Ukáže jen to, co
byste si dohledali i sami, a to ve stavu z chvíle, kdy chat začal.

**Přiložit soubor a dostat soubor zpět** · Zapíná admin — Přidáte tabulku,
PDF nebo publikovaný artefakt. Zpět dostanete graf, soubor pro Excel nebo
CSV, dokument či prezentaci a uložíte je do **Library** (knihovny) nebo
publikujete.

**Vybrat, který agent odpovídá** · Zapíná admin — Agenta zvolíte nahoře
v novém chatu; celá konverzace pak běží jako on. Viz
[Agenti, kteří pracují za vás](p05-agents).

**Sdílet konverzaci (co-drive)** · Zapíná admin — Pozvete kolegu do nové
společné konverzace, kterou řídíte oba. Každý v ní vidí jen to, k čemu mají
přístup všichni aktuální účastníci zároveň. V seznamu **Chats** je označená
**Shared** nebo **Shared with you**. **Předpoklady:** pozvaný má přístup
k chatu; pozvánka se zatím posílá přes API (webový chat tlačítko Invite ještě
nemá); do sdílené konverzace nejde nahrát soubor.

**Schvalovat riskantní akce** · Dostupné — Některé akce se nejdřív zeptají:
**Allow once**, **Allow for session** nebo **Deny**. Odmítnout je vždy
bezpečné.

**Udržovat konverzace v pořádku** · Zapíná admin — V **Chats** konverzace
hledáte, připínáte, přejmenováváte, archivujete a mažete.

**Nechat chat pamatovat si vaše preference** · Zapíná admin — Chat může
navrhnout poznámku typu „odpovídej česky“; uloží se, až když stisknete
**Save**, a všechny poznámky najdete v **What Agnes remembers**.

**Ptát se ze Slacku** · Zapíná admin — Jakmile je aplikace Agnes ve Slacku
nainstalovaná, propojíte si účet a ptáte se v přímé zprávě, příkazem
`/agnes` nebo zmínkou aplikace. Přístup máte stejný jako na webu.

**Zavolat agentovi** · Experimentální — Stisknete **Call** na kartě agenta
nebo vytočíte jeho číslo a věc s ním proberete nahlas; přepis se objeví
v chatech. Hovor neumí vyhledávat v datech. **Předpoklady:** app-state
v Postgresu a klíč k řečovému modelu; telefonní hovory navíc potřebují
telefonního operátora.

Telegram jen doručuje upozornění; ptát se ho nemůžete (viz
[Řízení, soukromí a náklady](p10-governance)).

## Jak to vypadá {#looks}

```screenshot
path: /chat
state: an answered question with a chart, the Sources row (one chip marked unverified) and the collapsed Assumptions row, two suggested follow-ups below
crop: conversation area, without the navigation rail
caption: Odpověď s číslem má řádek Sources, který vypíše zdroje, o které se odpověď opírá, a když žádný uvedený není, řekne to.
```

```screenshot
path: /chat
state: an empty new chat with starter questions under the message box and the agent picker at the top
crop: message box, starter questions and agent picker
caption: Úvodní otázky napoví, na co se ptát podle toho, k čemu máte přístup.
```

```screenshot
path: /chats
state: list with 8+ conversations, one pinned, one labelled Slack DM, one labelled Shared with you
crop: list area only, without the rail
caption: Webové, slackové, sdílené i hlasové konverzace jsou v jednom seznamu.
```

**Krok za krokem.** Otevřete **New chat** a zeptejte se: „Kolik nových
zákazníků jsme minulý měsíc získali, podle zemí?“ Rozbalte řádek **Sources**:
čip tabulky otevře tabulku, čip metriky její definici. Napište „Vyexportuj to
do Excelu“ a zvolte **Download** nebo **Save to Library**.

## Kdo to řídí {#controls}

- **Váš přístup.** Vidíte to, co mají přidělené vaše skupiny, takže dva
  kolegové můžou na stejnou otázku dostat různé odpovědi. Sdílený agent
  pracuje s přístupem svého vlastníka, zúženým na jeho rozsah, ale pravidla
  pro řádky platí pro vás. Ve sdílené konverzaci má každý jen to, k čemu
  mají přístup všichni účastníci.
- **Admini** zapínají webový chat a přidělují ho skupinám, instalují Slack
  a zapínají paměť chatu a hlasové hovory. Schválit akci jde jen ve webovém
  chatu.
- **Limity.** Každý má strop na počet současně běžících konverzací a denní
  limit útraty za AI. Nezvykle drahá odpověď se zastaví, dokud nestisknete
  **Continue**.
- **Soukromí.** Admini můžou číst přepisy konverzací. Ve sdílené konverzaci
  vidí každý všechno, co v ní zaznělo. Z hovoru Agnes uchovává text, ne
  zvuk.

---

*Níže: pro vývojáře*

## Jak to funguje {#how}

```diagram
title: Jeden tah chatu
kind: sequence
nodes: Uživatel; Webový chat; Gateway (ChatManager); Sandbox; Broker; Poskytovatel LLM; Nástroje a data Agnes (MCP / REST, DuckDB)
edges: Uživatel -> Webový chat: otázka; Webový chat -> Gateway (ChatManager): zpráva přes WebSocket; Gateway (ChatManager) -> Sandbox: spustí nebo obnoví relaci; Sandbox -> Broker: volání modelu s lístkem; Broker -> Poskytovatel LLM: požadavek se skutečným klíčem; Sandbox -> Broker: volání nástroje; Broker -> Nástroje a data Agnes (MCP / REST, DuckDB): přehráno pod identitou relace; Gateway (ChatManager) -> Webový chat: průběžné kroky a odpověď
caption: Sandbox nemá žádné přihlašovací údaje. Každé volání modelu i nástroje jde přes broker: ten před doplněním skutečného klíče zkontroluje model a rozpočet a volání nástrojů přehraje pod identitou relace, s živou kontrolou přístupu.
```

Každá konverzace běží ve vlastním sandboxu. Před startem pro ni Agnes připraví
pracovní prostor: instrukce zúžené na přístup daného člověka, pluginy
a skills z jeho stacku, firemní paměť, uložené poznámky a případně profil
agenta. Sandbox nedrží žádný skutečný klíč. Volání modelu jdou přes
**broker**, který zkontroluje zvolený model a rozpočet a klíč poskytovatele
doplní na serveru. Volání nástrojů se přehrávají uvnitř Agnes pod identitou
relace, která se skládá znovu při každém požadavku:

- běžná relace jedná jako přihlášený uživatel;
- relace agenta používá `AgentPrincipal` (oprávnění odvozená od vlastníka ∩
  rozsah agenta, plus položky, které agentovi přímo přidělil admin), přičemž
  pravidla pro řádky se váží na toho, kdo se ptá;
- sdílená relace (co-drive) používá `SessionPrincipal`: průnik oprávnění
  všech živých účastníků (`left_at IS NULL`), nikdy zkratku přes práva admina
  (`app/auth/session_principal.py`).

Sdílená konverzace vzniká odbočením z osobní relace vlastníka
(`POST /api/chat/{session_id}/invite`). Pozvaný si pak vyžádá jednorázový
lístek přes `POST /api/chat/{session_id}/join-ticket` a otevře vrácený
WebSocket `/api/chat/sessions/{id}/join?ticket=<ticket>`, který před
připojením znovu ověří účast. Na vestavěném poskytovateli chatu `kai-agent`
sdílený tah nedosáhne na žádné nástroje Agnes
(`403 mcp_not_available_to_co_session`), místo aby běžel se širším přístupem.

Řádek **Sources** se skládá z toho, co odpověď sama uvede; každý uvedený zdroj
se pak porovná s tím, co tah opravdu spustil. Není to úplný záznam o původu
dat: odpověď, která nic neuvede a nevykreslí žádné číslo, řádek nemá.

Slack a hlasové hovory používají stejný mechanismus relací pod identitou
propojeného člověka. Telegramový bot je samostatná služba, která propojuje
účty a doručuje upozornění; relace chatu nespouští.

## Jak na tom stavět {#build}

**Úplný příklad: položit agentovi otázku přes REST.**

Předpoklady: na instanci je zapnutý webový chat (API relací běží na stejném
mechanismu), smíte používat agenta `<agent-slug>` a máte osobní přístupový
token z profilu.

```bash
curl -X POST https://<your-agnes>/api/v1/agents/<agent-slug>/sessions \
  -H "Authorization: Bearer <your-token>" \
  -H "Content-Type: application/json" -d '{}'
# 201 {"session_id": "<session-id>"}

curl -N -X POST https://<your-agnes>/api/v1/sessions/<session-id>/messages \
  -H "Authorization: Bearer <your-token>" \
  -H "Content-Type: application/json" \
  -d '{"input": "How many new customers did we sign last month?"}'
```

Očekávaný výsledek: proud událostí AG-UI (server-sent events), který začíná
`RUN_STARTED`, pokračuje kousky `TEXT_MESSAGE_CONTENT` (a událostmi volání
nástrojů) a končí `RUN_FINISHED`.

Typické chyby:

- `429` s `"code": "concurrency_cap"`: už vám běží tolik konverzací, kolik
  instance dovolí; odpověď je vypíše. Jednu dokončete nebo smažte a zkuste to
  znovu.
- `409 turn_in_flight`: na předchozí zprávu v této relaci se ještě odpovídá.
- `503 chat_disabled`: chat je na instanci vypnutý.

Totéž z terminálu:

```bash
agnes chat <agent-slug>                         # interaktivně, průběžně
agnes chat <agent-slug> --once "How many orders yesterday?"
agnes chat transcript <session-id>              # stejný text jako Copy transcript
agnes agent ask <agent-slug> "Summarize last week's refunds"
```

Přehled:

- Jednorázová odpověď bez relace: `POST /api/v1/agents/{slug}/responses`
  s `{"input": "..."}`; viz [Agenti, kteří pracují za vás](p05-agents).
- Počet vašich konverzací a limit: `GET /api/me` nebo `agnes status`.
- Co-drive: `POST /api/chat/{session_id}/invite` s
  `{"invitee_email": "..."}` (jen vlastník; pozvaný musí mít přístup k chatu),
  pak za pozvaného `POST /api/chat/{session_id}/join-ticket` a WebSocket
  z pole `ws` v odpovědi.
- MCP: `chat_skills` vypíše skills a příkazy dostupné v chatu;
  `chat_upload_file` vloží soubor do pracovního prostoru chatu.
- Hlasové nastavení vašeho agenta:
  `agnes agent voice-settings <agent-slug> --enabled --language cs`.

## Jak to rozšířit {#extend}

- **Skills a pluginy** ze stacku člověka se načtou do každého sandboxu chatu
  a objeví se v nabídce `/`. Viz [Skills a pluginy](p08-skills-and-plugins).
- **Agenti** dávají chatu roli, instrukce, rozsah dat a model; instrukce může
  agent brát z artefaktu. Viz [Agenti, kteří pracují za vás](p05-agents).
- **Firemní paměť** a osobní poznámky se před každou konverzací nahrají do
  pracovního prostoru. Viz [Firemní znalosti](p04-company-knowledge).
- **Zdroje MCP**, které zaregistruje admin, přidají do chatu externí nástroje
  podle přidělených oprávnění. Viz [Skills a pluginy](p08-skills-and-plugins).

## Co chystáme {#next}

- **Pozvání přímo z webového chatu.** Sdílení konverzace funguje přes API od
  začátku do konce, ale webový chat zatím nemá ovládací prvek Invite ani
  seznam účastníků. Zatím není k dispozici.

## Kde se dozvědět víc {#more}

- Uživatelská příručka: *Chats, files and sharing*, *Asking good questions*,
  *What the chat knows about your data*, *What the chat remembers about you*,
  *Calling an agent* (v `/documentation`).
- Související stránky: [Metriky a byznysové definice](p03-trusted-numbers),
  [Firemní znalosti](p04-company-knowledge),
  [Agenti, kteří pracují za vás](p05-agents),
  [Publikujte a spolupracujte](p06-artifacts),
  [Připojte své nástroje](p09-your-tools),
  [Řízení, soukromí a náklady](p10-governance),
  [Technický průvodce](t-technical-deep-dive).
