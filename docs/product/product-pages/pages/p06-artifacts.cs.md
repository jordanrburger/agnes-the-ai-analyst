# Publikujte a spolupracujte

**V Agnes:** Artifacts

Z odpovědi, reportu nebo dashboardu udělejte dokument s jedním stálým odkazem, který si správní lidé přečtou, okomentují a vrátí se k němu.

> **Stav:** Zapíná admin

**Předpoklady:** nastavuje váš provozovatel (samostatná adresa pro čtení a úložiště dokumentů) · aplikační data v Postgresu

## Proč na tom záleží {#why}

Analýza často skončí jako soubor: poslaný e-mailem, zkopírovaný, upravený a
přeposlaný, až nikdo neví, která čísla platí a na čem se lidé dohodli.

**Artifacts** (artefakty, tedy publikované dokumenty) mají jeden odkaz. Každé
vylepšení je nová verze za stejným odkazem, čtenáři komentují konkrétní
pasáž, rozhodnutí se zapisují přímo k dokumentu a grafy se mohou obnovovat
z živých dat.

**Příklad.** Vedoucí obchodu publikuje report pipeline, který jí Agnes
napsala v chatu, nasdílí ho skupině Sales v roli Commenter a zapne živá
data. Manažeři komentují; jeden komentář Agnes po jejím schválení zapracuje
do verze 2. Nakonec zapíše rozhodnutí „Cíle schváleny" a dokument označí
jako **Final**.

