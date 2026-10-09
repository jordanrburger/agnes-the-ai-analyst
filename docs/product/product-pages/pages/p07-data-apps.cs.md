# Datové aplikace

**V Agnes:** Apps

Popište v chatu dashboard, formulář nebo interní nástroj a Agnes ho postaví, provozuje vedle vašich dat a otevře ho jen lidem, které vyberete.

> **Stav:** Zapíná admin

**Předpoklady:** nastavuje váš provozovatel (služba pro běh aplikací a samostatná webová adresa pro aplikace) · oprávnění **Data app authoring** pro ty, kdo aplikace staví · aplikační data v Postgresu pro režim Viewer a tabulky aplikace

## Proč na tom záleží {#why}

Některé otázky nekončí jednou odpovědí. Tým se chce každé pondělí vracet,
filtrovat, proklikat se k zákazníkovi nebo zadávat vlastní data. Postavit
na to samostatný nástroj znamená ho někde provozovat, napojit přihlášení
a udržovat kopii dat v souladu s firemními pravidly přístupu.

**Datová aplikace** (data app) je malá webová aplikace, kterou Agnes
provozuje přímo vedle dat. Popíšete ji v chatu, Agnes napíše kód a ukáže
živý náhled, a když vypadá dobře, publikujete ji. Aplikace má vlastní
adresu, stejné přihlášení jako Agnes a otevře se jen lidem, se kterými ji
sdílíte.

**Příklad.** Vedoucí zákaznické péče napíše: „Postav dashboard týdně
aktivních zákazníků podle regionů, s filtrem data a tabulkou 20 největších
účtů." Agnes otevře koncept v náhledu vedle chatu. Vedoucí si řekne
o skládaný sloupcový graf a stažení do CSV, ověří jedno číslo proti
reportu, kterému věří, a napíše „publikuj". Sdílí aplikaci se skupinou
Customer Success v režimu **Viewer**, takže každý manažer vidí jen účty,
které vidět smí.

