# Připojte své nástroje

**V Agnes:** MCP connector, CLI, Claude Code, Codex

Používejte data, definice a skills z Agnes v AI nástrojích, ve kterých už pracujete, s vlastními oprávněními.

> **Stav:** Dostupné

**Předpoklady:** účet v Agnes s přístupem k nějakým datům; ve workspacu Claude Team nebo Enterprise přidá konektor admin daného workspacu.

## Proč na tom záleží {#why}

Spousta lidí už má svého oblíbeného AI asistenta. Když firemní data leží
jinde, vkládají do něj exporty nebo ho nechají hádat – a odpovědi pak stojí na
zastaralých kopiích nebo na špatné definici metriky.

Agnes tyto nástroje nenahrazuje, ale připojuje se k nim. Do asistenta přidáte
jeden konektor, případně si připravíte jednu složku pro Claude Code nebo Codex,
a asistent dostane data, definice, skills a znalosti, které máte v Agnes –
s vašimi oprávněními. Tato stránka je o nástrojích, které si přinesete;
jak se ptát přímo ve webovém chatu Agnes nebo ve Slacku, popisuje stránka
[Ptejte se Agnes](p01-ask-agnes).

**Příklad.** Produktová manažerka pracuje v Claude Desktop. Jednou přidá
konektor Agnes, přihlásí se v prohlížeči a ve stejném okně, kde píše zadání, se
zeptá: „Use Agnes to show last month's churn by plan.“ Její kolega analytik
používá příkazový nástroj `agnes`, který mu na notebook zkopíruje data, ke
kterým má přístup, a analyzuje je v Claude Code – s oficiálním SQL metrik
vždy po ruce.

## Co můžete dělat {#can-do}

**Připojit asistenta jednou adresou** · Dostupné — Adresu konektoru
zkopírujete na stránce **How it works** → **Set up your tools**, přidáte ji do
Claude Desktop, Claude.ai, Claude Code, Cursoru, VS Code, ChatGPT nebo Codexu
a jednou se přihlásíte v prohlížeči.

**Používat tam svá data a definice** · Dostupné — Asistent vypíše tabulky,
ke kterým máte přístup, ukáže sloupce a ukázkové řádky, spustí dotaz, najde
definici metriky nebo pojem z glosáře, prohledá firemní znalosti a vaši
**Library** (knihovnu) a přečte si uživatelskou příručku Agnes. Artefakty,
datové aplikace a agenti jsou k dispozici tam, kde je má instance zapnuté.

**Připojit se bez přihlášení v prohlížeči** · Dostupné — Stránka **Connect
your editor** vám vydá osobní token a nastavení připravené ke vložení pro
Claude Code, Cursor a VS Code. Token se ukáže jen jednou a platí rok.

**Pracovat se skutečnými daty v Claude Code nebo Codexu** · Dostupné —
Příkazový nástroj `agnes` připraví pracovní složku: stáhne data, ke kterým
máte přístup, nainstaluje vaše skills a pluginy a asistentovi vysvětlí, jak se
dotazovat bezpečně. Při každém startu relace na pozadí aktualizuje nástroj,
pluginy i data a upozorní vás, když je potřeba něco udělat – třeba když vám
brzy vyprší přihlášení.

**Mít Agnes v každém projektu** · Dostupné — Jedním příkazem zpřístupníte své
skills a datové nástroje ve všech složkách na počítači, nejen v pracovní
složce.

**Serverové nástroje v Claude Code všude** · Zapíná admin — Přidá serverové
nástroje Agnes do Claude Code v každé složce, vedle místních datových
nástrojů. Codex je dostane i bez tohoto přepínače.

Telegram, e-mail a Slack vám umí doručovat upozornění z Agnes; jsou to kanály
pro upozornění, ne AI nástroje, které byste připojovali. Viz
[Řízení, soukromí a náklady](p10-governance).

## Jak to vypadá {#looks}

```screenshot
path: /how-it-works#connect
state: Set up your tools section, "Connect your AI tool" tab active, connector URL with copy button, tool tabs with Claude Desktop selected
crop: the Set up your tools card only
caption: Jedna adresa konektoru a krátký návod pro každý nástroj.
```

```screenshot
path: /how-it-works#cli
state: "Terminal & data agent" tab active, step 1 with the masked login command and Copy the command button
crop: the tabbed card only
caption: Nastavení příkazového nástroje; přihlašovací token se na obrazovce nikdy neukáže.
```

```screenshot
path: (Claude Desktop, external)
state: a Claude Desktop chat where the user asked "What tables are available in Agnes?" and the Agnes connector returned a list
crop: the conversation only; no personal account details visible
caption: Po připojení vám váš vlastní asistent odpovídá z Agnes s vašimi oprávněními.
```

**Krok za krokem: připojení Claude Desktop.** V Agnes otevřete **How it
works** → **Set up your tools** a zkopírujte adresu konektoru. V Claude Desktop
otevřete Settings → Connectors → **Add custom connector** a adresu vložte.
V okně prohlížeče, které se otevře, se přihlaste do Agnes a klikněte na
**Allow**. Zeptejte se „What tables are available in Agnes?“; když se objeví
seznam, připojení funguje. V Claude Team nebo Enterprise smí konektor přidat
jen admin workspacu; tlačítko **Copy request for your admin** vám zprávu pro
něj připraví.