**Artefakt, nebo datová aplikace?** Artefakt je *dokument*, o jehož provoz
se stará Agnes: verze, role, komentáře a rozhodnutí. I tak může obsahovat
interaktivní grafy, formulář a živé dotazy. [Datovou aplikaci](p07-data-apps)
zvolte, když potřebujete *aplikaci* s vlastním kódem, vlastním postupem
o několika krocích a vlastními uloženými záznamy.
[Co kdy použít?](p00-front#which)

## Co můžete dělat {#can-do}

Štítky popisují jednotlivé možnosti ve chvíli, kdy jsou Artifacts na vaší
instanci zapnuté.

### Publikování

**Stálý odkaz** · Dostupné — HTML nebo Markdown publikujete z chatu, ze
souboru v **Library** (vaše knihovna v Agnes) nebo přes **New artifact**.
Dokument běží na vlastní adrese pro čtení.

**Verze** · Dostupné — Každé publikování vytvoří novou verzi. Editor určí,
kterou verzi odkaz ukazuje, a porovná libovolné dvě vedle sebe.

**Draft, Final a platnost** · Dostupné — **Final** obsah zmrazí a může mít
datum platnosti. Čtenáři uvidí lištu „Expires on" a vlastník dostane
připomínku. Vypršení nikomu nebere přístup.

**Vzhled a styl psaní** · Dostupné — **Design system** dodá barvy, písma a
komponenty vaší firmy; **content system** určí oddíly typu dokumentu a
pravidla stylu psaní.

**Titulní obrázky a náhledy odkazů** · Dostupné — Každý artefakt má titulní
obrázek. Veřejný odkaz bez hesla po vložení do Slacku, LinkedInu nebo na
Facebook ukáže obrázek, název a shrnutí.

### Sdílení

**Skupiny i konkrétní lidé** · Dostupné — Skupině nebo člověku dáte roli
**Reader** (čte), **Commenter** (čte a komentuje) nebo **Editor** (vydává
verze a spravuje dokument). Pak zvolíte, kdo odkaz otevře: jen oni, každý
přihlášený, nebo **veřejný odkaz**, volitelně s heslem.

**Žádosti o přístup** · Dostupné — Kdo přístup nemá, může vlastníka
požádat. Vlastník ho schválí jako Reader, nebo odmítne.

### Připomínkování

**Komentáře** · Dostupné — Komentujete označenou pasáž nebo celý dokument;
zmínka přes `@` dá kolegovi vědět.

**Rozhodnutí** · Dostupné — Zapíšete, co se rozhodlo, kdo rozhodl a ke
které verzi. Agnes umí rozhodnutí navrhnout; přijímá je Editor.

**Odpovědi z formuláře** · Dostupné — Formulář nebo krátký dotazník přímo
v dokumentu uloží každou odpověď jako komentář, až když čtenář potvrdí, co
se odešle.

**Sledování (Watch)** · Dostupné — O nových verzích a komentářích se
dozvíte přes svého agenta nebo na zvolenou URL.

**Ask Agnes** · Zapíná admin — Chat vedle dokumentu: označíte pasáž nebo
graf a zeptáte se. Cokoli by Agnes zapsala, čeká na vaše schválení.
Potřebuje webový chat a Editor ho zapíná pro každý dokument zvlášť.

### Živá data

**Sdílená** · Dostupné — Grafy spouštějí pojmenované dotazy; všichni vidí
stejná čísla.

**Pro každého čtenáře** · Zapíná admin — Každý čtenář vidí jen své řádky.
Autora musí schválit admin a každá verze nejdřív projde bezpečnostní
kontrolou.

### Prezentace a hledání

**Prezentace** · Dostupné — Dokument ukážete na celou obrazovku jako slidy a
můžete poslat odkaz, který otevře rovnou prezentaci.

**Hledání a Knowledge map** · Dostupné — Hledání prochází text, shrnutí a
rozhodnutí; **Knowledge map** (mapa souvislostí) ukazuje, které artefakty na
sebe odkazují.

**Nový seznam artefaktů** · Zapíná admin — Dva alternativní návrhy seznamu,
které si uživatelé mohou vyzkoušet a ohodnotit.

## Jak to vypadá {#looks}

```screenshot
path: /artifacts
state: list with 5+ artifacts of mixed status (draft, final), one shared with me, two with cover images
crop: list area only, without the rail
caption: Vaše artefakty i ty, které s vámi někdo sdílel, se stavem a vlastníkem.
```

```screenshot
path: /artifacts/<id>
state: detail page of a Final artifact, People & access open with one group as Commenter and one named person as Reader
crop: People & access section and the page header with Share and Copy link
caption: Vlastník rozhoduje, kdo odkaz otevře a jakou roli má každá skupina či člověk.
```

```screenshot
path: <reader host>/p/<share_id>/review
state: a passage highlighted, a thread with two replies and an @mention, side panel filtered to Open
crop: document and side panel
caption: Čtenáři komentují přesně tu pasáž, o kterou jde; autor v nové verzi komentář označí jako vyřešený.
```

**Postup.** Požádejte Agnes, ať z vaší analýzy udělá jednostránkový report,
a klikněte na **Publish**. V **Share** přidejte tým jako Commentery a pošlete
odkaz. U komentáře zvolte **Incorporate into a new version**, schvalte změnu
od Agnes a vyjde verze 2. Až se všichni shodnou, přepněte dokument na
**Final** a výsledek zapište do **Decisions**.

## Kdo to řídí {#controls}

| Kdo | Co rozhoduje |
|---|---|
| **Provozovatel** | Zapíná Artifacts: adresa pro čtení, úložiště dokumentů, Postgres. Rozhoduje, zda jsou veřejné odkazy vůbec povolené. |
| **Admin** | Zapíná Ask Agnes a nový seznam, nastavuje výchozí připomínku platnosti, schvaluje autory živých dat, převádí vlastnictví. |
| **Vlastník** | Sdílí, zveřejní odkaz, nastaví heslo, vydá nový odkaz, vyřizuje žádosti o přístup, maže. |
| **Editor** | Vydává verze, přepíná Draft a Final, spravuje komentáře a rozhodnutí. |
| **Commenter** | Čte a komentuje. |
| **Reader** | Čte; komentuje, pokud jsou komentáře otevřené všem. |
| **Návštěvník veřejného odkazu** | Čte veřejný odkaz. Komentovat nemůže. |

Artefakty jsou jediné místo, kde sdílíte i s konkrétními lidmi, nejen se
skupinami; jinde vede přístup vždy přes skupiny a jejich oprávnění. Do
veřejného artefaktu nedávejte tajné údaje ani osobní data: heslo pomůže,
ale odkaz se dá přeposlat.

---
*Níže: pro vývojáře*

## Jak to funguje {#how}

```diagram
title: Publikování a čtení artefaktu
kind: flow
nodes: Autor (chat, CLI, MCP, web); Agnes API; Postgres (artefakty, verze, komentáře, oprávnění); Úložiště objektů (soubory dokumentů); Reader host; Čtenář; Spouštěč živých dat; Analytická data
edges: Autor -> Agnes API: publikuje verzi; Agnes API -> Postgres: metadata, role; Agnes API -> Úložiště objektů: sestavený dokument; Čtenář -> Reader host: otevře odkaz; Reader host -> Postgres: ověří roli; Reader host -> Úložiště objektů: načte verzi; Reader host -> Spouštěč živých dat: pojmenovaný dotaz; Spouštěč živých dat -> Analytická data: SELECT pod servisním účtem nebo jako čtenář
caption: Verze zapisuje jedno API; dokumenty servíruje a živé dotazy spouští oddělený, uzamčený reader host.
```

**Artefakt** nese identitu dokumentu: vlastníka, nastavení, sdílení a
historii verzí. Každá **verze** je jeden neměnný sestavený dokument.
**Head** je verze, kterou odkaz ukazuje: nejnovější, nebo ta, kterou Editor
připnul. Odkaz obsahuje **share id**, které lze vyměnit, aniž se artefakt
změní.

Hlavní adresa Agnes obsluhuje REST API a stránky `/artifacts`; dokumenty
servíruje **reader host** (`artifacts.host`). Obsah od autora tam běží
v sandboxu s neprůhledným originem a na síti nedosáhne nikam kromě
živých dat vlastního reader hostu. Přihlášeného čtenáře reader host pozná
přes jednorázové předání, protože session cookie hlavní adresy nevidí.
Metadata jsou v Postgresu, soubory v S3 kompatibilním nebo GCS bucketu,
případně na lokálním disku. Přepínač `artifacts` má `editable=False`:
provozovatel nastaví host a úložiště v `instance.yaml` a restartuje.

**Živá data.** Verze může nést `queries.json` s pojmenovanými dotazy (jen
SELECT). V režimu `shared` běží pod servisním účtem, který spravuje admin,
a snímek výsledku se pravidelně obnovuje. V režimu `viewer` běží každý dotaz
jako čtenář, takže na něj platí pravidla přístupu k řádkům. Režim viewer se
servíruje, jen dokud je autor verze ve skupině **Artifact live-data
authors** (nebo je Admin), což se ověřuje při každém čtení, a až kód verze
projde kontrolou (automaticky, pokud je nastavený model; jinak ji ručně
schválí admin).

**Přepínače a nastavení.** `artifacts.chat.enabled` (Ask Agnes, výchozí
vypnuto) a `features.artifacts_list_preview` (výchozí vypnuto) se mění
v `/admin/server-config`. Artefakt drží nejvýše 50 živých verzí
(`artifacts.limits.max_live_versions`); publikování nad limit skončí
`409 retention_full` s nápovědou, nic se tiše nemaže.

**Komentáře, formuláře a agenti.** Odpověď z formuláře se ukládá jako
komentář. Kód dokumentu nikdy nedrží přístupový údaj pro zápis; potvrzovací
okno patřící Agnes ukáže, co se odešle. Když chat Agnes čte artefakt, text
i výsledky dotazů dostane model označené jako nedůvěryhodný obsah a každý
zápis čeká na schválení uživatele.

## Jak na tom stavět {#build}

### Příklad: publikujte, nasdílejte a bezpečně upravte report

**Předpoklady.** Artifacts jsou zapnuté; v CLI jste přihlášení
(`agnes auth login --server https://<your-agnes>`); máte soubor
`q3-review.md`; pro zjištění id skupiny osobní přístupový token vytvořený
na `/me/profile` a uložený do `AGNES_TOKEN`.

```bash
agnes artifact create --markdown q3-review.md --title "Q3 review"
```

Očekávaný výsledek: řádek s id a číslem verze, pak odkaz pro čtení.

```text
id=<id> title='Q3 review' head_version=1
https://<reader-host>/p/<share_id>
```

`--group` bere id skupiny nebo `everyone`, ne název skupiny (na rozdíl od
`agnes app share`). Id najdete mezi skupinami, se kterými smíte sdílet
(vaše vlastní skupiny; admin vidí všechny a může použít i
`agnes admin group list`):

```bash
curl -H "Authorization: Bearer $AGNES_TOKEN" https://<your-agnes>/api/sharing/groups
```

Očekávaný výsledek: seznam v JSON, například
`[{"id": "everyone", ..., "is_everyone": true}, {"id": "<sales-group-id>", "name": "Sales", "is_everyone": false}]`.

Nasdílejte ho této skupině a jednomu člověku a přečtěte otevřené komentáře:

```bash
agnes artifact share <id> --group <sales-group-id> --level commenter
agnes artifact share <id> --user someone@example.com --level reader
agnes artifact comments <id> --status open
```

Vydejte verzi 2 tak, aby nepřepsala verzi, kterou mezitím publikoval někdo
jiný:

```bash
agnes artifact update <id> --markdown q3-review.md --base-version 1 \
    --require-head --summary "Q3 revenue by region, EMEA added."
```

Očekávaný výsledek: `v2 — live` a odkaz pro čtení.

**Typická chyba.** Pokud kolega verzi 2 už vydal, příkaz skončí
`Error: … (HTTP 409)` s kódem `base_not_head` a uvede aktuální head.
Načtěte nejnovější verzi, zapracujte do ní svou změnu a zkuste to znovu
s `--base-version` nastaveným na tento head.

### Přehled

Každá akce z webu má REST endpoint, příkaz CLI a nástroj MCP. Kde příkaz
bere `<id>`, funguje i share id nebo odkaz pro čtení.

**CLI** (`agnes artifact`, `agnes design-system`, `agnes content-system`):

```bash
agnes artifact create --markdown report.md --title "Q3 review" \
    --content-system agnes/data-report@2 --writing-style agnes/plain-language@1
agnes artifact comment-status <id> <thread_id> --addressed-in 4
agnes artifact decision add <id> "Budget accepted" --outcome accepted
agnes artifact settings <id> --status final --presentation start
agnes artifact settings <id> --chat
agnes artifact data-settings <id> --mode shared --identity <service-account-id>
agnes artifact cover set <id> cover.png
agnes artifact access-requests list
agnes artifact watch add <id> --channel "Policy watcher"
agnes content-system check agnes/plain-language@1 --markdown report.md --language en
```

**REST** (základ `https://<your-agnes>`, hlavička `Authorization: Bearer <PAT>`):

```bash
curl -X POST https://<your-agnes>/api/artifacts \
  -H "Authorization: Bearer $AGNES_TOKEN" -H "Content-Type: application/json" \
  -d '{"title": "Q3 review", "markdown": "# Q3 review\n\nRevenue grew 8%."}'

curl -X POST https://<your-agnes>/api/artifacts/<id>/versions \
  -H "Authorization: Bearer $AGNES_TOKEN" -H "Content-Type: application/json" \
  -d '{"markdown": "# Q3 review\n\nRevenue grew 9%.", "base_version": 1, "require_head": true}'
```

Další cesty pod `/api/artifacts/{id}`: `PATCH` (nastavení), `/visibility`,
`/password`, `/rotate-link`, `/head`, `/versions`, `/diff/{a}..{b}`,
`/comments`, `/decisions`, `/data-settings`, `/data`, `/webhooks`, `/cover`,
`/reads`. Žádosti o přístup jsou pod `/api/artifacts/access-requests`,
sdílení pod `/api/sharing/artifact/{id}`.

**MCP** (konektor Agnes MCP): `artifact_create`, `artifact_update`,
`artifact_get`, `artifact_list`, `artifact_read`, `artifact_query`,
`artifact_share`, `artifact_comment`, `artifact_comments`,
`artifact_comment_status`, `artifact_decision_add`, `artifact_settings`,
`artifact_data_settings`, `artifact_set_cover`, `artifact_clear_cover`,
`artifact_watch_add`, `artifact_webhook_add`, `design_system_list`,
`content_system_check`.

**Pro agenty na reader hostu:** `/llms.txt`, `/skill` a `/agent` popisují,
jak má asistent artefakt číst a komentovat; `/p/{share_id}/export/markdown`
vrátí dokument jako Markdown.

## Jak to rozšířit {#extend}

- **Design systems** — verzované balíčky tokenů, pokynů a komponent
  (`agnes design-system create`, `fork`, `version`); komponenty se kontrolují,
  aby neobsahovaly spustitelný kód.
- **Content systems** — vlastní typy dokumentů a styly psaní, publikované do
  Store a kontrolované přes `agnes content-system check`.
- **Napojení živých dat** — `data-agnes-query="<name>"` a
  `data-agnes-key="<row key>"`, nebo `Agnes.bind(element, name, key)`, aby
  Ask Agnes poznala čísla v grafu.
- **Webhooky** — podepsané události `artifact.changed` pro verze, komentáře,
  čtení a vypršení, nejvýše 5 na artefakt. Tělo nenese obsah; příjemce si
  podrobnosti přečte přes API.
- **Kanály sledování** — nové verze a komentáře pošlete svému agentovi se
  stálým pokynem, nebo na URL.
- **Skills pro asistenty** — vestavěný plugin `artifact-publisher` (skills
  `artifact-publisher`, `artifact-live-data`, `artifact-collaboration`,
  `artifact-content-systems`) naučí Claude Code a další asistenty publikovat,
  připomínkovat a napojovat živá data.

## Co chystáme {#next}

Navrženo, zatím není k dispozici:

- **Návrhy od hostů** — člověk mimo instanci by přes pozvánku poslal návrh
  nové verze. Účty pro hosty dnes neexistují; lidé zvenku čtou jen veřejné
  odkazy.

## Kde se dozvědět víc {#more}

- Uživatelská příručka: [Artifacts](/documentation/artifacts), [Notifications](/documentation/notifications), [Chats, files and sharing](/documentation/chats)
- [Co kdy použít?](p00-front#which) — chat, agent, artefakt, nebo datová aplikace
- [Ptejte se Agnes](p01-ask-agnes) — chat, který artefakty píše a publikuje
- [Agenti, kteří pracují za vás](p05-agents) — agenti jako kanál sledování a připomínek
- [Datové aplikace](p07-data-apps) — když potřebujete aplikaci s vlastním během
- [Skills a pluginy](p08-skills-and-plugins) — plugin `artifact-publisher` a Store
- [Připojte své nástroje](p09-your-tools) — konektor MCP a CLI
- [Řízení, soukromí a náklady](p10-governance) — přístup, audit, pravidla pro veřejné odkazy
- [Technický průvodce](t-technical-deep-dive) — reader host, úlohy, úložiště objektů