**Datová aplikace, nebo artefakt?** Datová aplikace je *aplikace*: její
vlastní kód běží jako služba, může vést uživatele postupem o několika
krocích a umí ukládat, co lidé odešlou. Když potřebujete *dokument*, který
lidé čtou, komentují a schvalují, s verzemi a rozhodnutími, publikujte
[artefakt](p06-artifacts). [Co kdy použít?](p00-front#which)

## Co můžete dělat {#can-do}

Štítky popisují jednotlivé možnosti ve chvíli, kdy jsou datové aplikace na
vaší instanci zapnuté.

**Stavba z chatu** · Dostupné — Popíšete data, publikum a co má jít
proklikat. Agnes napíše kód, spustí ho a ukáže živý náhled přímo
v konverzaci.

**Nejdřív koncept, pak publikace** · Dostupné — Agnes vždy pracuje na
konceptu. Do živé aplikace se nic nedostane, dokud neřeknete „publikuj", ať
v této konverzaci, nebo v pozdější.

**Sdílení se správnými lidmi** · Dostupné — Jen vy, vybrané skupiny, nebo
všichni. Změníte to na stránce aplikace nebo požádáte Agnes v chatu.

**Volba, čí přístup aplikace používá** · Dostupné — Režim **Owner**
(výchozí) ukáže všem to, co dovoluje váš přístup: sdílením aplikace tento
pohled zveřejňujete. Režim **Viewer** ukáže každému nanejvýš to, co smí vidět
on i vy. Než aplikaci v režimu Owner nasdílíte široce, Agnes vás upozorní.
Režim Viewer potřebuje aplikační data v Postgresu.

**Sběr dat do tabulek aplikace** · Dostupné — Formulář nebo dotazník ukládá
odpovědi do vlastních tabulek. Řádky se jen přidávají a každý nese čas
a autora; vlastník a admini se na ně ptají jako na jakoukoli jinou tabulku.
Potřebuje aplikační data v Postgresu.

**Uspání a probuzení** · Dostupné — Nepoužívaná aplikace usne. Při další
návštěvě se ukáže krátká stránka „starting" a aplikace se sama načte.

**Odkazy na aplikace jinde** · Dostupné — BI report nebo existující interní
nástroj zapíšete do Library se stejným ovládáním sdílení. Agnes pro takovou
aplikaci nic neprovozuje.

**Aplikace v Library** · Dostupné — Vaše aplikace i ty sdílené s vámi
najdete v **Library** (vaše knihovna v Agnes). Na stránce aplikace ji
vlastník otevře, nasadí, zastaví, přečte logy a změní sdílení.

**Práce na vlastním počítači** · Dostupné — Vývojář si kód naklonuje,
upraví lokálně, pošle zpět a nasadí.

## Jak to vypadá {#looks}

```screenshot
path: /chat
state: conversation where Agnes built a dashboard draft; preview pane open beside the chat showing a chart and a table
crop: full chat area including the preview pane
caption: Agnes postaví koncept a ukáže ho živě v konverzaci dřív, než se cokoli publikuje.
```

```screenshot
path: /library
state: Library with the Data apps band showing 3+ apps, one owned, one shared, one linked external app
crop: Data apps band only
caption: V Library má pás Apps vaše aplikace i ty sdílené s vámi, hned vedle všeho ostatního, co můžete používat.
```

```screenshot
path: /apps/detail/<slug>
state: detail page of a running app owned by the viewer, shared with one group, data mode Viewer
crop: page body without the rail
caption: Vlastník aplikaci otevírá, nasazuje, zastavuje a sdílí a volí, čí přístup používá.
```

```screenshot
path: https://<slug>.<apps-domain>/
state: the starting page shown while a sleeping app wakes up
crop: full page
caption: Uspaná aplikace se při další návštěvě probudí a sama načte.
```

**Postup.** Otevřete nový chat a popište aplikaci: jaká data, kdo ji bude
používat, co má jít proklikat nebo zadat. Prohlédněte si náhled a o změny
žádejte obyčejnými slovy („přidej filtr regionu"). Porovnejte jedno číslo
s reportem, kterému věříte. Napište „publikuj", řekněte, která skupina ji
má vidět, a zvolte **Viewer** (každý svá data) nebo **Owner** (jeden
společný pohled). Kolegové aplikaci najdou v Library, nebo jim pošlete její
vlastní odkaz ze stránky aplikace.

## Kdo to řídí {#controls}

| Kdo | Co rozhoduje |
|---|---|
| **Provozovatel** | Zapíná datové aplikace: provozuje službu pro jejich běh a dává jim vlastní webovou adresu. Nastavuje limity instance, výchozí jsou 3 aplikace na člověka a 30 minut nečinnosti do uspání. |
| **Admin** | Uděluje **Data app authoring** skupinám, které smějí aplikace stavět (admini ho mají automaticky). Vidí a spravuje všechny aplikace. |
| **Autor** | Vytváří, prohlíží, publikuje, zastavuje a maže své aplikace; sdílí je; volí režim Owner nebo Viewer. |
| **Divák** | Otevírá aplikace, které s ním někdo sdílel. Žádné oprávnění ke stavění nepotřebuje. |

- **Režim Owner znamená zveřejnění.** Každý, kdo aplikaci otevře, vidí to,
  co dovoluje váš přístup. Pokud to tak být nemá, přepněte před širokým
  sdílením na Viewer; změna režimu aplikaci restartuje.
- Režim Owner nechte, když mají všichni vidět stejné srovnání, třeba všechny
  týmy vedle sebe; Viewer by někomu ukázal méně řádků.
- V režimu Viewer dostane kód aplikace řádky diváka. Aplikace v tomto režimu
  publikujte jen od autorů, kterým věříte.

---
*Níže: pro vývojáře*

## Jak to funguje {#how}

```diagram
title: Provozovaná datová aplikace
kind: flow
nodes: Autor (chat, CLI); Agnes API (registr, git); Git repozitář aplikace; Apps runner; Kontejner aplikace; Vstupní proxy; Divák; Datové API Agnes
edges: Autor -> Git repozitář aplikace: push kódu; Autor -> Agnes API: nasazení; Agnes API -> Apps runner: specifikace kontejneru; Apps runner -> Kontejner aplikace: start, stop, uspání; Divák -> Vstupní proxy: https://<slug>.<apps-domain>/; Vstupní proxy -> Kontejner aplikace: požadavek + podepsaná hlavička diváka; Kontejner aplikace -> Datové API Agnes: dotazy s tokenem vlastníka nebo diváka
caption: Agnes drží registr a kód, samostatný runner spouští kontejner a každá návštěva projde proxy, která ověří přístup.
```

**Registr a kód.** Každá aplikace je řádek v registru `data_apps`
(vlastník, repozitář, limity, stav uspání). Kód provozované aplikace je
v git repozitáři, který pro ni Agnes vede, nebo v externím repozitáři,
který Agnes naklonuje. Aplikace dodržuje běhové prostředí a strukturu
repozitáře Keboola Data Apps (`keboola-config/`), takže aplikace v Pythonu
nebo JavaScriptu, třeba dashboard ve Flasku či Dash nebo statická
jednostránková aplikace, poběží beze změn.

**Nasazení.** Nasazení posune živou větev aplikace na poslední commit,
sestaví specifikaci kontejneru a předá ji službě **apps runner**, jedinému
procesu, který smí spouštět kontejnery. Přijme jen povolený image a pevně
dané připojené svazky. V chatu Agnes staví na větvi konceptu a ukazuje ji
přes krátkodobé oprávnění k náhledu pro jednu aplikaci; publikace přesune
kód konceptu do živé aplikace.

**Adresa a izolace.** Každá aplikace běží na vlastním originu,
`https://<slug>.<subdomain_base>/`; tuto adresu vypíše `agnes app open`
a odkazuje na ni stránka aplikace. Aplikace spouštějí JavaScript od autora,
takže na hlavním originu Agnes by sdílely session diváka; Agnes proto
odmítá servírovat `/apps/<slug>/` na hlavním originu
(`403 data_app_same_origin_disabled`). Výjimky jsou dvě: náhled v chatu
a provozovatel, který nastaví `data_apps.allow_same_origin`, jen pro
důvěryhodné autory. Přepínače `data_apps` i `data_apps_allow_same_origin`
mají v `app/switches.py` `editable=False`: provozovatel zapne Compose profil
`apps`, nastaví `data_apps.subdomain_base` a DNS pro subdomény, a sekce
`data_apps` je v `/admin/server-config` zamčená.

**Přístup.** Každý požadavek projde vstupní proxy, která ověří přístup
diváka jako u každého jiného zdroje v Agnes a uspanou aplikaci probudí.
Úloha idle-reaper nepoužívané aplikace zase uspí.

**Identita a data.** Proxy přidá podepsanou hlavičku `X-Agnes-Viewer` (kdo
se dívá, platí 5 minut). Aplikace čte data Agnes jako klient API, nikdy
z připojených souborů. V režimu **Owner** používá token omezený na
vlastníka, vyměněný při každém nasazení. V režimu **Viewer** proxy přidá
i krátkodobý token diváka; přístup je průnik oprávnění vlastníka a diváka,
vyhodnocovaný při každém požadavku, a pravidla přístupu k řádkům se vážou
na diváka. Tento token funguje jen na trasách pro čtení dat.

**Tabulky aplikace.** Přidané řádky se ukládají jako Parquet podle stejného
kontraktu jako jakákoli serverová tabulka (`app_<slug>_<table>`) a číst je
mohou vlastník a admini. Schéma může jen růst; změnu typu nebo odebrání
sloupce Agnes odmítne.

## Jak na tom stavět {#build}

### Příklad: nasaďte aplikaci a nasdílejte ji v režimu Viewer

**Předpoklady.** Datové aplikace jsou zapnuté a mají nastavenou doménu;
máte **Data app authoring**; v CLI jste přihlášení
(`agnes auth login --server https://<your-agnes>`); kód aplikace ve
struktuře `keboola-config/`.

```bash
agnes app create regional-dashboard "Regional dashboard"
agnes app git-credential regional-dashboard      # vypíše URL pro klonování s přístupem pro push
git clone <clone-url> regional-dashboard && cd regional-dashboard
# přidejte kód aplikace, commit
git push
agnes app deploy regional-dashboard --wait
agnes app set-identity regional-dashboard viewer
agnes app share regional-dashboard --group "Customer Success"
agnes app open regional-dashboard
```

Očekávaný výsledek: `create` vypíše `Created: slug=regional-dashboard`
a Git URL; `deploy --wait` vrátí `State: running  deployed_sha=<sha>`, jakmile
aplikace projde kontrolou zdraví; `open` vypíše
`https://regional-dashboard.<apps-domain>/`.

**Typická chyba.** `agnes app share regional-dashboard --everyone` u
aplikace, která je ještě v režimu Owner, skončí odmítnutím se zprávou, že
každý divák by viděl řádky vlastníka. Nejdřív přepněte na Viewer, nebo
příkaz zopakujte s `--confirm-broad-share`, pokud je jeden společný pohled
záměr (potvrzení se zapíše do auditu). Nasazení, které se rozběhne, ale
nezačne odpovídat, skončí ve stavu `error`; podívejte se do
`agnes app logs regional-dashboard`.

### Přehled

**CLI** (`agnes app`): `list`, `show`, `create`, `link`, `deploy`,
`git-credential`, `open`, `logs`, `stop`, `delete`, `share`,
`set-identity`, `set-description`, `draft create|delete`,
`tables list|show|declare|append|delete`.

```bash
agnes app draft create <slug>
agnes app tables declare <slug> responses --column q1:VARCHAR --column score:INTEGER
agnes app tables append <slug> responses --row '{"q1": "yes", "score": 4}'
agnes app link <slug> "Sales BI report" --url https://bi.example.com/report
```

**REST** (základ `https://<your-agnes>`, hlavička `Authorization: Bearer <PAT>`):

```bash
curl -X POST https://<your-agnes>/api/data-apps \
  -H "Authorization: Bearer $AGNES_TOKEN" -H "Content-Type: application/json" \
  -d '{"slug": "regional-dashboard", "name": "Regional dashboard"}'

curl -X POST https://<your-agnes>/api/data-apps/regional-dashboard/deploy \
  -H "Authorization: Bearer $AGNES_TOKEN"

curl -X PATCH https://<your-agnes>/api/data-apps/regional-dashboard \
  -H "Authorization: Bearer $AGNES_TOKEN" -H "Content-Type: application/json" \
  -d '{"data_identity": "viewer"}'
```

Další cesty: `GET /api/data-apps`, `GET /api/data-apps/{slug}`,
`/{slug}/stop`, `/{slug}/logs`, `/{slug}/readiness`, `/{slug}/drafts`,
`/{slug}/git-credential` a tabulky aplikace pod
`/api/data-apps/{slug}/tables/{table}` (`PUT` deklaruje, `POST .../rows`
přidá řádky). Sdílení jde přes `/api/sharing/data_app/{slug}`.

**MCP** (konektor Agnes MCP i sandbox chatu): `data_app_create`,
`data_app_create_draft`, `data_app_preview`, `data_app_deploy`,
`data_app_get`, `data_app_logs`, `data_app_share`, `data_app_share_get`,
`data_app_set_data_identity`, `data_app_table_declare`,
`data_app_table_append`, `data_app_tables_list`, `data_app_link`.

## Jak to rozšířit {#extend}

- **Vlastní kód aplikace** — jakákoli aplikace ve struktuře repozitáře
  běhového prostředí; pošlete ji do repozitáře aplikace a nasaďte.
- **Tabulky aplikace** — deklarujete je v `agnes-config/tables.json`
  v repozitáři; použijí se při nasazení a mohou jen růst.
- **Identita diváka ve vašem kódu** — z podepsané hlavičky `X-Agnes-Viewer`
  zjistíte, kdo se dívá, a token diváka předáte jako bearer token, abyste se
  ptali jeho jménem.
- **Skills pro stavbu** — vestavěný plugin `data-app-builder` (skills
  `dataapp-development`, `agnes-data-apps-extras`) naučí Claude Code a další
  asistenty stavět a nasazovat datové aplikace Agnes.
- **Odkazované aplikace** — zapíšete jakýkoli externí nástroj vedle
  provozovaných aplikací, se stejným sdílením.

## Co chystáme {#next}

Žádná další navržená a dosud nevydaná práce na datových aplikacích není
zaznamenaná.

## Kde se dozvědět víc {#more}

- Uživatelská příručka: [Data apps](/documentation/data-apps)
- [Co kdy použít?](p00-front#which) — chat, agent, artefakt, nebo datová aplikace
- [Ptejte se Agnes](p01-ask-agnes) — chat, který aplikace staví a ukazuje v náhledu
- [Firemní data a přístup](p02-trusted-data) — datové balíčky a katalog, ze kterého aplikace čtou
- [Publikujte a spolupracujte](p06-artifacts) — když potřebujete dokument s verzemi, komentáři a rozhodnutími
- [Skills a pluginy](p08-skills-and-plugins) — plugin `data-app-builder`
- [Řízení, soukromí a náklady](p10-governance) — skupiny, oprávnění a pravidla přístupu k řádkům
- [Technický průvodce](t-technical-deep-dive) — apps runner, vstupní proxy, zabezpečení kontejnerů
