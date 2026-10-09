# Řízení, soukromí a náklady

**V Agnes:** Admin, Activity center, Notifications

Každý člověk i agent pracuje jen s přístupem, který dostal, a vy vidíte, kam data odcházejí, kdo co schválil a kolik to stálo.

> **Stav:** Dostupné

## Proč na tom záleží {#why}

Když firma pustí AI k firemním datům, padají pokaždé stejné otázky: kdo co
vidí, kam data odcházejí, jestli agent může jednat bez schválení a kolik to
stojí. V Agnes platí stejná pravidla ve webovém chatu, ve Slacku,
v příkazové řádce, v Claude Code i v každém připojeném asistentovi a po
každé změně i každém volání AI zůstává záznam.

**Příklad.** Obchodní manažerka se zeptá na tržby za minulý kvartál po
zákaznících. Řádková politika jí ukáže jen její region, řekne jí to
a e-maily zákazníků zamaskuje. Její dotaz, přečtené tabulky i cena se
objeví v jejím **Activity center** (přehledu vlastní aktivity).

## Co můžete dělat {#can-do}

### Přístup

**Přístup plyne z vašich skupin** · Dostupné — Skupiny dostávají oprávnění
k datovým balíčkům, znalostem, pluginům, nástrojům a agentům a vy vidíte
všechno, co mají vaše skupiny. Pravidlo „zakázat“ neexistuje. Artifacts
(publikované dokumenty) lze sdílet i s konkrétními lidmi. Skupiny se dají
synchronizovat z Google, Okta nebo Microsoftu (Microsoft: Zapíná admin).

**Agent nesahá dál než jeho vlastník** · Dostupné — Rozsah agenta může
jeho přístup dál zúžit; admin mu může položku přidělit i přímo. Kolegové
používají sdíleného agenta s jeho přístupem, ale řádkové politiky se řídí
tím, kdo se právě ptá. Ve sdíleném chatu má každý jen to, co mohou vidět
všichni účastníci společně.

**Simulace konkrétního člověka** · Dostupné — Uvidíte, co kdo dostane
a přes kterou skupinu, ještě než mu to oznámíte.

**Řádkové a sloupcové politiky** · Zapíná admin — Jedna politika na
tabulku omezí řádky nebo zamaskuje sloupce podle toho, kdo se ptá, a ten se
dozví, že vidí filtrovaný výsek.

### Kam data odcházejí

**Běží tam, kde rozhodnete** · Dostupné — Agnes provozujete sami, ve
spravovaném cloudu nebo na vlastních serverech, bez jakéhokoli měření
používání. Kontaktuje vašeho poskytovatele přihlášení, poskytovatele AI
modelu a datové zdroje a MCP servery, které připojíte, a navíc služby
funkcí, které zapnete: Slack, Telegram, e-mailový server, git repozitáře
marketplace, hlasové hovory a platební síť peněženky. Úplný seznam cílů
najde provozovatel v příručce pro nasazení.

**Váš notebook a vaše AI nástroje** · Dostupné — `agnes pull` zkopíruje
datové balíčky, ke kterým máte přístup; tabulka držená jen na serveru se
nekopíruje, u tabulky s politikou ale můžete dostat svůj vlastní
filtrovaný výsek. Asistent, kterého připojíte, předá, co smíte vidět,
svému poskytovateli (viz [Připojte své nástroje](p09-your-tools)).

**Klíče zůstávají na serveru** · Dostupné — Agent v chatu nemá žádný
skutečný klíč; Agnes ho doplní a při každém volání znovu ověří přístup.
**Předpoklady:** webový chat, který zapíná admin.

**Anonymizace dokumentů** · Zapíná admin — Ve složkách SharePointu
označených k anonymizaci se osobní údaje před uložením nahradí
pseudonymy. E-maily, IBANy, rodná a jiná identifikační čísla a telefony se
rozpoznají podle tvaru; jména lidí a firem se nahradí, jen když je najde
automatická detekce, takže některé mohou proklouznout.

### Schvalování a záznamy

**Schvalování** · Dostupné — Akce, které něco mění, se zeptají: **Allow
once** (jednou), **Allow for session** (pro celou konverzaci) nebo
**Deny** (zamítnout); zápis do artefaktu se ptá vždy. Agent spouštěný podle
plánu smí měnit data jen nástroji, které mu vlastník předem schválil.

