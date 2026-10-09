# Skills a pluginy

**V Agnes:** Library, Marketplace, Store

Jednou zapíšete, jak váš tým určitou věc dělá, a řídí se tím každý agent, kterého používáte: ve webovém chatu, v Claude Code, ve vlastních agentech i v dalších AI nástrojích připojených k Agnes.

> **Stav:** Dostupné

## Proč na tom záleží {#why}

Každý tým má postupy, které AI asistent neuhodne, třeba které tabulky musí použít analýza odchodu zákazníků. Když leží v osobních poznámkách, vysvětlují se v každém chatu znovu a u každého kolegy vypadají trochu jinak. Agnes jim dává jedno společné, řízené místo.

**Skill, nebo plugin?**

- **Skill** (dovednost) je jeden sepsaný postup: kdy ho použít a jaké kroky udělat. Agent si ho načte, když to úkol vyžaduje, nebo ho vyberete podle názvu.
- **Plugin** je balíček, který nainstalujete jedním krokem. Může přinést několik skills, šablony agentů, příkazy, pomocné skripty nebo připojení k dalším nástrojům.
- **Šablona agenta** (agent template) je připravená role s pokyny pro agenta. Sama nedává přístup k žádným datům.
- **Připojení** (connection) zpřístupní agentům nástroje jiného systému, třeba evidence požadavků.

**Příklad.** Controllerka napíše skill „Monthly board revenue pack“: které definice a tabulky použít, jak má výstup vypadat a co zkontrolovat. Nejdřív ho zkouší sama, pak ho nasdílí skupině Finance. Kolegové ho vyberou ve webovém chatu přes `/`, plánovaný agent podle něj připraví první verzi a uživatelé Claude Code ho dostanou na začátku sezení.

## Co můžete dělat {#can-do}

**Najít, co smíte používat** · Dostupné — **Library** (knihovna) ukazuje skills, pluginy, šablony agentů a připojení vedle vašich dat. Vidíte jen to, co bylo přiděleno vašim skupinám. Některé instance ukazují skills a pluginy také na samostatné stránce **Marketplace**.

**Přidat do svého stacku** · Dostupné — Tlačítko **Add to my agents** přidá položku do vašeho *stacku*, tedy sady věcí, které používají vaši agenti. Stejně ji i odeberete. Pluginy, které admin označí jako povinné, jsou ve stacku vždy.

**Používat všude** · Dostupné — Ve webovém chatu napište `/` a vyberte skill (samotný webový chat zapíná admin). Claude Code dostane váš stack na začátku sezení; Codex a další složky v počítači ho získají příkazem `agnes global enable`. Vaši vlastní agenti používají jen to, co jim povolíte v části **Capabilities**. AI nástroje připojené přes MCP konektor Agnes si mohou vypsat vaše skills i s plným textem.

**Napsat vlastní v Builderu** · Dostupné — Popište postup nebo přiložte soubor; Builder z toho připraví návrh, který upravíte. Pak zvolíte, kdo ho smí používat: **Only me** (jen já), **These groups** (vybrané skupiny) nebo **Everyone in the organization** (celá organizace). Plugin nebo skill s dalšími soubory nahrajete jako zip.

**Sdílet ve Store** · Dostupné — *Store* je místo, kde lidé sdílejí, co vytvořili, a ostatní to instalují, hodnotí a hlasují. Starší stránky ho ještě nazývají Flea Market. Když nahraná položka kontrolou neprojde, dozvíte se proč. Po aktualizaci zůstávají kolegové u předchozí schválené verze, dokud nová kontrolou neprojde.

**Získat kurátorované pluginy** · Dostupné — Admini zaregistrují git repozitáře s pluginy, o které se stará některý tým. Agnes je každou noc synchronizuje a každý plugin ukáže jen skupinám, kterým byl přidělen.

**Používat nástroje jiných systémů** · Dostupné — Admin připojí další systémy jako *MCP sources* (MCP je standardní způsob, jak AI nástroje volají vnější služby). Nástroj označený **Writes not allowed** mění data a zůstane nedostupný, dokud admin nepovolí zápis některé z vašich skupin. Některá připojení vyžadují, abyste se nejdřív sami přihlásili v části **My connections**.

## Jak to vypadá {#looks}

