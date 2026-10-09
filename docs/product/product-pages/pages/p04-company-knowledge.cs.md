# Firemní znalosti

**V Agnes:** Memory, Collections

Agnes najde firemní dokumenty, použije pravidla, která má vaše organizace sepsaná, a pamatuje si vaše vlastní preference. Nikdo pak nemusí stejnou věc vysvětlovat dvakrát.

> **Stav:** Dostupné

**Předpoklady:** každá karta nese vlastní stav. Fakta z dokumentů potřebují aplikační data v Postgresu a klíč k poskytovateli AI; osobní paměť potřebuje aplikační data v Postgresu a webový chat.

## Proč na tom záleží {#why}

Data říkají, co se stalo; znalosti říkají, jak je číst: „partnerské tržby se účtují o měsíc později“. Takové znalosti často nosí v hlavě pár lidí nebo leží ve složkách, kam AI asistent nedohlédne. Tahle stránka odpovídá na tři otázky:

- **Najít dokumenty.** Kde je smlouva, směrnice nebo projektová poznámka a co přesně v ní stojí?
- **Použít firemní znalosti.** Jak se agent dozví pravidla a výjimky, na kterých se organizace shodla?
- **Pamatovat si moje preference.** Jak si chat udrží, co jste mu řekli minule, a jen to, co jste schválili?

**Příklad.** Analytička z financí se ptá na partnerské tržby za minulé čtvrtletí. Agent už zná pravidlo z domény Finance „partnerské tržby se zpožďují o měsíc“, posune období, vysvětlí proč a ocituje článek smlouvy z kolekce „Partner agreements“.

## Co můžete dělat {#can-do}

### Najít dokumenty

**Hledat v dokumentech podle významu** · Dostupné — *Collection* (kolekce) je pojmenovaná sada dokumentů v Library (knihovně), nahraných ručně nebo převzatých z připojeného zdroje. Hledání kombinuje přesná slova s významem, takže dotaz „jak účtujeme vratky“ najde i odstavec o dobropisech.

**Jedním dotazem prohledat všechno** · Dostupné — Jedno hledání projde dokumenty, znalostní položky, definice metrik, glosář i katalog tabulek. Agent ho použije sám, když to otázka vyžaduje.

**Vidět fakta i s větou, ze které pocházejí** · Zapíná admin — Agnes umí číst dokumenty a ukládat z nich *claims* (tvrzení) o klientovi, člověku nebo zakázce, vždy s doslovnou citací a datem. Stránka souboru je ukazuje s **Quote** (citací) u každého řádku a upozorní, když jiný dokument, který smíte otevřít, tvrdí něco jiného.

**Připojit SharePoint** · Zapíná admin — Administrátor připojí weby nebo složky SharePointu; stanou se z nich kolekce, které se průběžně synchronizují. U každé složky rozhodne, zda se jména pseudonymizují a zda se převezmou oprávnění ze SharePointu. Kdo smí kolekci číst, může požádat o okamžité přeindexování jedné její složky, s výjimkou pseudonymizovaných složek.

### Použít firemní znalosti

**Sdílené znalosti podle témat** · Dostupné — Krátké, zkontrolované znalostní položky jsou seskupené do *memory domains* (paměťových domén), třeba Finance nebo Sales, na stránce **Memory**. Položky označené **Required** (povinné) dostane každý agent, který doménu smí používat. Hlasujete pro (užitečné) nebo proti (zastaralé) a nepovinné položky můžete vyřadit z toho, co dostává váš agent.