**Ochranné mantinely** · Dostupné — Sandbox chatu odmítne rizikové příkazy;
položky ve Store (katalogu skills a pluginů) se před instalací ostatními
automaticky kontrolují.

**Auditní log** · Dostupné — Akce adminů a změny čehokoli v nastavení
lidí na jedné časové ose, ve výchozím stavu uchované 365 dní.

**Notifikace** · Dostupné — **Needs you** drží práci, která čeká na vás;
**Updates** zmínky a sdílení. Kopie mohou chodit e-mailem, do Slacku nebo
do Telegramu (Telegram: Zapíná admin; **Předpoklady:** nastavuje
provozovatel). Telegram jen upozorňuje, ptát se v něm nedá.

**Nahlášení problému** · Zapíná admin — Lidé nahlásí problém z nabídky
Help (Agnes přiloží stránku a nedávné chyby) a odpovědi sledují v **My
reports**; admini odpovídají v **Issue reports**. **Předpoklady:** data
aplikace v Postgresu.

### Dohled

**Režim admina** · Dostupné — Admini pracují v samostatném admin rozhraní
(opustí ho přes **Exit admin**) a ve svém profilu si mohou admin práva
v jednom prohlížeči pozastavit.

**Využívání (Adoption)** · Dostupné — Admini vidí, kdo Agnes používá, jak často
a které skills se používají nejvíc.

**Analýza konverzací (Session analysis)** · Zapíná admin — Roztřídí konverzace podle typu
úlohy, druhu selhání a nálady, takže admini vidí, kde se lidé zasekávají.
Stojí jedno volání AI na konverzaci.

### Soukromí

**Soukromé relace** · Dostupné — Relace Claude Code označená
`/agnes-private` se nikdy nenahraje a označení smaže i už nahranou kopii.

**Memory mining je vaše volba** · Dostupné — Vaše relace se použijí, jen
pokud s tím souhlasíte; každé vytěžení spouští admin a návrhy schvaluje
(viz [Firemní znalosti](p04-company-knowledge)).

### Náklady

**Spotřeba a náklady** · Dostupné — **Activity center** ukazuje vaše
relace, tokeny a odhad ceny. Chat má denní limit na člověka, agenti mohou
mít měsíční strop a dotazy do datových skladů mají pojistky proti
nákladům.

## Jak to vypadá {#looks}

```screenshot
path: /admin/access?lens=simulate
state: simulate mode with one analyst selected, showing groups, granted packages, and the "not shared with them" list
crop: main content, without the rail
caption: Simulace konkrétního člověka odpoví na „proč to nevidí?“ dřív, než se kdo zeptá.
```

```screenshot
path: /chats
state: a conversation paused on an approval card with Allow once / Allow for session / Deny
crop: the approval card and the message above it
caption: Akce, které něco mění, čekají, až je člověk povolí.
```

```screenshot
path: /me/activity
state: an analyst with a week of sessions; tokens by day and model, estimated cost
crop: main content
caption: Každý vidí svou vlastní spotřebu a odhad nákladů.
```

## Kdo to řídí {#controls}

| Kdo | Co řídí |
|---|---|
| Každý | Soukromé relace, export z pracovního prostoru, souhlas s memory miningem, vlastní notifikace, schvalování ve vlastních chatech |
| Vlastník agenta | Rozsah agenta, model, měsíční strop a nástroje pro běh bez dozoru |
| Admin | Skupiny, oprávnění, přihlášení, politiky, limity, přepínače, auditní log, spotřebu všech; může smazat libovolného agenta a zneplatnit jeho tokeny |

**Co musí zajistit vaše organizace:** přihlášení (Google, Microsoft, Okta
nebo jiný poskytovatel OpenID Connect, Keboola stack, odkaz v e-mailu nebo
heslo), datové zdroje, účet u poskytovatele AI modelu a admina.

Admini mohou číst chaty a nahrané přepisy relací, proto držte skupinu Admin
malou.

---

*Níže: pro vývojáře*

## Jak to funguje {#how}

