# Agenti, kteří umí platit

**V Agnes:** Wallet a sekce **Spending** u agenta na stránce Agents

Dejte agentovi malý rozpočet na jeden konkrétní úkol a on si sám koupí placená data nebo službu, které k jeho dokončení potřebuje, přičemž finanční oddělení vidí každý nákup a může útratu kdykoli zastavit.

> **Stav:** Experimentální

**Předpoklady:** admin, který peněženku zapnul a nastavil, osobní limit útraty od finančního oddělení a data aplikace v Postgresu

**Experimentální funkce, skutečné peníze jen na vlastní rozhodnutí.** Nová
peněženka začíná v testovací síti s testovacími penězi, které nemají žádnou
hodnotu. Přechod na skutečné peníze je vědomý krok admina a víc, než v
peněžence leží, se ztratit nedá.

## Proč na tom záleží {#why}

Úkol se občas zasekne na drobném nákupu: placená datová sada, jedno spuštění
scraperu, report placený za každý dotaz. Někdo musí najít kartu, zaregistrovat
se, někam uložit klíč a pak finančnímu oddělení vysvětlovat platbu.

S peněženkou pro agenty (Agent Wallet) dáte agentovi **ohraničený úkol**: co
koupit, proč, kolik celkem, kolik nejvýš za jeden nákup a do kdy. V těchto
mezích agent platí sám, i když běží bez dozoru; mimo ně neutratí nic. Peníze
jdou z jedné firemní peněženky, kterou finanční oddělení dobíjí a hlídá.

**Příklad.** Analytička potřebuje hodinová data o počasí pro dashboard
povodňových rizik a poskytovatel je účtuje za každý dotaz. Dá svému agentovi
pověření k útratě (Spending Mandate): „5 $ na 7 dní, nejvýš 1 $ za nákup:
kup hodinová data o počasí pro Prahu od weather.example pro dashboard
povodňových rizik“. Agent si zjistí cenu, nakoupí a data použije. Finanční
oddělení vidí, kdo nákup zaplatil, který agent ho provedl a proč.

## Co můžete dělat {#can-do}

**Dát agentovi rozpočet na jeden úkol** · Experimentální — **Spending
Mandate** (pověření k útratě) tvoří částka, úkol, platnost a volitelný strop
na jeden nákup; může se i každý měsíc obnovovat. Nastavíte ho v sekci
**Spending** u agenta, z terminálu nebo pro jediný běh. Pověření samo je
schválením.

**Zůstat ve svém limitu** · Experimentální — Finanční oddělení dá každému
**Spending Allowance**, denní a měsíční strop útraty. Agenty můžete
financovat jen do jeho výše. Každý nákup se musí vejít do pověření, do vašeho
limitu i do firemního stropu na jeden nákup; platí ten nejpřísnější.

**Nejdřív cena, pak nákup** · Experimentální — Agent si může zjistit cenu,
aniž by platil. Když nakupuje, uvede, kolik nejvýš výsledek stojí za to, k
čemu ho potřebuje a co čeká, že dostane. Než se cokoli zaplatí, kontrola
pomocí AI porovná nákup s úkolem v pověření a nesoulad odmítne; ve výchozím
stavu je zapnutá.

**Najít placené služby** · Experimentální — Prohledáte veřejný katalog
služeb, které peněženka umí zaplatit, od nejlevnější; zápis v katalogu
neznamená doporučení.

**Vidět, co jste koupili** · Experimentální — Zeptejte se chatu „co jsem
koupil?“ nebo otevřete historii nákupů. U každého nákupu vidíte stav platby
a zvlášť to, co prodejce dodal; zaplacený nákup, který nepřinesl nic
užitečného, se nikdy neukáže jako úspěch.

**Rozpočty u sdílených agentů** · Experimentální — Kdo používá agenta, kterého
s ním někdo sdílí, si k němu může založit vlastní rozpočet. Vlastník také
může vybraným lidem nebo skupinám dovolit čerpat ze svého stálého rozpočtu;
vlastní rozpočet člověka má vždy přednost.

**Koupit sdílený předplacený přístup** · Experimentální — **Purchased
Access** umožní agentovi koupit předplacený přístup ke službě (první je Apify,
platforma pro stahování dat z webu) a na 14 dní ho sdílet s kolegy. Klíč
zůstává na serveru a nevidí ho nikdo, ani agent. Funguje jen tehdy, když
peněženka pracuje se skutečnými penězi; peněženka v testovací síti ho
odmítne.

**Pracoviště pro finance** · Experimentální — Stránka **Wallet** ukazuje
zůstatek, čekající a vypořádané nákupy a to, co vyžaduje pozornost, včetně
exportů, limitů, pověření a prodejců.