**Rozhodněte, jestli vaše sezení smějí vylepšovat firemní znalosti** · Dostupné — Na stránce **Memory mining** (vytěžování paměti) souhlas dáte nebo odvoláte; dokud ho nedáte, jste vynechaní. Když admin spustí vytěžování, zahrne jen lidi se souhlasem a vše navržené se kontroluje na osobní údaje, nese informaci, že pochází od vás, a před zveřejněním prochází schválením. Samotné vytěžování je zatím v začátcích: dnes běh vytvoří jen zástupný návrh (viz [Jak to funguje](#how)).

### Pamatovat si moje preference

**Chat si pamatuje, co schválíte** · Zapíná admin — Chat si může zapamatovat trvalou preferenci („odpovídej česky“, „částky v tisících“) nebo to, na čem pracujete. Nic se neuloží, dokud nestisknete **Save**. Všechny poznámky najdete v nabídce účtu pod **What Agnes remembers**, kde je upravíte, odeberete nebo vrátíte. Paměť si můžete pro sebe vypnout, nebo jednu konverzaci zahájit přes **Chat without memory** (chat bez paměti).

**Každý agent má vlastní zápisník** · Dostupné — Agent, kterého postavíte, si může mezi běhy dělat poznámky. Rozhodujete, zda je smí psát vůbec, jen navrhovat, nebo zapisovat rovnou. Viz [Agenti, kteří pracují za vás](p05-agents).

## Jak to vypadá {#looks}

```screenshot
path: /library/<collection-slug>/f/<file-id>
state: a document with the Knowledge graph section open, one row expanded to its Quote, one row marked as differing elsewhere
crop: the Knowledge graph section
caption: Každé fakto na stránce souboru nese větu, ze které pochází.
```

```screenshot
path: /library
state: the Library scrolled to the Files, Apps and Memory bands, with several memory domains marked "Agents can query this"
crop: list area only, without the rail
caption: V Library jsou sdílené paměťové domény vedle souborů a aplikací. U každého řádku je vidět, jestli se na něj vaši agenti mohou ptát.
```

```screenshot
path: /me/memories
state: one note in "Waiting for you", three "Active", one "Removed"; the "Remember things about me" setting visible
crop: full content area
caption: Všechno, co si o vás chat pamatuje, na jednom místě.
```

**Krok za krokem.** Napíšete „částky od teď ukazuj v tisících“. Pod odpovědí se objeví řádek **Remember for next time**; stisknete **Save**. Od příští konverzace jsou částky v tisících a poznámka je v sekci **Active** na stránce **What Agnes remembers**.

## Kdo to řídí {#controls}

- **Vy** vidíte kolekce, paměťové domény a fakta z dokumentů přidělené některé z vašich skupin. Když něco chybí, možná vám to přiděleno není; zeptejte se admina.
- **Agent** pracuje v mezích přístupu svého vlastníka, které může dál zúžit jeho rozsah (scope); v něm lze vyjmenovat domény a kolekce, které smí používat.
- **Admini** zakládají paměťové domény a položky, označují povinné položky, posuzují návrhy a přidělují domény a kolekce skupinám. Vlastník kolekce ji také může sdílet se skupinami, ve kterých je.
- **Kurátoři domén**, tedy lidé s kurátorským oprávněním k doméně, rozhodují o návrzích v ní, aniž by byli admini.
- **Vaše vlastní volby:** souhlas s memory miningem, vypnutí osobní paměti, konverzace bez paměti a v Claude Code příkaz `/agnes-private`, po kterém se sezení vůbec nenahraje.
- **Dobré vědět:** admini na své instanci mohou číst přepisy konverzací a odvolání souhlasu s memory miningem nezastaví samostatné zachytávání oprav. Viz [Řízení, soukromí a náklady](p10-governance).

---

*Níže: pro vývojáře*

## Jak to funguje {#how}

```diagram
title: Odkud firemní znalosti přicházejí
kind: layers
nodes: Konverzace; Admini a kurátoři; Nahrané soubory; SharePoint; Paměťové domény (znalostní položky); Kolekce (dokumenty, úseky); Znalostní graf (tvrzení)
edges: Konverzace -> Paměťové domény: návrhy ke schválení; Admini a kurátoři -> Paměťové domény: přidat, schválit, Required; Nahrané soubory -> Kolekce: nahrání; SharePoint -> Kolekce: procházení, převod, pseudonymizace; Kolekce -> Znalostní graf: tvrzení s doslovnými citacemi
caption: Znalosti se na vstupu kontrolují nebo se u nich prověřují oprávnění. Pseudonymizace ze SharePointu je volitelná.
```

```diagram
title: Kam firemní znalosti jdou
kind: layers
nodes: Paměťové domény (znalostní položky); Zápisníky agentů a osobní poznámky; Kolekce (dokumenty, úseky); Znalostní graf (tvrzení); Začátek sezení; Hledání na vyžádání; Webový chat / Claude Code / agenti / MCP klienti
edges: Paměťové domény -> Začátek sezení: povinné a schválené položky; Zápisníky agentů a osobní poznámky -> Začátek sezení: aktivní poznámky; Kolekce -> Hledání na vyžádání: hybridní hledání; Znalostní graf -> Hledání na vyžádání: fakta s důkazy; Začátek sezení -> Webový chat / Claude Code / agenti / MCP klienti: kontext; Hledání na vyžádání -> Webový chat / Claude Code / agenti / MCP klienti: volání nástrojů
caption: Na výstupu se znalosti filtrují pro každého volajícího zvlášť.
```

**Dvě úložiště paměti.** *Firemní paměť* drží znalostní položky organizace, seskupené do domén a přidělené skupinám jako Automatic (doména se vždy dostane do pracovních prostorů a agentů skupiny) nebo Optional (člověk si ji přidá sám). Nezávisle na tom admin označuje jednotlivé položky jako **Required** (povinné), což je slovo z první části stránky. Na začátku sezení dostane pracovní prostor agenta povinné položky a další schválené položky podle nastavení instance; v Claude Code je `agnes pull` zapíše jako pravidla, která se načtou se sezením. Když se osobní poznámka a firemní znalost rozcházejí v obchodním pravidle, platí firemní znalost. *Zápisníky* drží poznámky jednoho agenta a jeho člověka; osobní paměť chatu je zápisník výchozího agenta daného člověka (přepínač `chat_user_memory`, ve výchozím stavu vypnutý, jen Postgres).

**Dvě generace firemní paměti.** Současná cesta sbírá z konverzací kandidátní položky (opravy v přepisech, sběr ze souboru `CLAUDE.local.md`, memory mining) a admin je posuzuje. Přestavěná firemní paměť je za přepínačem `corporate_memory_v2` (ve výchozím stavu vypnutý, jen Postgres, vyžaduje `session_analysis`). Její první etapa M2a je hotová: analýza sezení zaznamenává *memory signals* (paměťové signály, tedy chvíle, kdy lidé něco učí, opravují nebo jim něco chybí, vždy s doslovnou citací), schválené položky mají úplnou historii revizí a návrhy procházejí jednou frontou pro adminy a kurátory domén. Hotové není: M2b, agent, který ze signálů připravuje návrhy; M3, doručování nových položek agentům a do `knowledge_search`; M4, kontroly paměti. Dokud je `corporate_memory_v2` zapnutý, dřívější cesty sběru včetně memory miningu neběží.

**Memory mining podrobně.** Souhlas dává každý sám (`/me/memory-mining`, vypnuto, dokud se nepřihlásí). Nic neběží podle plánu: admin stiskne **Run memory mining** na stránce moderace návrhů (`POST /api/admin/memory-mining/run`). Běh přeskočí lidi, kteří už mají návrh ve frontě, zahodí kandidáta, který vypadá jako osobní údaj, a zbytek založí jako návrhy pro firemní paměť ke schválení. Samotné vytěžování je zatím zástupné (jeden návrh „Session insights“ na každého přihlášeného). Se zapnutým `corporate_memory_v2` vrátí běh nula kandidátů.

**Dokumenty** se dělí na úseky, ve kterých se hledá kombinací klíčových slov a sémantického skóre; bez komponenty pro embeddingy odpověď uvádí `"retrieval": "lexical_only"`. Každé hledání projde jen kolekce, které volající smí číst, a prázdný výsledek říká, kolik kolekcí prohledalo, takže „nemám přístup“ a „nic neodpovídá“ jdou rozlišit.

**Znalostní graf** (přepínač `graph`, jen Postgres) plní vytěžování tvrzení: model čte dokument podle ontologie a vrací tvrzení s citacemi. Tvrzení se uloží, jen pokud se citace v dokumentu najde doslova. Fakta se počítají pro každého volajícího z tvrzení, která smí číst. U dokumentů ze SharePointu tuto fázi řídí `extraction_facts`, ve výchozím stavu vypnutý, protože za každý dokument platí tokeny modelu.

**SharePoint** (přepínač `sharepoint`) prochází změny přes Microsoft Graph, převádí na text, volitelně pseudonymizuje po složkách, ukládá do kolekcí a volitelně vytěžuje tvrzení. Přeindexování složky na vyžádání se odmítne s `ANONYMIZED_SCOPE`, pokud jsou všechny zdroje kolekce pseudonymizované, a chybou oprávnění, pokud volající nesmí číst všechny kolekce, do kterých složka přispívá.

## Jak na tom stavět {#build}

### Úplný příklad: hledání v jedné kolekci

**Předpoklady:** osobní přístupový token vytvořený na `/me/profile` (**Personal Authentication Tokens**) a uložený do `AGNES_TOKEN` a id kolekce, kterou smíte číst (`agnes collections list`).

```bash
curl -H "Authorization: Bearer $AGNES_TOKEN" \
  "https://<your-agnes>/api/collections/search?q=termination%20clause&k=5&corpus_id=<collection-id>"
```

**Očekávaný výsledek:** `{"results": [...], "retrieval": "hybrid"}`. Každý výsledek nese `corpus_id`, `file_id`, `filename`, nalezený `text` a `score`. Totéž z CLI: `agnes collections search "termination clause" --collection <collection-id>`.

**Typické chyby:**
- `{"results": [], "searched_collections": 0, "hint": "..."}`: kolekci s tímto id číst nesmíte. Požádejte o přidělení, nebo `corpus_id` vynechte.
- `422` s `"error": "search_query_too_broad"`: dotaz neobsahuje použitelné slovo, nebo hledání narazilo na limit kandidátů. Přidejte konkrétnější výraz nebo zužte hledání na jednu kolekci.

### Přehled

**REST:** `GET /api/knowledge/search?q=&k=` (dokumenty, znalosti, definice, glosář a tabulky jedním voláním), `GET /api/memory/domains`, `POST /api/graph/search`, `GET /api/graph/{subject_id}/claims`, `GET /api/memory/proposals?status=` a `PATCH /api/memory/proposals/{proposal_id}` (přestavěná paměť; admin nebo kurátor), `GET /api/v1/agents/{agent_id}/memories` (zápisník agenta, jen vlastník).

**CLI:**

```bash
agnes search "refund booking"
agnes collections upload <collection-id> ./policy.pdf
agnes collections reindex-folder <collection> "Projects/Aurora" --wait
agnes graph search engagement aurora
agnes graph claims <subject-id>
agnes agent memory list <agent-slug>
agnes admin memory proposals list
agnes admin memory signals list
```

**MCP nástroje:** `knowledge_search`, `collections_list`, `collections_search`, `collection_get`, `collection_file_read`, `collection_folder_reindex`, `graph_search`, `graph_neighbors`, `graph_edges`, `graph_claims`, `graph_type_map`, `graph_facets`, `glossary_search`.

## Jak to rozšířit {#extend}

- **Vlastní zdroj tvrzení.** Externí zpracování posílá tvrzení, každé s dokumentem a doslovnou citací, na `POST /api/graph/ingest` (token plánovače nebo admin). Tvrzení, jehož citace v dokumentu není, se odmítne; tvrzení k dokumentu, který ještě není připravený, se odloží.
- **Vlastní ontologie.** Typy a vztahy grafu se nastavují pro každou instanci; skill `ontology-building` v repozitáři pomáhá ontologii navrhnout a vyzkoušet na vzorku.
- **Další zdroje dokumentů.** Jiné systémy mohou plnit kolekci pro nahrávání přes `POST /api/collections` a `POST /api/collections/{collection_id}/files`. Kolekce plněná ze SharePointu nahrávání nepřijímá.
- **Znalosti v agentech.** Rozsah agenta může vyjmenovat paměťové domény a kolekce, které smí používat.

## Co chystáme {#next}

Navrženo, zatím není k dispozici:

- **Další etapy přestavěné firemní paměti:** agent, který seskupí signály a připraví návrhy (M2b), doručování schválených položek agentům a do `knowledge_search` (M3) a automatické kontroly paměti (M4), jediná cesta, jak by se mohlo uplatnit automatické schvalování. Do té doby každý návrh čeká na člověka.
- **Měření paměti:** veřejné benchmarky dlouhodobé paměti spouštěné proti Agnes, nejdřív nad osobní pamětí chatu, aby šla každá změna paměti změřit. Návrh čeká na posouzení.

## Kde se dozvědět víc {#more}

- Uživatelská dokumentace: *Knowledge and memory* (`/documentation/corporate-memory`), *What the chat remembers about you* (`/documentation/chat-memory`), *Privacy and your data* (`/documentation/privacy-and-your-data`), *Finding and adding data* (`/documentation/finding-data`).
- Související stránky: [Ptejte se Agnes](p01-ask-agnes), [Firemní data a přístup](p02-trusted-data), [Metriky a byznysové definice](p03-trusted-numbers), [Agenti, kteří pracují za vás](p05-agents), [Řízení, soukromí a náklady](p10-governance), [Technický průvodce](t-technical-deep-dive).