```diagram
title: Jeden požadavek, všude stejné kontroly
kind: layers
nodes: Přihlášení (Google, Microsoft, Okta nebo jiný poskytovatel OpenID Connect, Keboola stack, odkaz v e-mailu nebo heslo); Skupiny (přidané adminem nebo synchronizované); Oprávnění na zdroje; Rozsah agenta (přístup vlastníka ∩ rozsah agenta); Politika přístupu (řádky/sloupce pro volajícího); Broker (doplní přihlašovací údaje, hlídá model a rozpočet); Auditní log a evidence spotřeby
edges: Přihlášení -> Skupiny: kdo jste; Skupiny -> Oprávnění na zdroje: co smíte používat; Oprávnění na zdroje -> Rozsah agenta: zúžení pro agenty; Rozsah agenta -> Politika přístupu: filtr podle volajícího; Politika přístupu -> Broker: odchozí volání; Broker -> Auditní log a evidence spotřeby: záznam
caption: Webový chat, Slack, CLI, MCP i API agentů procházejí stejnými vrstvami; žádný z nich přístup nepřidává. Politika přístupu filtruje řádky a sloupce podle volajícího při čtení na serveru.
```

```diagram
title: Kde Agnes běží a co opouští vaši síť
kind: context
nodes: Agnes (jeden image: API, gateway, worker); Postgres; Lidé a jejich AI nástroje; Poskytovatel identity; Poskytovatel AI modelu; Připojené datové zdroje a MCP servery; Služby zapnutých funkcí (Slack, Telegram, e-mailový server, git hosty marketplace, hlasové hovory, síť a obchodníci peněženky)
edges: Lidé a jejich AI nástroje -> Agnes: přihlášené požadavky; Agnes -> Postgres: stav aplikace; Agnes -> Poskytovatel identity: přihlášení, synchronizace skupin; Agnes -> Poskytovatel AI modelu: kroky chatu přes broker; Agnes -> Připojené datové zdroje a MCP servery: extrakce a živé dotazy; Agnes -> Služby zapnutých funkcí: jen když je zapnutá
caption: Agnes a Postgres běží ve vaší síti; každý další box je cíl mimo ni. Stejný image běží ve spravovaném cloudu i na vašich serverech. Úplný seznam cílů včetně stahování image a balíčků je v docs/on-prem-deployment.md, Appendix A.
```

**Identita a přístup.** Každý požadavek se přiřadí konkrétnímu člověku,
jeho skupinám (předem založená skupina **Admin** projde každou kontrolou,
**Everyone** obsahuje všechny účty) a oprávněním těchto skupin. Oprávnění
je řádek *skupina, typ zdroje, zdroj*, takže nový druh zdroje nepotřebuje
změnu databáze. Členství z adresáře nese označení zdroje, takže
synchronizace při přihlášení nikdy neodebere členství přidané adminem.
Artifacts navíc uchovávají přímá oprávnění pro jednotlivé lidi.

**Agent jedná pod omezenou identitou.** Skutečný přístup agenta je průnik
přístupu vlastníka a deklarovaného rozsahu agenta, přepočítaný při každém
požadavku; agent nikdy nezdědí vlastníkova admin práva. Sdílený chat běží
s průnikem přístupů všech účastníků, kteří jsou právě připojení. Delegovaný
dílčí požadavek běží pod identitou původního tazatele, takže řádkové
politiky se dál vážou na něj.

**Politika přístupu** je jeden SQL příkaz na tabulku, který Agnes při
každém čtení na serveru dosadí místo tabulky; e-mail, id a skupiny
volajícího jsou do něj předané jako parametry. Politiku lze připojit jen
k tabulce, která se nedistribuuje (`query_mode='remote'` nebo
`server_only=true`). U takové tabulky v režimu `local`/`materialized`
stáhne `agnes pull` jednorázově volajícímu jeho vlastní filtrovaný výsek
jako snapshot s limitem velikosti; po změně politiky nebo členství ve
skupinách se zastaralý snapshot zablokuje.

**Broker.** Sandbox dostává krátkodobé vstupenky, ne klíče. Volání AI
modelu, API a MCP Agnes, řízení datových aplikací a git vedou přes trasy
brokeru; volání do Agnes se přehrají uvnitř serveru pod nově vystavenou
identitou, takže každá kontrola oprávnění proběhne znovu. Trasa k modelu
odmítne model, na který agent není nastavený, a zastaví se na jeho
měsíčním rozpočtu.