```screenshot
path: /library
state: Capabilities view filtered to skills and plugins, one row "Required", one row not yet added, the Filter menu open on "Not added yet"
crop: content area only, without the rail
caption: Jeden seznam všeho, co smíte používat, s tlačítkem Add to my agents u každého řádku.
```

```screenshot
path: /skills
state: the Builder with a drafted skill and the "Only me / These groups / Everyone in the organization" choice, "These groups" selected with two group chips
crop: full builder area
caption: Builder připraví skill z rozhovoru; vy rozhodnete, kdo ho dostane.
```

```screenshot
path: /chat
state: the message box with "/" typed and the menu listing built-in and stack skills (instance with chat on)
crop: message box and the open menu
caption: Ve webovém chatu vyberete skill po napsání /.
```

**Krok za krokem.** V Builderu popíšete postup a uložíte ho jako **Only me**. Vyzkoušíte ho v několika chatech přes `/`. Pak ho nasdílíte skupinám svého týmu, které si ho mohou přidat hned, zatímco kontrola běží, nebo zvolíte **Everyone in the organization**: v Library se objeví, jakmile kontrolou projde.

## Kdo to řídí {#controls}

**Předpoklady:** klíč k AI poskytovateli pro automatickou kontrolu modelem; bez něj čekají položky pro celou organizaci na admina.

- **Vy** vidíte položky přidělené některé z vašich skupin a rozhodujete, co máte ve stacku, kromě povinných položek.
- **Agent** používá jen skills a pluginy povolené v jeho Capabilities, v mezích přístupu svého vlastníka.
- **Autoři** rozhodují, kdo smí jejich výtvor používat, a mohou ho aktualizovat.
- **Admini** registrují kurátorované marketplacy a MCP zdroje, přidělují pluginy skupinám jako povinné nebo dostupné, povolují zapisující nástroje a spravují frontu kontrol ve Store: zkusí zadrženou kontrolu znovu nebo zablokování přebijí (zapíše se do auditního záznamu).
- **Kontrola ve Store** se řídí tím, pro koho položka je:
  - Každé nahrání nejdřív projde okamžitými kontrolami: platný balíček a dost obsahu, hledání spouštění kódu, natvrdo vložených tajných údajů, destruktivních operací se soubory a podezřelé síťové komunikace. Položka, která neprojde, se odmítne i s důvody.
  - **Only me:** dokud zůstává soukromá, další kontrola neběží.
  - **These groups:** skupiny ji mohou používat hned; zároveň se spustí kontrola modelem, a pokud položku zamítne, skupiny k ní ztratí přístup.
  - **Everyone in the organization:** položka je skrytá, dokud kontrolou modelem neprojde, nebo dokud ji neschválí admin, pokud AI poskytovatel není nastavený.
  - Pokud admin kontrolu vypne, položky, které projdou okamžitými kontrolami, se zveřejní bez kontroly modelem.

---

*Níže: pro vývojáře*

## Jak to funguje {#how}

```diagram
title: Jak se skills a pluginy dostanou do Agnes
kind: layers
nodes: Kurátorované git repozitáře; Nahrání do Store; Vestavěné pluginy; MCP zdroje; Kontrola ve Store; Katalog Agnes
edges: Kurátorované git repozitáře -> Katalog Agnes: noční synchronizace; Nahrání do Store -> Kontrola ve Store: kontroly, pak model; Kontrola ve Store -> Katalog Agnes: schválené nebo sdílené; Vestavěné pluginy -> Katalog Agnes: součást Agnes; MCP zdroje -> Katalog Agnes: nástroje podle skupin
caption: Všechny zdroje skončí v jednom katalogu. Nahrání do Store projde nejdřív okamžitými kontrolami a pak kontrolou modelem; do katalogu se dostane schválené nebo sdílené se skupinami.
```

```diagram
title: Jak se dostanou k lidem
kind: layers
nodes: Katalog Agnes; Přidělení a váš stack; Stránka Library; Sandbox webového chatu; Claude Code (marketplace.zip / marketplace.git); Vaši agenti; MCP klienti
edges: Katalog Agnes -> Přidělení a váš stack: filtr pro každého; Přidělení a váš stack -> Stránka Library: procházet, přidat, odebrat; Přidělení a váš stack -> Sandbox webového chatu: instalace při startu sezení; Přidělení a váš stack -> Claude Code (marketplace.zip / marketplace.git): jeden osobní marketplace; Přidělení a váš stack -> Vaši agenti: Capabilities; Přidělení a váš stack -> MCP klienti: nástroj skills
caption: Každý dostane jen to, co mu bylo přiděleno a co má ve stacku.
```