## Kdo to řídí {#controls}

- **Váš přístup.** Konektor i příkazový nástroj jednají za vás: vidíte to, co
  mají přidělené vaše skupiny. Tabulka, kterou v Agnes neotevřete, se
  neobjeví ani v Claude, Cursoru nebo terminálu. Agent, kterého z nástroje
  zavoláte, pracuje s přístupem svého vlastníka zúženým na jeho rozsah, ale
  pravidla pro řádky platí pro vás.
- **Kam putují vaše data.** Cokoli si asistent z Agnes přečte (výsledky
  dotazů, definice, text dokumentů), se stane součástí vaší konverzace s tímto
  nástrojem a zpracuje ho poskytovatel AI, který za nástrojem stojí – podle
  smlouvy vaší organizace s tímto dodavatelem. Agnes sama tomuto poskytovateli
  nic neposílá; jen odpovídá na dotazy vašeho nástroje. S příkazovým nástrojem
  se tabulky, ke kterým máte přístup, zkopírují na váš notebook a řádky,
  které si asistent přečte, se k jeho poskytovateli dostanou stejně.
  Asistenti, kteří běží v cloudu svého dodavatele, třeba ChatGPT nebo
  Claude.ai, se k Agnes připojují z internetu; instance v privátní síti pro ně
  potřebuje cestu, kterou otevře váš provozovatel.
- **Nahrávání relací.** Relace Claude Code a Codexu z pracovní složky se po
  skončení nahrají do Agnes, včetně výsledků dotazů, které se v nich
  zobrazily, aby se z nich tým mohl učit. Svoje vidíte vy, všechny vidí
  admini. Příkazem `/agnes-private` (v Codexu `agnes mark-private`) relaci
  udržíte mimo záznam.
- **Přihlášení.** Přihlášení příkazového nástroje platí 90 dní, token pro
  editor rok. Na profilu najdete všechny své tokeny a kterýkoli můžete zrušit.
- **Admini** můžou skrýt stránky s nastavením konektoru a rozhodují, které
  externí nástroje se k vašemu asistentovi dostanou. Drahé dotazy do datového
  skladu zastaví pojistka nákladů a navrhne místo toho menší snímek dat.

---

*Níže: pro vývojáře*

## Jak to funguje {#how}

```diagram
title: Cesty do Agnes z vlastních nástrojů
kind: context
nodes: Claude / ChatGPT / Cursor / VS Code; Claude Code; Codex; agnes CLI; Místní pracovní složka (parquet + DuckDB); MCP server Agnes (/api/mcp/http); REST API Agnes; Řízení přístupu (skupiny, oprávnění, pravidla); Poskytovatel modelu uživatelova nástroje
edges: Claude / ChatGPT / Cursor / VS Code -> MCP server Agnes (/api/mcp/http): vzdálené MCP, přihlášení přes OAuth; Claude Code -> agnes CLI: místní datové nástroje (agnes); Codex -> agnes CLI: místní datové nástroje (agnes); Codex -> MCP server Agnes (/api/mcp/http): serverové nástroje (agnes_server); agnes CLI -> REST API Agnes: pull, query, push; agnes CLI -> Místní pracovní složka (parquet + DuckDB): stažená data; MCP server Agnes (/api/mcp/http) -> Řízení přístupu (skupiny, oprávnění, pravidla): každé volání jako uživatel; REST API Agnes -> Řízení přístupu (skupiny, oprávnění, pravidla): každé volání jako uživatel; Claude / ChatGPT / Cursor / VS Code -> Poskytovatel modelu uživatelova nástroje: konverzace včetně výsledků nástrojů; Claude Code -> Poskytovatel modelu uživatelova nástroje: konverzace včetně výsledků nástrojů
caption: Každá cesta do Agnes končí u stejné kontroly přístupu; co si nástroj přečte, putuje dál k jeho vlastnímu poskytovateli modelu, mimo Agnes.
```

**Konektor** je MCP server (Model Context Protocol, standardní způsob, jak AI
nástroje připojují externí služby), dostupný přes Streamable HTTP na
`/api/mcp/http` s přihlášením přes OAuth 2.1. Jako bearer token funguje
i osobní přístupový token; `/api/mcp/sse` zůstává pro starší klienty. Nástroje
jsou definované na jednom místě (`app/api/mcp/foundation_tools.py`) a sdílí je
i webový chat.

**CLI** komunikuje s REST API Agnes. `agnes pull` stáhne parquet soubory
tabulek, ke kterým máte přístup (jen ty změněné), a postaví nad nimi místní
pohledy v DuckDB. `agnes query` běží lokálně, když jsou data na vašem počítači,
jinak se přesune na server a řekne, kde běžel. Tabulky v režimu `remote`
zůstávají v datovém skladu; `agnes snapshot create` zkopíruje jejich
filtrovanou část. Tabulky jen pro server se nikdy nešíří jako sdílený soubor,
ale způsobilé tabulky chráněné pravidly můžou dorazit jako snímek
vyfiltrovaný pro konkrétního volajícího.

