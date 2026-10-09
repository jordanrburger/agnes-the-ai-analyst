# Agnes

**V Agnes:** celý produkt

Ověřitelné odpovědi z firemních dat, v mezích vašeho přístupu.

> **Stav:** Dostupné

**Předpoklady:** viz [Co zajistí vaše organizace](#provides).

- **Vidíte jen to, k čemu máte přístup**, a stejně tak každý AI nástroj, který si připojíte. [Řízení, soukromí a náklady](p10-governance)
- **Odpovědi, které si ověříte**, s uvedenými zdroji a dohodnutými definicemi. [Metriky a byznysové definice](p03-trusted-numbers)
- **Provozuje ji vaše firma**, ve spravovaném cloudu nebo na vlastní infrastruktuře. [Řízení, soukromí a náklady](p10-governance)

Ptejte se na firemní informace a dostávejte odpovědi, které si můžete ověřit, svěřte opakovanou práci agentům a sdílejte výsledky, to vše v mezích přístupu, který řídí vaše firma.

```diagram
title: Kde Agnes stojí
kind: context
nodes: Firemní systémy (Keboola, BigQuery, Databricks, Snowflake, Jira, SharePoint, MCP servery); Agnes (katalog, definice, znalosti, skills, agenti, artifacts, aplikace, pravidla přístupu, audit); Lidé; Jejich AI nástroje (webový chat, Slack, Claude, ChatGPT, Cursor, Claude Code, Codex, CLI); Poskytovatel AI modelu
edges: Firemní systémy -> Agnes: data a dokumenty; Agnes -> Poskytovatel AI modelu: požadavky, klíč přidá až server; Agnes -> Jejich AI nástroje: jen to, k čemu má daný člověk přístup; Lidé -> Jejich AI nástroje: otázky a úkoly
caption: Správce jednou napojí vaše systémy. Každý člověk i každý jeho AI nástroj pak dostane jen to, k čemu má ten člověk přístup.
```

## Co můžete dělat {#can-do}

### Ptejte se a hledejte {#ask}

- **[Ptejte se Agnes](p01-ask-agnes)** · Zapíná admin — Ptejte se běžnou řečí ve webovém chatu nebo ve Slacku; přikládejte soubory, dostávejte grafy.
- **[Firemní data a přístup](p02-trusted-data)** · Dostupné — V **Library** najdete data, která smíte používat.
- **[Metriky a byznysové definice](p03-trusted-numbers)** · Dostupné — Dohodnutý význam „tržeb“ nebo „churnu“; agenti mají pokyn se jím řídit a Agnes upozorní, když se zdá, že dotaz definici porušuje. Dotaz přitom nikdy nezastaví.
- **[Firemní znalosti](p04-company-knowledge)** · Dostupné — Firemní pravidla, která zná každý agent, a dokumenty, ve kterých lze hledat podle významu.

### Automatizujte {#automate}

- **[Agenti, kteří pracují za vás](p05-agents)** · Dostupné — Sestavte si asistenta v konverzaci, spouštějte ho z chatu, podle plánu nebo přes API a nasdílejte ho. Potřebuje zapnutý webový chat.

### Sdílejte a stavějte {#share}

- **[Publikujte a spolupracujte](p06-artifacts)** · Zapíná admin — Dokument s jedním stálým odkazem, verzemi a komentáři k pasážím.
- **[Datové aplikace](p07-data-apps)** · Zapíná admin — Popište dashboard, formulář nebo malý nástroj; Agnes ho postaví a provozuje.
- **[Skills a pluginy](p08-skills-and-plugins)** · Dostupné — Jednou zapište, jak váš tým pracuje; vaši agenti se tím budou řídit.

### Po svém a pod kontrolou {#control}

- **[Připojte své nástroje](p09-your-tools)** · Dostupné — Používejte Agnes z Claude, ChatGPT, Cursoru, Claude Code, Codexu nebo z terminálu.
- **[Řízení, soukromí a náklady](p10-governance)** · Dostupné — Skupiny a oprávnění, schvalování, auditní záznam a náklady po lidech.

### Experimentální {#experimental}

- **[Agenti, kteří umí platit](p11-agent-wallet)** · Experimentální — Agent nakoupí placenou datovou službu v rozpočtu, který nastavil člověk.
- **Zavolejte agentovi** · Experimentální — Mluvte s agentem v prohlížeči nebo po telefonu. [Ptejte se Agnes](p01-ask-agnes)

### Nápověda a první kroky {#help}

- **Začínáme (Getting started)** · Dostupné — Seznam vašich prvních kroků.
- **Dokumentace (Documentation)** · Dostupné — Uživatelská příručka na `/documentation`; chat z ní odpovídá i na otázky „jak na to?“.
- **Novinky (What’s new)** · Dostupné — Poznámky k vydáním na `/whats-new`. Stránka **News** od vašich správců: Zapíná admin.
- **Nahlásit problém (Report a problem)** · Zapíná admin — Nahlaste problém z nabídky Help a sledujte ho v **My reports**. **Předpoklady:** app-state v Postgresu.


## Jak to vypadá {#looks}

```screenshot
path: /chat
state: zodpovězená otázka s grafem a rozbaleným řádkem Sources, ve kterém je jedna tabulka a jedna metrika
crop: jen karta odpovědi, bez navigační lišty
caption: Zeptáte se běžnou řečí a odpověď přijde s grafem a čísly, ze kterých vychází.
```

```screenshot
path: /library
state: záložka Knowledge s alespoň čtyřmi datovými balíčky, mix stavů „Agents can query this“ a „Add to my agents“
crop: jen seznam, bez lišty
caption: Library ukazuje na jednom místě, co smíte používat.
```

```screenshot
path: /artifacts/<id>
state: publikovaný report s jedním otevřeným komentářem k pasáži a viditelným číslem verze
crop: dokument a panel komentářů, bez lišty
caption: Jeden odkaz, aktuální verze a komentáře přesně u pasáže, které se týkají.
```

## Co kdy použít? {#which}

| | K čemu slouží | Kdo se o to stará | Čí přístup používá |
|---|---|---|---|
| **Chat** | Otázka, kterou máte teď, nebo průzkum tématu | Vy | Váš. Ve sdílené konverzaci jen to, k čemu mají přístup všichni přítomní účastníci zároveň. |
| **Agent** | Opakovaná nebo jasně vymezená práce | Jeho vlastník | Přístup vlastníka, případně zúžený. Kolegové používají přístup agenta; pravidla pro řádky platí pro toho, kdo se ptá. |
| **Artifact** | Dokument, který lidé čtou, komentují a vracejí se k němu | Vlastník a Editoři | Kdo ho otevře, určuje sdílení. Živá data ukážou všem stejná čísla, nebo každému čtenáři jen jeho řádky. |
| **Datová aplikace** | Nástroj, ve kterém lidé klikají nebo zadávají data | Její vlastník | Režim Owner: přístup vlastníka. Režim Viewer: nejvýš to, co smí vidět divák i vlastník zároveň. |

## Co zajistí vaše organizace {#provides}

- **Přihlášení** přes Google, Microsoft, Okta nebo jiného poskytovatele OpenID Connect, Keboola stack, odkaz v e-mailu nebo heslo.
- **Zdroje dat**, které připojí správce.
- **Klíč k poskytovateli AI** na serveru.
- **Správce**, který rozhoduje, kdo co vidí a co je zapnuté; artifacts a datové aplikace připraví **provozovatel** instance.

## Pro koho je Agnes {#who}

Business uživatelé začnou stránkou [Ptejte se Agnes](p01-ask-agnes), analytici stránkou [Připojte své nástroje](p09-your-tools), správci stránkou [Řízení, soukromí a náklady](p10-governance) a vývojáři [technickým průvodcem](t-technical-deep-dive).

## Co je nového, září–říjen 2026 {#new}

Od září: Artifacts s živými daty (Zapíná admin), agenti spouštění podepsaným webhookem (Zapíná admin), katalog asi 75 nástrojových serverů, schránka upozornění **Needs you** a podpora Codexu (Dostupné), hovory s agentem a agenti, kteří umí platit (Experimentální). Všechny změny od 1. srpna, s filtrem podle období a tématu: [Co je nového v Agnes](whats-new).

## Jak číst stav {#status}

| Štítek | Význam |
|---|---|
| **Dostupné** | Zapnuté ve výchozím stavu. Může ale mít předpoklady. |
| **Zapíná admin** | Ve výchozím stavu vypnuté. Zapne ho správce v **Server configuration**, nebo provozovatel, když je přepínač zamčený; stránka pak uvádí **Předpoklady:** připraví provozovatel. |
| **Experimentální** | Ve výchozím stavu vypnuté a stále se mění. Zapíná se stejně. |

Řádek **Předpoklady:** uvádí, co funkce potřebuje navíc, třeba Postgres, klíč k poskytovateli AI nebo oprávnění pro vaši skupinu.

## Kde se dozvědět víc {#more}

- [Technický průvodce](t-technical-deep-dive); na `/how-it-works` na vaší instanci připojíte své AI nástroje.

<!-- sources: docs/product/product-pages/REVISION-1.md (names, badges, permission story); docs/product/product-pages/research/astra-review-1.md (sections 1, 2, 4, 6); app/switches.py (chat, artifacts, data_apps, voice_calls, wallet, onboarding on, news off, issue_reports off and PG-only; artifacts and data_apps editable=False); app/auth/providers/ and app/auth/sso_presets.py (google, microsoft, okta/generic OIDC, keboola, email, password); app/web/templates/_app_rail.html (Help menu: Report a problem, My reports, Documentation, What's new, News; Getting started); CHANGELOG.md 1.0.0–1.5.1 (2026-09-16 to 2026-10-08) and changelog.d/agent-voice-calls.md, agent-switchboard.md, artifact-cover-images.md (merged to main); app/user_docs/chats.md (co-drive); app/user_docs/artifacts.md (live data modes, present as slides); pages p01–p11 -->