# Metriky a byznysové definice

**V Agnes:** Definitions

Firma jednou zapíše, co znamená „tržba", „churn" nebo „aktivní zákazník", a agenti mají pokyn se toho držet.

> **Stav:** Dostupné

## Proč na tom záleží {#why}

Požádejte tři lidi o výpočet měsíčních opakovaných tržeb a můžete dostat tři
různá čísla: jeden vynechá zkušební verze, druhý započítá refundace, třetí
použije jiné datum. AI asistent, který vidí jen názvy tabulek a sloupců,
napíše věrohodný výpočet z hlavy a ten se od dohodnutého těžko rozezná.

Agnes uchovává **dohodnuté definice**: metriky a byznysové pojmy, na kterých
se firma shodla, včetně výpočtu, výhrad a slov, která pro ně lidé používají.
Když definice existuje, každý agent má pokyn ji před napsáním dotazu
vyhledat a použít, a Agnes upozorní, když se zdá, že dotaz porušuje
zapsané pravidlo. Jde o vodítka a upozornění, ne o zámek: jiné číslo je
méně pravděpodobné a snáz se odhalí, ale žádný dotaz se nezastaví.

**Konkrétní příklad.** Finanční tým zapíše čisté tržby jako „bez zrušených a
vrácených objednávek". Produktová manažerka se v chatu zeptá na čisté tržby
podle regionů za Q2. Agent si přečte definici, vyloučení uplatní a metriku
uvede v řádku **Sources** (zdroje). Analytička, která se zeptá z Claude Code
na svém notebooku, dostane odkaz na stejnou definici. Když někomu číslo
nesedí, požádá agenta, ať ho nahlásí, a hlášení skončí ve frontě, kterou
prochází administrátor.

## Co můžete dělat {#can-do}

**Najít kteroukoli dohodnutou definici** · Dostupné — Stránka
**Definitions** (definice) ukazuje sémantické modely (strukturované popisy
vašich dat), všechny metriky a všechny pojmy ze slovníku, které smíte
vidět, a umí hledat ve všech třech.

**Přečíst si metriku celou** · Dostupné — U metriky vidíte, co měří, z
jakých tabulek vychází, podle čeho ji lze rozpadnout, jak jí lidé ještě
říkají, jak se počítá a jaké má výhrady.

**Mluvit stejnými slovy jako ostatní** · Dostupné — Pojem ve slovníku
(*glossary*) dává byznysovému slovu krátký dohodnutý význam. Když ho vaše
otázka obsahuje, agent má pokyn si ho nejdřív vyhledat.

**Odpovědi, které se drží definic** · Dostupné — Agent sám hledá
definice a měl by vám říct, když se od nějaké odchýlí, protože jste chtěli
vlastní variantu.

