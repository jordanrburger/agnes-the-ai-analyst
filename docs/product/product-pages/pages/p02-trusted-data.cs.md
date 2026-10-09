# Firemní data a přístup

**V Agnes:** Library, datové balíčky

Jeden katalog firemních dat, ve kterém každý vidí ty tabulky, které dostaly jeho skupiny.

> **Stav:** Dostupné

**Předpoklady:** datové balíčky, které správce přidělil vašim skupinám.

## Proč na tom záleží {#why}

Získat jedno číslo často znamená shánět správnou tabulku a správné
oprávnění. AI asistenti k tomu přidávají riziko: asistent napojený na
datový sklad přes jeden široký účet přečte mnohem víc než člověk, který se
ho ptá.

V Agnes správce jednou připojí datové zdroje, seskupí tabulky do **datových
balíčků** (anglicky *data packages*, třeba „Sales" nebo „Finance") a každý
balíček přidělí skupinám lidí. Všechny cesty k datům, od webového chatu po
plánovaného agenta, pak jdou přes stejný katalog a stejná pravidla.

**Konkrétní příklad.** Regionální obchodní manažerka se zeptá: „Jak se za
posledních 30 dní vyvíjely opakované objednávky podle zemí?" Agnes najde
tabulku objednávek v balíčku Sales, který manažerka má. Tabulka je velká a
zůstává v datovém skladu, takže tam Agnes pošle jeden filtrovaný dotaz a
odpoví. Kolega, který balíček Sales nemá, tuto tabulku v katalogu nevidí
a sám se na ni zeptat nemůže. Když mu ale manažerka nasdílí některého ze
svých agentů, může se zeptat přes něj: agent pracuje s jejím přístupem.
Pravidlo pro řádky na tabulce přitom platí pro kolegu, takže uvidí jen své
řádky.

## Co můžete dělat {#can-do}

**Vše na jednom místě** · Dostupné — Stránka **Library** (knihovna) ukazuje
datové balíčky, soubory a další zdroje, které smíte používat. U každého
řádku vidíte, jestli ho vaši agenti už používají. Když nějakou tabulku
nenajdete, většinou vám jen není přidělená; obraťte se na správce.

**Datové balíčky místo hledání tabulek** · Dostupné — Stránka balíčku
vypíše jeho tabulky s popisem, ukázkovými otázkami a známými záludnostmi.

**Prohlédnout si tabulku dřív, než se zeptáte** · Dostupné — Stránka
tabulky ukazuje sloupce, malou ukázku skutečných řádků, poznámky správce a
čas poslední aktualizace. Tlačítko **Ask Agnes** otevře chat, který začíná
právě od této tabulky.

**Data z mnoha systémů** · Dostupné — Správce připojí Keboola, Google
BigQuery, Jira, Databricks, Snowflake nebo nástroje na jiných MCP serverech.
Tabulkou se stanou i nahrané tabulky z Excelu a soubory CSV.

**Hledání v dokumentech ze SharePointu** · Zapíná admin — Dokumenty ze
SharePointu se načítají i s jejich oprávněními. Co s nimi můžete dělat,
popisuje stránka [Firemní znalosti](p04-company-knowledge).

**Kopírované a živé tabulky** · Dostupné — Většina tabulek se *pravidelně
kopíruje*: Agnes si je podle plánu stáhne, odpovědi jsou rychlé a data jsou
tak čerstvá jako poslední kopie. Velmi velké tabulky se *dotazují živě*:
zůstávají ve skladu, každá otázka jde tam, odpověď je aktuální a práci
odvede sklad (a může si ji naúčtovat).

**Bezpečnostní limity u živých dotazů** · Dostupné — Limity se liší podle
skladu. U BigQuery Agnes předem odhadne, kolik dat dotaz projde, a pokud je
odhad nad limitem, dotaz vůbec nespustí. Databricks předem odhadovat
neumí, takže Agnes omezí, kolik dat se smí vrátit, a odpověď, která na limit
narazila, odmítne, místo aby vrátila jen její část.

**Filtrovaná kopie pro vlastní analýzu** · Dostupné — Z velké živé tabulky
si do počítače zkopírujete jen řádky a sloupce, které potřebujete, a
předtím si ověříte velikost.
**Předpoklady:** příkazová řádka Agnes (CLI).

**BigQuery tak, jak ho vidí váš Google účet** · Zapíná admin — U tabulek,
které správce přepne do tohoto režimu, se Agnes ptá BigQuery vaším vlastním
Google účtem, takže dostanete ty řádky a sloupce, které vám BigQuery
povolí. Účet připojíte jednou na stránce **My connections** (moje
připojení).
**Předpoklady:** stav aplikace v Postgresu; přihlašování přes Google
nastavené provozovatelem; oprávnění k BigQuery pro každého uživatele v
Google Cloud.