**Zdroje.** Kurátorované git repozitáře registrované adminem (klonují se každou noc, čte se standardní `.claude-plugin/marketplace.json`), Store a vestavěné pluginy (`agnes-analyst`, `agnes-operator`, `artifact-publisher`, `data-app-builder` a `agent-wallet` tam, kde je zapnutá Agent Wallet).

**Jeden marketplace pro každého.** Agnes katalog znovu nabízí filtrovaný podle přidělení skupinám daného člověka a zúžený na jeho stack: povinná přidělení vždy, dostupná po přidání. Plugin, který admin vypnul, se odstraní dřív, než se přidělení vůbec posuzují. Admini nevidí automaticky všechno; svůj pohled si skládají přidělením skupině, ve které jsou. Claude Code si marketplace stáhne s tokenem daného člověka jako `GET /marketplace.zip` (obnovuje ho hook na začátku sezení), nebo naklonuje `/marketplace.git`. Po změně během sezení ho obnoví `/update-agnes-plugins` a pak `/reload-plugins`. Webový chat instaluje stejné skills do sandboxu chatu na začátku sezení.

**Jeden model Library.** Stránka `/library`, `/api/library`, příkazy `agnes library` i MCP nástroje `library_*` čtou stejný model, takže název, vlastník, sdílení i stav přístupu se mezi nimi nikdy neliší.

**Stavy kontroly ve Store.** Okamžité kontroly běží synchronně při každém nahrání; neúspěch vrátí `422` s `"code": "validation_failed"` (manifest, obsah, kvalita) nebo bezpečnostní blokaci a nic se neuloží. Dál, pokud je `guardrails` zapnutý (výchozí stav):
- `access=everyone`: položka je `pending` a podání `pending_llm`; kontrola modelem běží na pozadí a položku schválí, nebo zablokuje. Bez nastaveného AI poskytovatele zůstane podání v `pending_llm`, dokud ho admin nespustí znovu nebo nepřebije.
- `access=private`: podání se odloží jako nezveřejněné a kontrola modelem neběží. **These groups** je soukromá položka plus přidělení skupinám (`PUT /api/sharing/store_entity/{id}`); přidělení uvolní odloženou kontrolu, členové skupin mohou položku instalovat, zatímco běží, a zamítnutí jim přístup odebere při dalším čtení.
- Změna z `private` na `everyone` se vrací do kontroly a skončí v `pending`; z `everyone` na `private` je to jen změna viditelnosti.
Když je `guardrails` vypnutý, okamžité kontroly běží dál a položky se schválí bez kontroly modelem.

**Připojení** vznikají z MCP zdrojů. V režimu *passthrough* se nástroje zdroje nabízejí živě volajícím, kterým byly přiděleny; nástroj, který mění data, potřebuje výslovné povolení zápisu. V režimu *materialize* se výsledky ukládají jako tabulky. Zdroj může používat jedno sdílené přihlášení, nebo přihlášení každého člověka.

## Jak na tom stavět {#build}

### Úplný příklad: zveřejnit skill z jednoho souboru Markdown

**Předpoklady:** přihlášené CLI Agnes (`agnes auth login --server https://<your-agnes>`) a soubor `SKILL.md` s popisem, který říká, kdy skill použít.

```bash
agnes store publish-md board-revenue-pack ./SKILL.md --type skill
agnes store status <id> --wait
```

**Očekávaný výsledek:** první příkaz vypíše `Published: id=<id> name=board-revenue-pack version=...` a na instanci se zapnutou kontrolou i `Held for automated review`. `agnes store status --wait` čeká na verdikt a skončí s kódem `0`, když je položka zveřejněná (`approved` nebo `overridden`).

**Typické chyby:**
- `422 validation_failed`: okamžité kontroly neprošly, třeba kvůli příliš krátkému obsahu. Nic se neuložilo; opravte soubor a spusťte příkaz znovu. `GET /api/store/guardrails` vrátí minimální limity obsahu.
- Kód `1` se `submission: blocked_llm`: kontrola modelem položku zamítla; řádek `summary` říká proč.
- Kód `2` po vypršení času s `pending_llm`: AI poskytovatel není nastavený, nebo kontrola ještě běží. Admin ji může zopakovat nebo přebít na `/admin/store/submissions`.