**Claude Code a Codex.** Pracovní složka zaregistruje místní MCP server
`agnes` (dotazy, snímky, pull). Codex navíc dostane serverový `agnes_server`,
jehož token se při každém startu získá z `agnes mcp headers` a nikdy se
nezapíše do konfigurace klienta; Claude Code ho dostane v uživatelské vrstvě,
když je zapnutý přepínač `claude_http_mcp`, nebo konektor přidáte sami přes
`claude mcp add`. Háčky pracovní složky spouštějí `agnes update` na začátku
relace a `agnes push` na jejím konci; háčky Codexu je potřeba jednou
schválit příkazem `/hooks`.

**Odchozí provoz.** Příloha A on-prem dokumentace (*What leaves your network*)
uvádí cíle, které volá sama Agnes. Volání uživatelova nástroje k jeho vlastnímu
poskytovateli modelu v ní není: ten provoz jde z nástroje, ne z Agnes.

## Jak na tom stavět {#build}

**Úplný příklad: dotaz na data Agnes z terminálu.**

Předpoklady: macOS nebo Linux a účet v Agnes s přístupem alespoň k jedné
tabulce.

```bash
curl -fsSL https://<your-agnes>/cli/install.sh | bash
agnes auth login --server https://<your-agnes>     # přihlášení v prohlížeči, token na 90 dní
agnes onboard --server-url https://<your-agnes> --workspace .
agnes catalog                                      # tabulky a způsob dotazování
agnes schema <table>
agnes query "SELECT region, COUNT(*) FROM <table> GROUP BY 1"
```

Očekávaný výsledek: `agnes catalog` vypíše vaše tabulky s režimem dotazování
a dotaz vypíše malou tabulku výsledků, a pokud běžel na serveru místo
lokálně, i poznámku `[scope]`. Prázdný katalog je v pořádku: zatím nemáte
přidělenou žádnou tabulku.

Typická chyba: dotaz na velkou tabulku BigQuery v režimu `remote` odmítnutý
s `remote_scan_too_large`. Zužte ho snímkem:

```bash
agnes snapshot create <table> --select a,b --where "<predicate>" --estimate
agnes snapshot create <table> --select a,b --where "<predicate>" --as recent
agnes query "SELECT COUNT(*) FROM recent"
```

Přidání konektoru do klienta:

```bash
claude mcp add --scope user --transport http agnes https://<your-agnes>/api/mcp/http
codex mcp add agnes_server --url https://<your-agnes>/api/mcp/http
```

Přehled:

- Pracovní složka pro Codex: `agnes onboard --server-url https://<your-agnes> --workspace . --client codex`.
- Všude na počítači: `agnes global enable` (`--client codex`),
  `agnes global status`, `agnes doctor`.
- Stav přihlášení: `agnes auth status`. Uživatelská příručka v terminálu:
  `agnes docs list`, `agnes docs show <slug>`.
- Metriky: `agnes catalog --metrics --show revenue/mrr`.
- Průběžné nahrávání relací: `agnes telemetry enable`.
- Claude Cowork: **How it works** → **Advanced & reference** nabízí vaše
  pluginy jako balíčky k nahrání mezi osobní pluginy.
- Vybrané MCP nástroje: `catalog`, `schema`, `describe`, `query`,
  `metrics_list`, `metric_get`, `glossary_search`, `knowledge_search`,
  `skills`, `documentation_search`, `documentation_get`, `whoami`.

## Jak to rozšířit {#extend}

- **Zdroje MCP.** Admin zaregistruje externí MCP servery; jejich nástroje se
  objeví v každém připojeném asistentovi podle přidělených oprávnění. Viz
  [Skills a pluginy](p08-skills-and-plugins).
- **Pluginy a skills** se do Claude Code, Codexu a Coworku dostanou přes váš
  stack. Viz [Skills a pluginy](p08-skills-and-plugins).
- **Skriptování.** Většina příkazů CLI umí `--json`; `agnes chat <slug>
  --jsonl` vede konverzaci ve strojově čitelné podobě. Viz
  [Agenti, kteří pracují za vás](p05-agents).
- **Další místní klienti.** Podporovaní místní klienti jsou Claude Code
  a Codex; seznam klientů je definovaný na jednom místě (`cli/clients/`).

## Co chystáme {#next}

Pro tuto stránku tu není uvedená žádná navržená a dosud nedodaná práce.

## Kde se dozvědět víc {#more}

- Uživatelská příručka: *Connecting your AI tools*, *The Agnes CLI and Claude
  Code*, *Using Agnes from Codex*, *Privacy and your data* (v
  `/documentation`) a stránka **How it works** pro nastavení.
- Související stránky: [Ptejte se Agnes](p01-ask-agnes),
  [Firemní data a přístup](p02-trusted-data),
  [Metriky a byznysové definice](p03-trusted-numbers),
  [Skills a pluginy](p08-skills-and-plugins),
  [Řízení, soukromí a náklady](p10-governance),
  [Technický průvodce](t-technical-deep-dive).