**Ochrana řádků a sloupců uvnitř tabulky** · Zapíná admin — Správce k
tabulce připojí přístupovou politiku (*access policy*), takže třeba každé
nákladové středisko vidí jen své faktury a osobní sloupce jsou maskované.
Agnes vám řekne, že se díváte jen na výsek.

## Jak to vypadá {#looks}

```screenshot
path: /library
state: záložka Knowledge, filtr na datové balíčky, aspoň čtyři balíčky, mix stavů „Agents can query this" a „Add to my agents"
crop: jen oblast seznamu, bez levé lišty
caption: Library ukazuje jen to, k čemu máte přístup, a u každého řádku říká, jestli ho vaši agenti už mohou používat.
```

```screenshot
path: /catalog/p/{slug}
state: datový balíček se čtyřmi a více tabulkami, vyplněné popisy a ukázkové otázky
crop: hlavička balíčku a seznam tabulek
caption: Stránka datového balíčku vysvětlí, na co data odpoví, ještě než se na cokoli zeptáte.
```

```screenshot
path: /catalog/t/{id}
state: živá (remote) tabulka z BigQuery nebo Databricks; viditelné Columns, Preview data, Good to know a Query mode
crop: celá stránka tabulky bez levé lišty
caption: Stránka tabulky vypíše sloupce, v přehledu ukáže, jestli se tabulka kopíruje, nebo dotazuje živě, a řekne, do kterého datového balíčku patří.
```