`publish-md` zveřejňuje pro celou organizaci. Chcete-li položku ponechat soukromou nebo ji sdílet se skupinami, použijte Builder nebo `agnes store update <id> --access private`.

### Přehled

**REST:** `GET /api/library`, `GET /api/library/{kind}/{item_id}`, `POST` / `DELETE /api/library/{kind}/{item_id}/membership` (přidat do stacku nebo z něj odebrat), `GET` / `POST /api/store/entities`, `GET /api/store/entities/{id}/status`, `GET /marketplace.zip`.

**CLI:**

```bash
agnes library list --filter kind=skill
agnes library show plugin <marketplace>/<plugin>
agnes library add skill <id>
agnes marketplace search -q "pdf" --source curated
agnes store upload skill ./my-skill.zip
agnes global enable --client codex
```

Pro adminy: `agnes admin marketplace list|sync|disable-plugin|enable-plugin`, `agnes admin mcp source add|list|grant`, `agnes admin mcp tool grant`.

**MCP nástroje:** `library_list`, `library_show`, `library_add`, `library_remove`, `marketplace_search`, `marketplace_detail`, `skills`, `chat_skills`, `store_publish_markdown`, `store_status`, `store_rate`.

## Jak to rozšířit {#extend}

- **Provozovat kurátorovaný marketplace.** Funguje libovolný git hosting. Soubor `.claude-plugin/marketplace-metadata.json` přidá titulní obrázky, ukázková videa, odkazy na dokumentaci a upozornění na ukončení; `agnes marketplace scaffold-metadata <repo-path>` ho vygeneruje a `--check` hlídá jeho aktuálnost v CI. Plugin, který správci označí jako ukončený, se stáhne na všech instancích, které repozitář používají.
- **Psát skills, které agent správně vybere.** Jeden účel na skill, popis, který říká, kdy ho použít, a stručné tělo s podklady vedle `SKILL.md`. Linter skills upozorní na příliš dlouhé nahrané skills nebo téměř duplikáty, s identifikátorem pravidla a návrhem opravy.
- **Připojit další systém.** Zaregistrujte libovolný MCP server jako zdroj (stdio, SSE nebo HTTP), nebo vyberte z vestavěného katalogu MCP. Agent může mít ke zdroji vlastní přihlašovací údaj, takže plánované běhy jednají pod jeho identitou.
- **Přidat pravidlo kontroly.** Okamžité kontroly jsou seznam pravidel v kódu; nové pravidlo s testovacím vzorkem je rozšíří pro všechny instance.
- **Dodat content system.** Content system je skill, který popisuje, jak se píše určitý druh dokumentu, a používá se při publikování Artifacts; zveřejníte ho z jednoho souboru `content-system.json` příkazem `agnes content-system publish`. Viz [Publikujte a spolupracujte](p06-artifacts).

## Co chystáme {#next}

Navrženo, zatím není k dispozici:

- **Nejdřív zveřejnit pro všechny, kontrolovat potom.** Návrh umožní, aby položka pro celou organizaci byla dostupná hned a kontrola ji případně stáhla dodatečně, s upozorněním autorovi a možností obnovení adminem. Sdílení s vybranými skupinami už takhle funguje. Stav: čeká na schválení (`docs/superpowers/specs/2026-07-28-skill-sharing-audience-model.md`, fáze 2).

## Kde se dozvědět víc {#more}

- Uživatelská dokumentace: *Skills and plugins* (`/documentation/skills-and-plugins`), *Connecting your AI tools* (`/documentation/connect-your-tools`), *The Agnes CLI and Claude Code* (`/documentation/cli-and-claude-code`), *Using Agnes from Codex* (`/documentation/using-agnes-from-codex`). Ukázky podání, která prošla a neprošla: **Submission examples** (`/store/examples`).
- Související stránky: [Ptejte se Agnes](p01-ask-agnes), [Agenti, kteří pracují za vás](p05-agents), [Publikujte a spolupracujte](p06-artifacts), [Připojte své nástroje](p09-your-tools), [Řízení, soukromí a náklady](p10-governance), [Technický průvodce](t-technical-deep-dive).