**Záznamy.** Auditní log, přepisy chatů, nahrané i živé relace, souhrny
spotřeby, historie synchronizací, oceněná evidence každého volání LLM
a snímek rozsahu každého běhu agenta. Každá auditní akce je deklarovaná
v katalogu a každá trasa musí v `src/audit_posture.py` deklarovat
rozhodnutí o auditu: akci z katalogu, nebo zdokumentovanou výjimku
(`exempt:<reason>`, pro kontroly dostupnosti a podobný šum). Nový endpoint
tedy nemůže projít bez výslovného rozhodnutí, které jde zkontrolovat;
trasa s výjimkou se záměrně neaudituje.

**Anonymizace** (`src/anonymization.py`) nahradí nejdřív URL, pak podle
tvaru e-maily, IBANy, identifikační čísla a telefony, pak termíny zadané
adminem a nakonec osoby a firmy, které najde detektor entit. Vrstvy podle
tvaru jsou deterministické; jméno nebo firma, které detektor přehlédne, se
uloží tak, jak jsou.

**Memory mining.** Souhlas se ukládá pro každého člověka zvlášť. Běh
spouští admin („Run memory mining“ ve frontě ke schválení na
`/admin/studio/suggestions`, nebo `POST /api/admin/memory-mining/run`) a ten
vytvoří návrhy jen pro lidi se souhlasem, zkontrolované na osobní údaje
a s uvedeným původem. Patří k dřívější podobě firemní paměti a nedělá nic,
dokud je zapnutý `corporate_memory_v2`. Dnes běh vytvoří jeden zástupný
návrh na každého člověka se souhlasem; bohatší vytěžování se napojí za
stejnou kontrolu souhlasu.

### Poznámka k nastavení

| Kontrola | Výchozí stav | Kde |
|---|---|---|
| Webový chat (`chat`) | vypnuto | `/admin/server-config` |
| Politiky přístupu (`access_policies.enabled`) | vypnuto | `/admin/server-config` |
| Limit automatického snapshotu (`access_policies.max_bytes_per_auto_snapshot`) | 10 GiB; `0` vypíná | `/admin/server-config` |
| Synchronizace skupin z Microsoftu (`auth.microsoft.group_sync_enabled`) | vypnuto | `/admin/server-config` |
| Konektor SharePoint, analýza konverzací (`session_analysis`), žebříček spotřeby | vypnuto | `/admin/server-config` |
| Nahlášení problému (`features.issue_reports_enabled`) | vypnuto; potřebuje Postgres | `/admin/server-config` |
| Schvalování v chatu, ochranné mantinely | zapnuto | `/admin/server-config` |
| Denní útrata za chat na člověka (`chat.daily_anthropic_spend_usd`) | 20 USD, nuluje se o půlnoci UTC | `/admin/server-config` (platí po restartu) |
| Uchování auditu (`audit.retention_days`) | 365 | `instance.yaml` |
| Notifikace do Telegramu | nenastaveno | krok provozovatele (token bota na serveru) |

Notifikace, živá telemetrie relací a přihlášení přes Okta/OpenID Connect
potřebují úložiště stavu aplikace v Postgresu, což je standardní nasazení.
Pojistky nákladů se liší podle enginu: BigQuery předem odhadne a omezí
objem skenovaných dat, Databricks omezuje objem vrácených dat.

## Jak na tom stavět {#build}

Všechna volání REST posílají `Authorization: Bearer <your-token>` na
`https://<your-agnes>`.

### Celý příklad: tým, který vidí jen svá nákladová střediska

**Předpoklady.** Jste admin s přihlášeným CLI
(`agnes auth login --server https://<your-agnes>`), politiky přístupu jsou
zapnuté, tabulka `invoices` je zaregistrovaná a drží se jen na serveru
(`--server-only` nebo `query_mode='remote'`), je součástí datového
balíčku a má řádky s `cost_center` rovným `CC-100`. `$user_groups` obsahuje
*názvy* skupin volajícího, proto se skupina jmenuje přesně jako nákladové
středisko.