**Upozornění, když dotaz poruší zapsané pravidlo** · Dostupné — Když
definice obsahuje pravidlo (třeba „čisté tržby musí vynechat zrušené
objednávky") a dotaz ho podle všeho nesplní, výsledek přijde s
upozorněním. Kontrola porovnává text, nejde o úplný rozbor SQL, a dotaz
nikdy nezablokuje.
**Předpoklady:** sémantický model, který taková pravidla obsahuje.

**Vidět, o co se odpověď opírá** · Zapíná admin — Ve webovém chatu
ukazuje odpověď s čísly řádek **Sources** s tabulkami, metrikami, pojmy a
dokumenty, které odpověď *uvedla*. Zdroj, na kterém nic z odpovědi
skutečně neběželo, je označený jako neověřený, a **none declared**
znamená, že odpověď k číslům žádný zdroj neuvedla. Pomáhá při kontrole,
není to úplný záznam všeho, co agent dělal.
**Předpoklady:** webový chat, který zapíná administrátor.

**Nahlásit číslo, které nesedí** · Dostupné — Požádejte agenta, ať ho
nahlásí, nebo hlášení podejte z příkazové řádky. Obsahuje vaši otázku, SQL
a použitou metriku. Agent může sám nabídnout nahlášení odpovědi, kterou
nedokázal plně podložit, ale vždy se nejdřív zeptá.
**Předpoklady:** stav aplikace v Postgresu.

**Navrhnout novou definici** · Dostupné — Když se v konverzaci na definici
shodnete, agent nabídne, že ji odešle. Návrh administrátora platí hned,
návrhy ostatních jdou administrátorovi ke schválení.

**Převzít definice tam, kde už jsou** · Dostupné — Administrátor připojí
Keboola (metriky a slovník), Databricks (metric views v Unity Catalog),
Snowflake (semantic views), git repozitář nebo přímé nahrání a Agnes je
podle plánu udržuje v souladu.

**Vědět, jestli jsou definice úplné** · Dostupné — Administrátoři vidí,
které datové zdroje definice mají a která synchronizace selhala.

## Jak to vypadá {#looks}

```screenshot
path: /semantic-layer?tab=all_metrics
state: záložka All metrics s 10+ metrikami aspoň ze dvou kategorií (stačí startovní sada), jedna metrika rozbalená s popisem, SQL a Notes
crop: lišta záložek a oblast seznamu, bez levé lišty
caption: Všechny dohodnuté metriky v jednom seznamu, výpočet i výhrady na jedno kliknutí.
```

```screenshot
path: /chat
state: hotová odpověď na „What was MRR last quarter?" s rozbaleným řádkem Sources (metrika a tabulka) a řádkem Assumptions
crop: jen karta odpovědi
caption: Pod každou odpovědí je řádek Sources s tím, o co se odpověď opírá, případně „none declared“, a předpoklady, se kterými počítala. Než číslo pošlete dál, víte, nakolik mu věřit.
```

```screenshot
path: /admin/semantic-layer
state: záložka Health s aspoň jedním zdrojem a stavem jeho poslední synchronizace
crop: hlavní panel bez administrátorského menu
caption: Administrátoři vidí, které zdroje se synchronizovaly, které nic nenačetly a která hlášení čekají.
```

**Krok za krokem.** V **Definitions** → **All metrics** vyhledejte
„retention" a přečtěte si **Notes** (poznámky). Pak se zeptejte jménem:
„Jaká byla čistá retence tržeb v Q2 2026 podle naší registrované
definice?" V odpovědi otevřete **Sources** a ověřte, že byla použita.
Pokud číslo pořád nesedí, napište „Nahlas to prosím jako problém
sémantické vrstvy".

## Kdo to řídí {#controls}

- **Každý přihlášený** čte definice, ke kterým má přístup, ptá se s nimi,
  hlásí chybné odpovědi a navrhuje definice.
- **Co vidíte, se řídí vaším přístupem k datům.** Sémantický model vidíte,
  když některá z vašich skupin dostala datový balíček, ke kterému je model
  připojený, nebo přímo model. Viz
  [Firemní data a přístup](p02-trusted-data).
- **Administrátoři** připojují zdroje definic, schvalují návrhy, připojují
  modely k datovým balíčkům a pracují s frontami pokrytí, stavu a hlášení.
  Ztlumené upozornění vždy zaznamená kdo, kdy a proč.
- **Převzaté definice se upravují u zdroje.** Model z Keboola, Databricks,
  Snowflake nebo gitu nejde upravit v Agnes, protože další synchronizace by
  změnu přepsala; Agnes řekne, kde ji udělat.
- **Žádný přepínač.** Definice jsou zapnuté na každé instanci. Řádek
  **Sources** potřebuje webový chat; fronta hlášení, štítky pokrytí a
  ztlumení potřebují stav aplikace v Postgresu.

---

*Níže: pro vývojáře*

## Jak to funguje {#how}

```diagram
title: Odkud se definice berou
kind: layers
nodes: Metriky a slovník z Keboola; Metric views z Databricks; Semantic views ze Snowflake; Git repozitář nebo nahrání; Adaptéry; Ossie dokument (uložený celý); Metriky, slovník a poznámky ke sloupcům (projekce)
edges: Metriky a slovník z Keboola -> Adaptéry: připojení; Metric views z Databricks -> Adaptéry: připojení; Semantic views ze Snowflake -> Adaptéry: připojení; Git repozitář nebo nahrání -> Adaptéry: git / nahrání; Adaptéry -> Ossie dokument (uložený celý): validace + uložení; Ossie dokument (uložený celý) -> Metriky, slovník a poznámky ke sloupcům (projekce): projekce
caption: Všechny zdroje se stanou jedním uloženým dokumentem; agenti čtou jeho projekce.
```

```diagram
title: Jak je agent používá
kind: layers
nodes: Ossie dokument (uložený celý); Instrukce agenta; Metriky, slovník a poznámky ke sloupcům (projekce); Agent; POST /api/query; Sémantický validátor (poradní); Odpověď se zdroji
edges: Ossie dokument (uložený celý) -> Instrukce agenta: jeden řádek na model; Instrukce agenta -> Agent: před výpočtem vyhledat; Metriky, slovník a poznámky ke sloupcům (projekce) -> Agent: metrics_list, metric_get, glossary_search; Agent -> POST /api/query: SQL; POST /api/query -> Sémantický validátor (poradní): po provedení; Sémantický validátor (poradní) -> Agent: upozornění semantic_validation; Agent -> Odpověď se zdroji: uvedené metriky a tabulky
caption: Dotazovací cesta přidá poradní upozornění do odpovědi 200 až po provedení dotazu; dotaz nikdy nezastaví.
```

**Sémantický model** (datasety, sloupce, vztahy, metriky a instrukce pro AI)
se ukládá celý jako dokument
[Apache Ossie](https://ossie.apache.org/), ověřený proti zafixovanému
schématu. Seznam metrik, slovník a popisy sloupců jsou **projekce** tohoto
dokumentu a dají se z něj kdykoli znovu vytvořit. Záznam metriky nese typ,
jednotku a **zrnitost** (*grain*, úroveň výpočtu, třeba za zákazníka a
měsíc), tabulky a dimenze, synonyma, SQL, připravené varianty a poznámky.

Zdroje přicházejí třemi cestami (git, nahrání, existující připojení k
datovému zdroji), každý přes **adaptér**, jehož jediným úkolem je „vrátit
dokumenty Ossie jako text". Každý promítnutý řádek nese svůj zdroj a
synchronizace maže jen řádky vlastního zdroje, takže si dva zdroje nikdy
nesmažou definice navzájem. Synchronizace, která se ke zdroji nedostane,
viditelně selže a nic nenačte. Všechny zdroje se obnovují podle jednoho
plánu (výchozí interval šest hodin).

Každá relace agenta dostane jednořádkové shrnutí každého modelu, který smí
číst, a stálé pravidlo: před výpočtem byznysové metriky si přečti její
registrovanou definici a uprav její SQL. Platí to pro webový chat,
pojmenované agenty, Slack, agentní API i pracovní prostor Claude Code u
analytika. Je to pokyn, takže se od něj agent může odchýlit.

Byznysové pravidlo lze do dokumentu zapsat jako **omezení** (*constraint*).
Validátor ho kontroluje porovnáním textu, ne rozborem SQL; staticky
kontrolovatelný je dnes druh `required_filter`. U `POST /api/query` kontrola
proběhne **až po** provedení dotazu: když se zdá, že je porušené omezení
se závažností error, nebo použitá metrika nemá výraz pro engine, který
dotaz spustil (třeba metrika jen pro Databricks), odpověď `200` nese objekt
`semantic_validation` s polem `warnings`. Nikdy neblokuje, nemění stavový
kód a nemění žádný řádek. Pro kontrolu před spuštěním zavolejte validátor
přímo.

### Příklad: ověření dotazu proti definicím

**Předpoklady:** přihlášené Agnes CLI (pro REST osobní přístupový token) a
aspoň jeden platný sémantický model, který smíte číst.

```bash
agnes semantic-model validate-query \
    "SELECT region, SUM(amount) FROM orders GROUP BY 1"
```

Totéž přes REST:

```bash
curl -X POST https://<your-agnes>/api/semantic-models/validate-query \
  -H "Authorization: Bearer $PAT" -H "Content-Type: application/json" \
  -d '{"sql": "SELECT region, SUM(amount) FROM orders GROUP BY 1"}'
```

**Očekávaný výsledek:** CLI vypíše `VALID` nebo `INVALID` se shrnutím,
poznámku, že detekce je porovnání textu, a případná porušení ve tvaru
`[severity] name: reason`. JSON obsahuje `available: true`, `valid`,
`used_datasets`, `used_metrics`, `violations`, `post_execution_checks`
(pravidla, která lze posoudit až na výsledku), `locally_executable` a
`summary`.

**Typická chyba:** nemáte přístup k žádnému modelu. Odpověď je
`{"available": false, "error": "no_semantic_model", ...}` a CLI vypíše
„No semantic model is available to validate against." Požádejte
administrátora, ať model naimportuje nebo ho připojí k datovému balíčku,
který máte přidělený.

## Jak na tom stavět {#build}

CLI (kterýkoli přihlášený uživatel):

```bash
agnes catalog --metrics                      # registrované metriky a kategorie
agnes catalog --metrics --show revenue/mrr   # SQL, pravidla a poznámky jedné metriky
agnes glossary search "active customer"      # co tu znamená byznysový pojem
agnes search "retention"                     # metriky, slovník, tabulky a dokumenty najednou

agnes semantic-model search revenue          # modely, které smíte číst
agnes semantic-model export <slug> -o model.yaml
agnes semantic-model validate model.yaml     # kontrola dokumentu offline, bez serveru
agnes semantic-model apply model.yaml        # admin: hned platí; ostatní: ke schválení
agnes semantic-model feedback submit "What was churn in March?" \
    --metric revenue/churn_rate --comment "Counts paused accounts as churned"
```

REST (osobní přístupový token jako `Authorization: Bearer`):

```bash
curl https://<your-agnes>/api/metrics -H "Authorization: Bearer $PAT"
curl "https://<your-agnes>/api/glossary/search?q=active%20customer" -H "Authorization: Bearer $PAT"
curl https://<your-agnes>/api/semantic-models/<slug>.yaml -H "Authorization: Bearer $PAT"
```

Dále: `POST /api/semantic-feedback`.

MCP nástroje: `metrics_list`, `metric_get`, `glossary_search`,
`get_semantic_context`, `semantic_model_search`, `semantic_model_get`,
`validate_semantic_query`, `apply_semantic_model`, `flag_semantic_issue`.

CLI pro administrátory:

```bash
agnes admin metrics import docs/metrics/ --dry-run   # startovní sada ukázkových metrik
agnes admin semantic source add --kind git --name "Finance models" \
    --repo-url https://example.com/semantics.git --ref main --glob 'semantic/**/*.yaml'
agnes admin semantic source sync <source-id>
agnes admin semantic coverage
agnes admin semantic health
agnes admin semantic feedback list --status open
```

## Jak to rozšířit {#extend}

- **Nový formát zdroje definic**: napište adaptér s jedinou metodou
  `extract(config) -> list[str]`, která vrací dokumenty Ossie, a
  zaregistrujte ho v `src/semantic/adapters/__init__.py`. Validace,
  ukládání i promazávání jsou společné.
- **Definice jako kód**: držte dokumenty Ossie v git repozitáři a
  zaregistrujte ho jako zdroj; změny pak schvalujete jako pull requesty ve
  vlastním repozitáři.
- **Pravidla, na která agenti dostanou upozornění**: přidejte do dokumentu
  omezení `required_filter`; dotaz, který je vynechá, se vrátí s
  upozorněním.
- **Tvorba s pomocí agenta**: skill `semantic-layer-building` provede
  agenta modelováním datasetů, metrik, vztahů a slovníku pro zdroj, který
  vlastní sémantickou vrstvu nemá (například Jira).

## Co chystáme {#next}

Zatím není k dispozici, existuje jen návrh:

- **Opravy ze zjištění.** Návrh počítá s tím, že poznatky, na které agenti
  narazí u konkrétních tabulek a sloupců (zavádějící název sloupce,
  zástupná hodnota), se stanou ověřenými návrhy úprav: Agnes tvrzení nejdřív
  ověří na datech, teprve pak ho někdo posoudí, a schválenou opravu uloží
  jako poznámku, kterou synchronizace ze zdroje nepřepíše.

## Kde se dozvědět víc {#more}

- Uživatelská příručka: [Metrics, definitions and the glossary](/documentation/metrics-and-definitions)
- Uživatelská příručka: [Finding and adding data](/documentation/finding-data)
- Související stránky: [Firemní data a přístup](p02-trusted-data),
  [Ptejte se Agnes](p01-ask-agnes),
  [Firemní znalosti](p04-company-knowledge),
  [Agenti, kteří pracují za vás](p05-agents),
  [Připojte své nástroje](p09-your-tools),
  [Technický průvodce](t-technical-deep-dive)