**Krok za krokem.** V **Library** hledejte podle toho, o čem data jsou
(„faktury"), otevřete odpovídající balíček a pak tabulku. U živé tabulky
uveďte časový rozsah a sloupce („posledních 30 dní, podle zemí") a
klikněte na **Ask Agnes**.

## Kdo to řídí {#controls}

- **Váš vlastní přístup.** Vidíte to, co mají přidělené vaše skupiny.
  Většina přístupů vede cestou lidé → skupiny → přidělení; skupiny a
  přidělení spravují administrátoři na `/admin/access`.
- **Administrátoři** připojují zdroje, rozhodují, které tabulky se kopírují
  a které dotazují živě, sestavují datové balíčky a připojují přístupové
  politiky (před uložením si je prohlédnou očima konkrétního člověka).
- **Vy** rozhodujete, které přidělené balíčky používají vaši agenti
  (**Add to my agents**), a u volitelných balíčků, jestli si je příkazová
  řádka drží v počítači (**Keep a local copy**).
- **Tabulky jen na serveru (server-only).** Správce může tabulku označit
  jako server-only: dotazovat se na ni můžete, ale soubor tabulky se do
  počítačů nerozdává. Pokud má taková tabulka i přístupovou politiku,
  příkazová řádka vám může stáhnout váš vlastní filtrovaný výsek, do
  limitu velikosti (výchozí 10 GiB).
- **Agenti.** Agent pracuje v rámci přístupu svého vlastníka a jeho rozsah
  (*scope*) ho může dál zúžit; administrátor může agentovi něco přidělit i
  přímo. Když vlastník agenta nasdílí, kolegové ho používají s oprávněním
  agenta, ale přístupové politiky na úrovni řádků se uplatní podle člověka,
  který se právě ptá, takže každý vidí své řádky. Viz
  [Agenti, kteří pracují za vás](p05-agents).
- **Limity.** BigQuery: 5 GiB prošlých dat na dotaz; Databricks: 1 GiB
  vrácených dat na odpověď. Obojí jsou výchozí hodnoty, které může
  administrátor změnit.

---

*Níže: pro vývojáře*

## Jak to funguje {#how}

```diagram
title: Od zdroje do Agnes
kind: layers
nodes: Keboola a nahrané soubory; Jira; BigQuery, Databricks, Snowflake; Nástroje MCP serverů; Konektor (extract.duckdb); Sync orchestrátor; Analytická DuckDB
edges: Keboola a nahrané soubory -> Konektor (extract.duckdb): dávkové stažení, local; Jira -> Konektor (extract.duckdb): webhooky aktualizují tabulky; BigQuery, Databricks, Snowflake -> Konektor (extract.duckdb): materializace nebo remote; Nástroje MCP serverů -> Konektor (extract.duckdb): materializace; Konektor (extract.duckdb) -> Sync orchestrátor: _meta + views; Sync orchestrátor -> Analytická DuckDB: ATTACH
caption: Každý zdroj vyrábí stejný výstup a orchestrátor ho připojí do jedné analytické databáze. BigQuery umí remote views; Databricks a Snowflake lze materializovat, nebo dotazovat živě.
```

```diagram
title: Od Agnes k odpovědi
kind: layers
nodes: Analytická DuckDB; Query API (přidělení, přístupové politiky, nákladové limity enginu); Webový chat a agenti; MCP konektor; CLI a notebook
edges: Analytická DuckDB -> Query API (přidělení, přístupové politiky, nákladové limity enginu): views; Query API (přidělení, přístupové politiky, nákladové limity enginu) -> Webový chat a agenti: řádky; Query API (přidělení, přístupové politiky, nákladové limity enginu) -> MCP konektor: řádky; Analytická DuckDB -> CLI a notebook: agnes pull, přidělené tabulky
caption: Každé čtení na serveru jde jednou cestou, která uplatní přidělení, politiky a nákladový limit daného enginu; agnes pull stáhne jen přidělené a distribuovatelné tabulky.
```

Každý konektor zapisuje stejný výstup: soubor `extract.duckdb` s tabulkou
`_meta` (název, popis, počet řádků, velikost, čas extrakce, režim
dotazování) a parquet soubory s kopírovanými daty. Sync orchestrátor každý
extrakt připojí do jedné analytické databáze a pro každou tabulku vytvoří
view. Vzdálené tabulky jsou views, které přes rozšíření DuckDB ukazují do
skladu, takže se nic nestahuje.

Každá registrovaná tabulka má jeden ze tří režimů dotazování:

| `query_mode` | Význam | Typické zdroje |
|---|---|---|
| `local` | Podle plánu se kopíruje ze zdroje do parquetu. Webhooky z Jiry tyto tabulky průběžně aktualizují. | Keboola, Jira, nahrané soubory |
| `materialized` | Agnes podle plánu spouští registrovaný SQL dotaz a výsledek drží jako parquet; dál se chová jako `local`. | BigQuery, Keboola, Databricks, Snowflake, nástroje MCP serverů |
| `remote` | Data zůstávají ve skladu; každý dotaz běží tam. | BigQuery, Databricks, Snowflake |

Nezávisle na režimu může být řádek `server_only`: na serveru se na něj
dotazovat lze, ale `agnes pull` ho nikdy nerozdává jako soubor tabulky. U
tabulky `server_only` s přístupovou politikou `agnes pull` stáhne výsek
filtrovaný politikou pro volajícího, stejnou cestou jako
`agnes snapshot create`, s limitem `access_policies.max_bytes_per_auto_snapshot`
(výchozí 10 GiB, `0` funkci vypne).

Čtení na serveru jde přes `POST /api/query`. Přijímá jen příkazy SELECT,
každou zmíněnou tabulku ověří proti přidělením volajícího, kde je připojená
přístupová politika, dosadí ji, a vzdálený dotaz předá správnému enginu.
Jeden dotaz smí sahat jen do jednoho vzdáleného enginu; spojení BigQuery s
Databricks se odmítne (`remote_cross_engine_unsupported`) a řešením je
nejdřív udělat snapshot každé strany. Nákladové limity se liší podle
enginu: dotaz do BigQuery se nanečisto ocení (*dry run*) a nad
`data_source.bigquery.bq_max_scan_bytes` (výchozí 5 GiB) se odmítne;
Databricks dry run nemá, takže `data_source.databricks.max_bytes_per_remote_query`
(výchozí 1 GiB) omezuje vrácené bajty a oříznutý výsledek se odmítne, nikdy
se nevrátí zkrácený.

U BigQuery v režimu passthrough probíhá čtení pod vlastním Google účtem
daného člověka. Agnes z těchto dat nedrží žádnou sdílenou kopii (žádný
snapshot, materializovanou tabulku ani sdílenou cache) a nikdy se nevrací ke
sdílenému servisnímu účtu.

### Příklad: jedna ohraničená otázka na živou tabulku

**Předpoklady:** osobní přístupový token (`$PAT`, vytvoříte ho na `/me/profile`) a přidělená tabulka
BigQuery s `query_mode='remote'`, zde `web_sessions`.

```bash
curl -X POST https://<your-agnes>/api/query \
  -H "Authorization: Bearer $PAT" -H "Content-Type: application/json" \
  -d '{"sql": "SELECT country_code, COUNT(*) AS sessions FROM web_sessions WHERE event_date >= DATE '\''2026-09-01'\'' GROUP BY 1", "limit": 100}'
```

**Očekávaný výsledek:** `200` s poli `columns`, `rows`, `row_count`,
`truncated` a `bytes_scanned` (odhad z dry runu, s
`bytes_scanned_basis: "dry_run"`). Má-li tabulka přístupovou politiku, pole
`row_scope` jmenuje tabulky s politikou, takže volající ví, že řádky jsou
jen výsek.

**Typická chyba:** odhad průchodu dat je nad limitem.

```json
{"detail": {"reason": "remote_scan_too_large", "scan_bytes": 9876543210,
  "limit_bytes": 5368709120, "tables": ["..."], "suggestion": "..."}}
```

Zužte `WHERE`, nebo si vezměte filtrovaný snapshot:

```bash
agnes snapshot create web_sessions --select event_date,country_code,session_id \
    --where "event_date >= DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY)" --estimate
agnes snapshot create web_sessions --select event_date,country_code,session_id \
    --where "event_date >= DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY)" --as recent_sessions
agnes query "SELECT country_code, COUNT(*) FROM recent_sessions GROUP BY 1"
```

## Jak na tom stavět {#build}

CLI (kterýkoli přihlášený uživatel):

```bash
agnes catalog                               # tabulky, na které se můžete ptát, s režimem
agnes schema <table>                        # sloupce a typy
agnes describe <table> -n 5                 # pár skutečných řádků
agnes query "SELECT country, COUNT(*) FROM orders GROUP BY 1"
agnes query --remote "SELECT COUNT(*) FROM <remote_table>"
agnes stack browse                          # balíčky, které máte přidělené
agnes stack add data_package <id>           # lokální kopie volitelného balíčku
agnes pull                                  # stáhnout nebo obnovit lokální kopie
agnes sources connect bigquery              # připojit Google účet
```

REST (osobní přístupový token jako `Authorization: Bearer`):

```bash
curl https://<your-agnes>/api/catalog/tables -H "Authorization: Bearer $PAT"
curl https://<your-agnes>/api/me/effective-access -H "Authorization: Bearer $PAT"
```

MCP nástroje (přes adresu konektoru `/api/mcp/http`): `catalog`, `schema`,
`describe`, `query` a `effective_access` (proč tabulka vrací méně řádků,
než čekáte).

CLI pro správce:

```bash
agnes admin register-table ...                         # registrace tabulky
agnes admin data-package create --name "Sales" --slug sales
agnes admin data-package add-table sales <table_id>
agnes admin connection mode <connection_id> passthrough
agnes admin update-table invoices --server-only
agnes admin update-table invoices --policy @policy.sql --policy-note "Proč politika existuje"
agnes admin table-policy preview invoices --as person@example.com
```

## Jak to rozšířit {#extend}

- **Nový datový zdroj**: napište `connectors/<name>/extractor.py`, který
  vyrobí `extract.duckdb` s tabulkou `_meta` a u kopírovaných dat i parquet
  soubory. Orchestrátor ho najde sám; vzdálené zdroje přidají tabulku
  `_remote_attach` s názvem rozšíření DuckDB, které se má načíst.
- **Libovolný MCP server jako zdroj**: správce zaregistruje MCP server a u
  vybraného nástroje zapne materializaci; jeho výstup se pak pravidelně
  obnovuje jako tabulka, na kterou se ptáte jako na kteroukoli jinou.
- **Přístupové politiky jako kód**: jeden SQL SELECT na tabulku, s
  proměnnými `$user_email`, `$user_id` a `$user_groups` volajícího, s
  náhledem za konkrétního člověka před uložením. Politiku lze připojit jen
  k tabulce `remote` nebo `server_only`.
- **Vlastní klient**: cokoli, co volá `POST /api/query` nebo MCP nástroje,
  dostane stejná přidělení a politiky jako webový chat.

## Co chystáme {#next}

Zatím není k dispozici, existuje jen návrh:

- **Čtení „za každého člověka" i mimo BigQuery.** Passthrough dnes pokrývá
  jen BigQuery. Návrh oprávnění převzatých ze zdroje popisuje stejný model
  pro Snowflake, Databricks Unity Catalog a SharePoint.

## Kde se dozvědět víc {#more}

- Uživatelská příručka: [Finding and adding data](/documentation/finding-data)
- Uživatelská příručka: [Connecting your Google account for BigQuery](/documentation/connect-bigquery-account)
- Uživatelská příručka: [The Agnes CLI and Claude Code](/documentation/cli-and-claude-code)
- Související stránky: [Metriky a byznysové definice](p03-trusted-numbers),
  [Firemní znalosti](p04-company-knowledge),
  [Agenti, kteří pracují za vás](p05-agents),
  [Připojte své nástroje](p09-your-tools),
  [Řízení, soukromí a náklady](p10-governance),
  [Technický průvodce](t-technical-deep-dive)