**Zastavit útratu jedním kliknutím** · Experimentální — Zmrazíte člověka,
zrušíte pověření, zablokujete prodejce, zmrazíte celou peněženku nebo
odeberete zakoupený přístup. U každého zásahu vidíte, co zastaví a co už je
na cestě.

**Finanční agent jen pro čtení** · Experimentální — Agent člena finančního
oddělení umí peněženku shrnout a navrhnout zmrazení; provést ho může jen
člověk.

## Jak to vypadá {#looks}

```screenshot
path: /wallet
state: peněženka v testovací síti se zůstatkem, jedna položka v Needs action (nízký zůstatek), nedávná aktivita s novým prodejcem, graf útraty za dva týdny
crop: záhlaví s odznakem sítě a typu peněz plus tělo přehledu, bez bočního panelu
caption: Přehled pro finance: skutečné, nebo testovací peníze, co vyžaduje pozornost a útrata v čase.
```

```screenshot
path: /agents (builder, sekce Spending u jednoho agenta)
state: aktivní Spending Mandate na 5 $ s úkolem, stropem na nákup a platností; jedna skupina v části "Others who may spend from this budget"
crop: jen sekce Spending
caption: Člověk dá agentovi rozpočet a úkol v sekci Spending.
```

```screenshot
path: /wallet/purchases/{purchase_id}
state: jeden vypořádaný nákup s plátcem, agentem, úkolem z pověření, uvedeným účelem a očekávaným výsledkem, časovou osou
crop: tělo detailu nákupu
caption: Jeden nákup od toho, kdo ho zaplatil, až po jeho vypořádání.
```

```screenshot
path: /wallet/allowances
state: čtyři lidé s denními a měsíčními stropy, jeden blízko měsíčního stropu, jeden zmrazený
crop: tabulka limitů
caption: Finance nastavuje každému stropy a vidí, kdo je k nim nejblíž.
```

**Postup.** S limitem od finančního oddělení otevřete svého agenta na stránce
**Agents**, v sekci **Spending** založte pověření a požádejte ho o data.
Agent zjistí cenu, nakoupí a výsledek použije; finance nákup uvidí na
stránce **Wallet**.

## Kdo to řídí {#controls}

Každé rozhodnutí o útratě patří člověku. Agent, token agenta ani připojený
AI nástroj nikdy nenastaví limit, strop ani pověření a nezvýší si vlastní
rozpočet.

| Kdo | Co může |
|---|---|
| **Admin** | Peněženku zapíná, nastavuje a volí testovací, nebo skutečné peníze; může vše, co finance |
| **Grant Agent Wallet** (správci financí) | Limity, blokace prodejců, zmrazení, zrušení kteréhokoli pověření, upozornění |
| **Grant Agent Wallet investigator** | Čtení, export a vyřizování upozornění; žádné zásahy do útraty |
| **Grant Finance Reader** | Jen čtení a export |
| **Člověk s limitem útraty** | Zakládá, upravuje a ruší vlastní pověření; sdílí stálý rozpočet pro svého agenta |
| **Agent** | Utrácí v rámci pověření, nic víc |

- **Vypnutí zastaví jen novou útratu.** Přehledy pro finance, sesouhlasení
  a zmrazení fungují dál.
- **Riziko, o kterém je třeba vědět.** Kdo drží klíč k peněžence, může z ní
  převést všechno mimo Agnes; limity a zmrazení omezují jen to, co agenti
  dělají přes Agnes. V peněžence držte jen tolik, kolik jste ochotni ztratit.
- **Založit pověření** jde jen po interaktivním přihlášení nebo s vlastním
  tokenem s plným rozsahem; běžné přihlášení z terminálu a tokeny agentů
  server odmítne.

---

*Níže: pro vývojáře*

## Jak to funguje {#how}

```diagram
title: Nákup přes prostředníka
kind: sequence
nodes: Agent (sandbox); Peněženková služba Agnes; Prodejce (služba x402); Blockchain (Base, USDC)
edges: Agent (sandbox) -> Peněženková služba Agnes: wallet_paid_fetch(url, max_amount_usd, purpose, expect, idempotency key); Peněženková služba Agnes -> Prodejce (služba x402): požadavek bez platby; Prodejce (služba x402) -> Peněženková služba Agnes: 402 + cena, příjemce, síť; Peněženková služba Agnes -> Peněženková služba Agnes: manifest, kontrola záměru, rezervace proti pověření, limitu, prodejci a stropům instance; Peněženková služba Agnes -> Prodejce (služba x402): stejný požadavek + podepsané platební oprávnění; Prodejce (služba x402) -> Agent (sandbox): odpověď (přes Agnes); Prodejce (služba x402) -> Blockchain (Base, USDC): vypořádání převodu; Blockchain (Base, USDC) -> Peněženková služba Agnes: sesouhlasení označí nákup jako vypořádaný
caption: Agent nikdy nedrží klíč, podpis ani přihlašovací údaje; požadavek posílá Agnes, která ověří všechny limity a podepíše platbu.
```