```bash
agnes admin group create CC-100 --description "Cost center CC-100"
agnes admin group add-member CC-100 alice@example.com
agnes admin grant create CC-100 data_package <package-id> --requirement required

cat > policy.sql <<'EOF'
SELECT * EXCLUDE (email), md5(email) AS email
FROM invoices
WHERE list_contains($user_groups, cost_center)
EOF
agnes admin update-table invoices --policy @policy.sql --policy-note "Finance sees own cost centers"
agnes admin table-policy preview invoices --as alice@example.com
```

**Očekávaný výsledek.** Náhled vypíše `Preview for invoices: N of M
row(s) visible`, kde N je počet řádků `CC-100`, pak seznam sloupců
a ukázkové řádky tak, jak je uvidí Alice, se zahashovaným `email`.
`agnes admin grant list --group CC-100` ukáže oprávnění a
**Audit log** zaznamená skupinu, oprávnění i změnu politiky.

**Typické chyby.**
- `access_policies_disabled` — přepínač je vypnutý; zapněte politiky
  přístupu v `/admin/server-config`.
- `access_policy_requires_undistributed` — tabulka se pořád kopíruje na
  notebooky; nejdřív spusťte
  `agnes admin update-table invoices --server-only`.
- `0 of M row(s) visible` s poznámkou — žádný název skupiny se nerovná
  hodnotě `cost_center` (zkontrolujte překlepy a velikost písmen), nebo je
  prázdná mapovací tabulka, kterou politika připojuje. Má-li člověk víc
  středisek, připojte mapovací tabulku místo jedné skupiny na středisko.

### Přehled příkazů

```bash
agnes admin grant list --group CC-100
agnes admin table-policy show <table>
agnes admin activity --since 7d --result-class denied
curl -H "Authorization: Bearer <your-token>" \
  "https://<your-agnes>/api/admin/activity?since_minutes=1440&result_class=denied"
agnes notifications list --needs-you
agnes notifications read --all --updates
agnes telemetry enable
agnes telemetry status
agnes telemetry disable
agnes mark-private --session <id>
agnes agent update <slug> --budget 2000000
agnes query "SELECT COUNT(*) FROM agnes_sessions"
```

Nástroje MCP pro vašeho asistenta: `notifications_list`
a `notification_mark_read`; admini mají navíc `activity`, stejnou časovou
osu jako stránka Audit log.

## Jak to rozšířit {#extend}

- **Nové typy zdrojů** se zapojí do modelu skupin a oprávnění registrací
  typu zdroje, bez migrace databáze (`docs/RBAC.md`).
- **Zdroje skupin z adresáře.** Okta je první adaptér nad společným
  mechanismem obnovy skupin z adresáře.
- **Vlastní monitoring.** Strukturované logy v JSON, endpoint `/metrics` pro
  Prometheus a volitelný export trasování přes OpenTelemetry.
- **Vlastní přehledy.** Tabulky `agnes-usage` (`agnes_sessions`,
  `agnes_turns`, `agnes_telemetry`, `agnes_audit`, `agnes_llm_calls`) se
  dají dotazovat a publikovat jako jakákoli jiná data, třeba jako živý
  artefakt.

## Co chystáme {#next}

*Navrženo, zatím není k dispozici.*

- **Skupiny z adresáře Microsoft Entra a Google přes stejný mechanismus
  jako u Okty**, načítané na serveru s oprávněním aplikace místo tokenu
  konkrétního člověka.
- **Jedno úložiště relací** pro nahrané i živé relace.

## Kde se dozvědět víc {#more}

- Uživatelská příručka na `/documentation`: *Privacy and your data*,
  *Admin guide: people, groups and access*, *Admin guide: setting up your
  instance*, *Sending your Claude Code and Codex sessions*, *Notifications*,
  *Troubleshooting and getting help* (nahlášení problému).
- Všechny odchozí cíle: `docs/on-prem-deployment.md`, *Appendix A — What
  leaves your network*.
- Prohlášení o ochraně soukromí instance: `/privacy`.
- Související stránky: [Ptejte se Agnes](p01-ask-agnes),
  [Firemní data a přístup](p02-trusted-data),
  [Firemní znalosti](p04-company-knowledge),
  [Agenti, kteří pracují za vás](p05-agents),
  [Datové aplikace](p07-data-apps),
  [Připojte své nástroje](p09-your-tools),
  [Agenti, kteří umí platit](p11-agent-wallet),
  [Technický průvodce](t-technical-deep-dive).