**Platební protokol.** Prodejci používají x402: webová služba odpoví
`402 Payment Required` s cenou, příjemcem a sítí a při opakovaném požadavku
přijme podepsané platební oprávnění v USDC (stablecoin navázaný na dolar).
Agnes platí v síti Base. Nová peněženka používá Base Sepolia (testovací USDC
bez hodnoty); Base mainnet (skutečné USDC) je výslovný krok admina.

**Přes prostředníka, ne z ruky do ruky.** Sandbox se k prodejci nedostane:
obyčejné HTTP na prodejce je zablokované. Agent zavolá nástroj peněženky;
server pošle požadavek, přečte podmínky z `402`, vybere ty, které umí
zaplatit, ověří příjemce proti manifestu prodejce, spustí kontrolu záměru,
v jedné transakci zarezervuje částku proti všem limitům, podepíše jedno
oprávnění a požadavek s ním zopakuje. Požadavky jdou jen na veřejné adresy
`https` a přesměrování se nesledují.

**Jedna peněženka, ohraničená ztráta.** Každá instance má jednu provozní
peněženku. Její klíč je zašifrovaný v trezoru serveru a slouží jen k podpisu
ověřených převodů USDC. Hlavní pokladna zůstává mimo Agnes; finance peněženku
dobíjí ručně, takže zůstatek určuje, kolik se dá nejvýš ztratit.

**Účetní kniha, která počítá s nejistotou.** Nákup prochází stavy *reserved*
→ *signed* → *settled* nebo *released*. Podepsaná platba se uzavře jen podle
toho, co blockchain definitivně potvrdí, a limity započítávají každý
rezervovaný nebo podepsaný nákup, který ještě není vyřízený. Sesouhlasení
porovnává knihu s blockchainem; nesoulad, který neumí vysvětlit, zastaví
nákupy, dokud ho člověk neprověří a neobnoví. Když je na blockchainu méně,
než kniha vykazuje, objeví se v Needs action upozornění Balance Shortfall.
Platební okno se řídí časovým limitem prodejce až do stropu instance
(`wallet.authorization_validity_seconds`, výchozí 900 sekund). Každý nákup
nese klíč idempotence a stejný požadavek se odmítne jako `duplicate_intent`,
dokud předchozí není vyřízený, takže opakovaný pokus nikdy nezaplatí dvakrát.

**Formálně ověřeno.** Platební protokol je namodelovaný v TLA+ a prověřený
stavovým testem souběhu proti skutečné službě a databázi: útrata nikdy
nepřekročí limit, proti kterému byla ověřena, prodejce dostane na jeden klíč
jedno oprávnění a po zmrazení se žádná podepsaná platba znovu neodešle. Model
našel skutečnou chybu (opětovné odeslání po zmrazení), která je opravená.

**Purchased Access jako propojení.** Předplacený přístup se kupuje přes
prověřený adaptér pro každou službu zvlášť; přihlašovací údaj jde do trezoru
a nástroje služby se objeví jako MCP zdroj, sdílený nejvýš v dosahu člověka,
který zaplatil.

**Poznámky k nastavení.**

| Položka | Hodnota |
|---|---|
| Přepínač `wallet` | Ve výchozím stavu vypnutý; admin, Server configuration; řídí jen novou útratu |
| Přepínač `wallet_intent_check` | Ve výchozím stavu zapnutý; admin, Server configuration |
| Backend | Jen app-state na Postgresu |
| Přístup k blockchainu | JSON-RPC endpoint pro zvolenou síť |
| Katalog služeb | Obnovuje se každou hodinu; `wallet.discovery_url` ho přesměruje jinam |

## Jak na tom stavět {#build}

### Kompletní příklad: dejte agentovi 5 $ na jeden úkol a zkontrolujte, co koupil

**Předpoklady.** Peněženka je zapnutá a nastavená, finanční oddělení vám
dalo Spending Allowance aspoň 5 $ a jste přihlášení interaktivně nebo
s vlastním tokenem s plným rozsahem (`agnes auth import-token`). Potřebujete
id agenta.

```bash
agnes wallet mandate create --agent <agent-id> --amount 5 \
  --task "Buy hourly weather data for Prague from weather.example for the flood-risk dashboard" \
  --expires-in-days 7 --cap 1
agnes chat <agent-slug>
#   > Get last week's hourly weather for Prague and chart the rainfall.
agnes wallet purchases --agent <agent-id>
```

**Očekávaný výsledek.** Pověření je v seznamu jako aktivní se zbývajícími
5 $. V chatu agent zjistí cenu, nakoupí v rámci stropu 1 $ a data použije.
`agnes wallet purchases` vypíše nákup s částkou, prodejcem, stavem platby
(`signed`, dokud ho blockchain nepotvrdí, pak `settled`) a tím, co prodejce
dodal. Finanční oddělení vidí stejný nákup na stránce **Wallet**.

**Běžná odmítnutí.** Odmítnutý nákup nic nezaplatí a uvede důvod:
`intent_rejected` (nákup neodpovídá úkolu v pověření), `over_purchase_cap`
nebo `mandate_exhausted` (limity pověření), `allowance_missing` nebo
`allowance_daily_exhausted` (váš limit útraty), `merchant_blocked`,
`wallet_frozen` nebo `duplicate_intent` (stejný požadavek už běží). Bez
vlastního rozpočtu přijde odpověď „No budget for your runs. Create your own
in Spending or ask the agent owner to share.“

### Přehled

CLI pro lidi:

```bash
agnes wallet mandate list
agnes wallet mandate update <mandate-id> --spender group:<group-id>
agnes wallet funding --agent <agent-id>
agnes wallet purchases --since 2026-10-01 --json
agnes wallet discover "weather" --max-usd 0.05
```

CLI pro desktopového agenta s vlastním tokenem agenta:

```bash
agnes wallet status
agnes wallet buy https://merchant.example/report --max-usd 0.25 \
  --purpose "needed for the churn analysis" --expect "a CSV of churn by month" --quote
```

Finance a admini: `agnes admin wallet overview`, `purchases --csv`,
`reconciliation`, `allowance set <email> --daily 2 --monthly 20`,
`merchant block <id> --reason ...`, `freeze --reason ...`, `unfreeze`,
`access list`, `access revoke <id> --reason ...`, `catalog status|refresh`.

Rozpočet pro jeden běh přes agentní API:

```bash
curl -sS -X POST https://<your-agnes>/api/v1/agents/<slug>/responses \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"input": "Get this week'\''s weather report for Prague",
       "mandate": {"amount_usd": "2", "task": "Buy one weekly weather report for Prague from weather.example", "per_purchase_cap_usd": "1"}}'
```

REST (vše pod `/api/v1/wallet`): `POST /mandates`, `GET /mandates`,
`PATCH` a `DELETE /mandates/{mandate_id}`, `GET /status`, `GET /funding`,
`POST /purchases`, `GET /my/purchases`, `POST /access`; pro finance:
`GET /overview`, `GET /finance/purchases`, `GET /finance/reconciliation`,
`POST /freeze`, `POST /unfreeze`, `PUT /allowances/{user_id}`,
`PATCH /merchants/{merchant_id}`.

MCP a nástroje uvnitř běhu: `wallet_status`, `wallet_paid_fetch`
(`paid_fetch` v nativním runneru), `wallet_discover`, `wallet_my_purchases`,
`wallet_funding`, `wallet_buy_access`, `wallet_access_share`; finanční
nástroje jen pro čtení, například `wallet_overview`, `wallet_purchases`,
`wallet_reconciliation` a `wallet_catalog_status`.

## Jak to rozšířit {#extend}

- **Staňte se prodejcem.** Zaplatit jde každou HTTP službu, která odpoví
  `402` s podmínkami x402 v USDC na síti Base. Zveřejněte manifest na
  `/.well-known/x402` (nebo `/agent.json`), který určí vašeho příjemce
  plateb a strop ceny; průvodce pro prodejce přesně popisuje, co peněženka
  očekává.
- **Platební agent pro ostatní agenty.** Dejte jednomu agentovi stálý
  rozpočet a nechte ostatní agenty, aby mu nákupy předávali přes `@delegate`.
  Delegovaný agent běží pod člověkem, který tah spustil, takže čerpá jeho
  rozpočet.
- **Finanční agent.** Postavte pro finanční skupinu agenta, který každý den
  projde peněženku a navrhne kroky.
- **Zdroj katalogu.** Admin může hodinovou obnovu katalogu nasměrovat na
  jiný katalog (`wallet.discovery_url`).

## Co chystáme {#next}

Navrženo nebo zapsáno jako navazující práce, **zatím není k dispozici**:

- Předplacený přístup i k jiným službám než Apify (každá potřebuje
  prověřený adaptér), dobíjení na místě a automatické obnovení (dnes se
  obnovení dělá ručně nákupem dalšího přístupu).
- Předání části pověření dílčímu běhu nebo jinému agentovi.
- Fyzické zboží.

## Kde se dozvědět víc {#more}

- Uživatelské příručky: `/documentation/agent-wallet`,
  `/documentation/purchased-access`, `/documentation/agent-wallet-merchants`
- [Agenti, kteří pracují za vás](p05-agents) — pověření patří k agentům; delegace
- [Řízení, soukromí a náklady](p10-governance) — granty a audit
- [Technický průvodce](t-technical-deep-dive)
