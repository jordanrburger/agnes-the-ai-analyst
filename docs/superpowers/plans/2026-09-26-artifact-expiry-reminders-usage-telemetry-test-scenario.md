# Akceptační test: připomínky expirace artefaktů a telemetrie využití

Ruční scénář pro product ownera na lokálním stacku. Ověřuje návrh
[`2026-09-26-artifact-expiry-reminders-usage-telemetry-design.md`](../specs/2026-09-26-artifact-expiry-reminders-usage-telemetry-design.md).
Automatická verze většiny kroků je v
`tests/e2e/artifacts/test_reminders_telemetry_e2e.py`.

- Hlavní aplikace: http://localhost:8010 (jste automaticky přihlášeni jako
  admin `dev@localhost`)
- Čtecí host artefaktů: https://hub.localhost (certifikát je self-signed,
  jednou ho v prohlížeči přijměte)
- Přijímač telemetrie a webhooků (OTLP sink): http://localhost:4318/received

## 0. Příprava

### 0.1 Spuštění stacku

V kořeni repozitáře:

```bash
export AGNES_E2E_ARTIFACTS=1
export F=tests/e2e/artifacts/docker-compose.yml

# čistý start (smaže i data z minula)
docker compose -f $F down -v
docker compose -f $F up -d --build

# demo data: uživatelé alice/bob/carol/dan a artefakty "Test 01" až "Test 16"
.venv/bin/python tests/e2e/artifacts/demo/seed.py
```

Stack mohl mezitím někdo resetovat (`down -v`, přestavba pro jiný test).
Pak v seznamu Artifacts chybí demo artefakty (*Test 01*–*Test 16*, návod
„Artifacts — user test guide“) i dříve publikované ukázky. Stačí znovu
spustit `seed.py` výše: je idempotentní, chybějící doplní a existující
nezduplikuje. Kontrola: http://localhost:8010/artifacts ukazuje *Test 10 —
Company knowledge (Final)*.

Stack obsahuje službu `otlp-sink`: malý přijímač, který uloží každý POST a
vrátí ho na http://localhost:4318/received. Agnes normálně posílá jen na
veřejnou `https` adresu. Testovací stack proto pro jediný host `otlp-sink`
tuto kontrolu obchází, a to jen v tomto stacku, ne v produkci. V aplikaci
proto zadávejte `https://otlp-sink:4318/...`.

### 0.2 Jak se dívat, co dorazilo

```bash
# vše, co sink přijal
curl -s http://localhost:4318/received | python3 -m json.tool

# jen přehled: cesta + název události + artefakt
curl -s http://localhost:4318/received | python3 -c '
import sys, json
for r in json.load(sys.stdin)["requests"]:
    b = r["body"]
    if r["path"].startswith("/v1/logs"):
        for rl in b["resourceLogs"]:
            for sl in rl["scopeLogs"]:
                for rec in sl["logRecords"]:
                    a = {x["key"]: list(x["value"].values())[0] for x in rec["attributes"]}
                    print(a.get("event.name"), a.get("agnes.artifact.id"), a.get("user.email", "-"))
    else:
        print(r["path"], b.get("kinds"))
'

# vyprázdnit sink před dalším krokem
curl -s -X DELETE http://localhost:4318/received
```

### 0.3 Ruční spuštění naplánovaných úloh

V produkci běží úlohy samy: odeslání telemetrie každou minutu, denní souhrn
v 00:15 UTC a připomínky každých 15 minut. Lokální stack nemá plánovač,
proto je spouštějte ručně:

```bash
# odeslat nahromaděné události telemetrie
docker compose -f $F exec -T app /opt/venv/bin/python -c \
  "from src.artifacts.usage_telemetry import flush; print(flush())"

# denní souhrn za včerejšek (UTC)
docker compose -f $F exec -T app /opt/venv/bin/python -c \
  "from src.artifacts.usage_telemetry import run_daily; print(run_daily())"

# připomínky expirace
docker compose -f $F exec -T app /opt/venv/bin/python -c \
  "from app.worker.kinds_artifact_expiry import run_expiry_reminders; print(run_expiry_reminders({}))"
```

Lokálně není nastavený e-mail (SMTP), Telegram/Slack ani chat pro agenty.
Chybějící kanál není chyba: Agnes ho přeskočí, nic nezaloguje a připomínku
nepovažuje za selhanou. Scénář proto u těchto kanálů ověřuje, komu by
připomínka šla (příjemci) a že záznam v `artifact_expiry_notices` nemá
chybu. Webhook ověříte celý.

---

## A. Nastavení připomínek

**A1. Výchozí hodnota 14 dní.** Otevřete http://localhost:8010, sekci
Artifacts a v ní artefakt *Test 10 — Company knowledge (Final)*. Rozbalte
panel **Lifecycle**.

- Očekáváno: vedle sebe jsou *Status* a *Valid until* (obě pole na stejné
  výšce), pod nimi *Remind before expiry (days)* a *Send to agent*. Pole
  s počtem dní je prázdné a šedě v něm stojí „Default (14)“; pod ním je
  nápověda „0 turns reminders off; leave blank for the instance default.“
  Pole *Send to agent* je prázdné s šedým „Agent slug (optional)“. Pod
  nimi je zaškrtávátko *Also remind editors* (vypnuté) a věta „Expiry
  marks the content as out of date; it does not remove access or stop live
  data.“

**A2. Změna.** Vyplňte 7 a klikněte na **Save**. Obnovte stránku.

- Očekáváno: pole ukazuje 7.

**A3. Vypnutí a návrat k výchozí hodnotě.** Zadejte 0 a uložte. Pak pole
vymažte a uložte znovu.

- Očekáváno: s hodnotou 0 jsou připomínky vypnuté (po obnovení pole
  ukazuje 0). Po vymazání je v poli opět šedé „Default (14)“. Hodnota mimo 0–365 (třeba 400) se neuloží a
  zobrazí se chyba.

**A4. Admin vynutí jednotnou lhůtu.** Otevřete
http://localhost:8010/admin/server-config a sekci **Artifacts: security check,
expiry reminders & usage telemetry**. Nastavte `expiry_reminders.default_days` = 10 a
`expiry_reminders.enforce` = true, pak uložte. Vraťte se k *Test 10* do
panelu Lifecycle.

- Očekáváno: pole s počtem dní je zašedlé (nejde upravit), šedě v něm
  stojí „Default (10)“ a nápověda pod ním zní „An admin enforces one
  reminder lead time for every artifact.“ *Also remind editors* a *Send to agent* jdou dál měnit.
- Kontrola přes API:
  `curl -s -X PATCH http://localhost:8010/api/artifacts/<id> -H 'content-type: application/json' -d '{"expiry_reminder_days": 3}'`
  vrátí `409` s `expiry_reminder_enforced`.
- Nakonec vraťte `enforce` = false a `default_days` = 14.
- Změna výchozí lhůty adminem nikdy nezahodí připomínku, která už čeká na
  odeslání (revize se nemění, náhradní připomínka by nevznikla). Zahodí ji
  jen změna data, vlastní lhůty artefaktu, odchod z Final, vypnutí
  připomínky (0) nebo — u *expiring* — už uplynulý termín.

---

## B. Doručení připomínek

Připravte si artefakt: v detailu *Test 10* (je ve stavu Final) nastavte v
Lifecycle **Valid until** na dnešek + 3 dny, *Remind before expiry* na 7 a
uložte.

**B1. Webhook s událostí Expiry.** V detailu otevřete sekci **Webhooks**,
zadejte URL `https://otlp-sink:4318/hook`, zaškrtněte jen **Expiry** a
uložte. Tajný klíč se ukáže jen jednou. Vyprázdněte sink a spusťte úlohu
připomínek (0.3).

- Očekáváno: výstup úlohy obsahuje `delivered: 1`. Do několika sekund
  přijde v sinku `POST /hook` s `"kinds": ["expiry.expiring"]`, s
  `expires_at` a `expiry_revision` a s hlavičkou `x-agnes-signature:
  sha256=…`.
- Spusťte úlohu znovu. Očekáváno: nic nového nepřijde, protože každá fáze
  se posílá jednou.
- Změňte **Valid until** na jiné datum (stále do 7 dní) a spusťte úlohu.
  Očekáváno: přijde nový `expiry.expiring` s vyšším `expiry_revision`.
- Nastavte **Valid until** na včerejšek a spusťte úlohu. Očekáváno: přijde
  `"kinds": ["expiry.expired"]`.
- Webhook, jehož doručení nakonec selže (sink ve chybovém režimu, všechny
  pokusy vyčerpané), se zapíše do záznamu připomínky: `last_error` v
  `artifact_expiry_notices` obsahuje `webhook`.
- Webhook, který už čeká ve frontě, se těsně před odesláním znovu ověří:
  když se mezitím změní datum, artefakt přestane být `final` nebo se
  připomínka vypne, doručení se zahodí (v logu workeru „is stale — dropped“)
  a do sinku nic nepřijde.

**B2. Připomínka i editorům.** V sekci *People & access* přidejte
`bob@example.com` jako **Editor**. V Lifecycle zaškrtněte *Also remind
editors*, změňte datum (tím vznikne nová připomínka) a spusťte úlohu.

- Očekáváno: výstup úlohy obsahuje `delivered: 1` a webhook přijde jako
  v B1. SMTP lokálně chybí, takže e-mail se vůbec nezkouší a ve výstupu ani
  v logu **není** žádná hláška o e-mailu. V produkci by vlastník i Bob
  dostali e-mail „“Test 10 …” expires on …“ s odkazem **Review expiry**
  (vede na panel Lifecycle).
- Záznam připomínky je bez chyby (`last_error` je prázdné):
  `docker compose -f $F exec -T postgres psql -U agnes -d agnes -c "select phase, expiry_revision, delivered_at, last_error from artifact_expiry_notices order by created_at"`
- Komu by připomínka šla (`<id>` je id artefaktu *Test 10* z adresy
  detailu):
  `docker compose -f $F exec -T app /opt/venv/bin/python -c "from src.repositories import artifacts_repo; print([u['email'] for u in artifacts_repo().expiry_reminder_recipients('<id>', include_editors=True)])"`
  Očekáváno: vlastník a `bob@example.com`. S `include_editors=False`
  (odpovídá nezaškrtnutému *Also remind editors*) jen vlastník.

**B3. Připomínka agentovi.** Na http://localhost:8010/agents vytvořte
agenta, třeba se slugem `expiry-helper`. V Lifecycle vyplňte *Send to agent*
= `expiry-helper`, uložte, změňte datum a spusťte úlohu.

- Očekáváno: slug agenta, který neexistuje nebo ho vlastník nesmí spustit,
  uložit nejde (`invalid_reminder_agent`). Po uložení a obnovení stránky
  pole ukazuje slug `expiry-helper` (ne interní id agenta).
- Lokálně není zapnutý chat, takže agent se spustit nemůže. To je stejně
  jako u SMTP chybějící kanál, ne chyba: úloha doručí webhook, záznam
  v `artifact_expiry_notices` má `last_error` prázdné a v logu není hláška
  o agentovi. S chatem by agent dostal jeden běh (jako vlastník artefaktu)
  s jednořádkovým shrnutím a odkazem na Lifecycle.
- `last_error = failed: agent` se objeví jen tehdy, když běh agenta
  opravdu selže na instanci, kde agenti běžet mohou, například agenta
  mezitím někdo smazal nebo vlastník ztratil přístup k chatu. Lokálně bez
  chatu to nenastane. Selhání agenta nikdy nezablokuje webhook ani e-mail.
- Předání vlastnictví (admin, panel *Transfer ownership (Admin)* v detailu) volbu agenta
  vymaže: agent předchozího vlastníka nikdy neběží za nového.
- Agenta smí vybrat nebo změnit jen vlastník (nebo admin), protože agent
  běží jako vlastník. Přihlaste se jako `bob@example.com` (Editor z B2):
  pole *Send to agent* je zašedlé s nápovědou „Only the owner can choose the
  agent — it runs as the owner.“ Přes API vrátí pokus Editora o změnu
  `403` s `agent_owner_only`; ostatní pole Lifecycle Editor ukládat může.

---

## C. Nastavení telemetrie

**C1. Konfigurace.** Na http://localhost:8010/admin/server-config v sekci
**Artifacts: security check, expiry reminders & usage telemetry** nastavte:

| Pole | Hodnota |
|---|---|
| `usage_telemetry.enabled` | true |
| `usage_telemetry.endpoint` | `https://otlp-sink:4318/v1/logs` |
| `usage_telemetry.scope` | all |
| `usage_telemetry.include_identity` | true |
| `usage_telemetry.events` | true |

Uložte.

- Očekáváno: uložení projde bez restartu. Endpoint `http://…` (bez `s`) se
  odmítne s hláškou „must be an https:// URL“.

**C2. Autentizační hlavičky.** Ve kartě **Usage telemetry — auth headers &
status** vyplňte `x-e2e-token=abc123` a klikněte na **Save headers**.

- Očekáváno: karta ukáže „✓ headers set“ a hodnota se už nikdy nezobrazí.
  `curl -s http://localhost:8010/api/admin/artifacts/usage-telemetry/headers`
  vrátí jen `{"has_value": true}`.

**C3. Send test.** Vyprázdněte sink a klikněte na **Send test**.

- Očekáváno: vedle tlačítka se ukáže úspěch (HTTP 200). Sink přijal jeden
  `POST /v1/logs` s hlavičkou `x-e2e-token: abc123` a záznamem s
  `event.name = agnes.artifacts.usage_telemetry.test`. Resource má
  `service.name = agnes` a `agnes.instance`.

**C4. Stav.** Řádek *Status* v kartě ukazuje `enabled`, `endpoint:
otlp-sink`, `headers: set`, `backlog: 0` a čas posledního úspěchu. Stejná
data vrátí
`curl -s http://localhost:8010/api/admin/artifacts/usage-telemetry/status`.
Plná URL se nikde neukazuje, jen host.

---

## D. Události

Před každým krokem vyprázdněte sink a po akci spusťte odeslání (flush z 0.3).

**D1. Otevření (read).** Otevřete artefakt *Test 13 — Draft in progress* na
čtecím hostu tlačítkem pro otevření v detailu, nebo přímo
`https://hub.localhost/p/<id>`.

- Očekáváno: `agnes.artifact.read` s `agnes.read.kind = user`,
  `agnes.read.route = page`, `user.email = dev@localhost`,
  `agnes.artifact.data_mode = none`, `agnes.artifact.live_data = false`.
- Otevřete ho do 15 minut znovu a spusťte flush. Očekáváno: žádné nové
  `read`.

**D2. Verze (version).** Publikujte novou verzi:

```bash
curl -s -X POST http://localhost:8010/api/artifacts/<id>/versions \
  -H 'content-type: application/json' \
  -d '{"markdown": "# Nová verze", "base_version": <aktuální číslo verze>}'
```

- Očekáváno: `agnes.artifact.version` s `agnes.version.action = publish`
  a `agnes.artifact.version`. Změna hlavní verze v detailu pošle
  `head.pinned`/`head.latest`.

**D3. Komentář (comment).** Na čtecím hostu přidejte komentář s textem
„TAJNÝ TEXT“.

- Očekáváno: `agnes.artifact.comment` s `agnes.comment.action = create`.
  Text komentáře v záznamu **není**. Ověřte, že
  `curl -s http://localhost:4318/received | grep -c "TAJNÝ"` vrátí 0.

**D4. Sdílení (sharing).** V *People & access* přidejte
`alice@example.com` jako Reader.

- Očekáváno: `agnes.artifact.sharing` s `agnes.sharing.people_count` a
  `agnes.sharing.groups_count`. Se zapnutou identitou obsahuje i
  `agnes.sharing.added_user_emails = ["alice@example.com"]`.
- Uložte *People & access* znovu beze změny. Očekáváno: žádná nová
  událost `agnes.artifact.sharing` (nic se nezměnilo). Změna úrovně
  (Reader → Commenter) událost pošle.

**D5. Bez identity a anonymní čtenář.** V server-config nastavte
`include_identity` = false a uložte. Přidejte komentář.

- Očekáváno: záznam nemá `user.id`, `user.email` ani `user.full_name`.
- Anonymní čtení: v anonymním okně prohlížeče otevřete veřejný artefakt
  *Test 04 — Password-protected public link* (heslo `partner-2027`).
  Očekáváno: `agnes.artifact.read` s `agnes.read.kind = anonymous` a nikdy
  bez ohledu na nastavení identity s `user.*`.
- Identita se vypnutím odebere i ze záznamů, které už čekají ve frontě:
  přidejte komentář se zapnutou identitou, vypněte ji **před** flushem a
  flush spusťte. Očekáváno: odeslaný záznam nemá `user.*` (ani
  `agnes.usage.users` či `agnes.sharing.added_user_emails`).
- Vraťte `include_identity` = true.
- Změna stavu v Lifecycle (např. *Final*) pošle `agnes.artifact.lifecycle`
  s `user.email` toho, kdo ji udělal.
- Pohled „jako někdo“ (admin view-as): admin v hlavní aplikaci přepne
  zobrazení na `alice@example.com` a otevře artefakt na čtecím hostu.
  Očekáváno: flush **nepošle** žádné `agnes.artifact.read` — admin není
  Alice, jeho otevření se nepočítá a identita Alice se neexportuje.

**D6. Rozsah (scope).** Nastavte `scope` = live a uložte. Přidejte komentář
k *Test 13* (bez živých dat) a k *Test 01 — Finance dashboard* (živá data).

- Očekáváno: přijde jen událost *Test 01* s `agnes.artifact.live_data =
  true` a `agnes.artifact.data_mode = shared`. Z *Test 13* nepřijde nic.
- Nastavte `scope` = static. Očekáváno: opak, přijde jen *Test 13*.
- Vraťte `scope` = all.

**D7. Jen denní souhrn.** Nastavte `events` = false, otevřete artefakt,
přidejte komentář a publikujte verzi. Očekáváno: flush nepošle nic, všechno
se ale započítá do denního souhrnu (E1). Vraťte `events` = true.

- Už čekající události: se zapnutým `events` přidejte komentář, **před**
  flushem přepněte `events` = false a flush spusťte. Očekáváno: flush
  komentář nepošle (vrátí `withheld: 1`), denní souhrn ho ale započítá.
  Vraťte `events` = true.

---

## E. Denní souhrn

**E1.** Souhrn počítá včerejší den (UTC). Nejdřív spusťte flush, aby nic
nečekalo na odeslání. Pak přesuňte dnešní aktivitu jednoho artefaktu, na
kterém jste v D1–D3 klikali, do včerejška a spusťte denní úlohu a flush:

```bash
docker compose -f $F exec -T postgres psql -U agnes -d agnes -c \
  "UPDATE artifact_usage_events SET occurred_at = occurred_at - interval '1 day' WHERE artifact_id = '<id>'"
curl -s -X DELETE http://localhost:4318/received
# potom "denní souhrn" a "flush" z 0.3
```

- Očekáváno: výstup úlohy má `queued` ≥ 1 a `day` je včerejší datum. V sinku
  je `agnes.artifact.usage.daily` pro daný artefakt s `agnes.usage.day`,
  `agnes.usage.opens`, `agnes.usage.unique_users`,
  `agnes.usage.anonymous_opens`, `agnes.usage.agent_opens` (čtení agentem,
  nepočítá se mezi anonymní), `agnes.usage.data_refreshes`,
  `agnes.usage.comments`, `agnes.usage.versions` a se zapnutou identitou
  i `agnes.usage.users` (e-maily).
- Verze se počítá i tehdy, když ji mezitím smažete — souhrn čte záznam
  o publikaci, ne existující verze.
- Pokud artefakt během dne přepnul mezi live a static, přijdou dva souhrny
  (jeden pro každý `agnes.artifact.data_mode`), každý jen s aktivitou
  v daném režimu; `scope` se uplatní na každý zvlášť.
- Druhé spuštění denní úlohy pro stejný den už nic nepřidá (`queued: 0`),
  souhrn je jeden na artefakt, den a režim.

---

## F. Nefunkční endpoint: pozastavení a obnovení

**F1. Chyba.** Přepněte sink do chybového režimu, přidejte komentář a
spusťte flush:

```bash
curl -s -X PUT http://localhost:4318/mode -d '{"fail": true}'
```

- Očekáváno: flush vrátí `status: failed`. Karta v server-config ukáže
  `last error: the receiver answered HTTP 503` a backlog > 0. Události se
  neztratí, zkusí se znovu později (s rostoucím odstupem).

**F2. Pozastavení.** Doručování se pozastaví po pěti neúspěšných odesláních
za sebou. Tento skript to nasimuluje (`<id>` je libovolný artefakt):

```bash
for i in 1 2 3 4 5; do
  curl -s -o /dev/null -X POST http://localhost:8010/api/artifacts/<id>/comments \
    -H 'content-type: application/json' -d '{"body": "nový"}'
  docker compose -f $F exec -T postgres psql -U agnes -d agnes -qtAc \
    "UPDATE artifact_usage_events SET next_attempt_at = now() WHERE sent_at IS NULL;"
  docker compose -f $F exec -T app /opt/venv/bin/python -c \
    "from src.artifacts.usage_telemetry import flush; print(flush())"
done
```

- Očekáváno: poslední řádek má `'paused': True`. Status v kartě ukazuje
  červený štítek `paused`. Další flush vrátí `reason: paused` a nic
  neposílá.
- Pozastavené doručování samo zkusí jednu dávku jednou za hodinu; když
  projde, doručování se obnoví. Nasimulujete to posunem času posledního
  zápisu stavu:
  `docker compose -f $F exec -T postgres psql -U agnes -d agnes -qtAc "UPDATE artifact_usage_telemetry_state SET updated_at = now() - interval '61 minutes'"`
  a flushem se sinkem vráceným do normálu (F3 první řádek). Očekáváno:
  `status: ok`, štítek `paused` zmizí.

**F3. Obnovení.** Vraťte sink do normálu, v kartě klikněte na **Send test**
(nebo znovu uložte nastavení telemetrie) a pošlete zbytek:

```bash
curl -s -X PUT http://localhost:4318/mode -d '{"fail": false}'
# v UI: Send test
docker compose -f $F exec -T postgres psql -U agnes -d agnes -qtAc \
  "UPDATE artifact_usage_events SET next_attempt_at = now() WHERE sent_at IS NULL"
# flush z 0.3
```

- Očekáváno: po Send test zmizí `paused` i chyba. Flush odešle čekající
  události a backlog klesne na 0. Příkaz `UPDATE` jen přeskočí čekání na
  další pokus, v produkci by události odešly samy.

**F4. Kolektor část záznamů odmítne (OTLP partialSuccess).** Přepněte sink
tak, aby odpovídal 200, ale hlásil 2 odmítnuté záznamy, přidejte komentář
a spusťte flush:

```bash
curl -s -X PUT http://localhost:4318/mode -d '{"reject": 2}'
# přidat komentář, pak flush z 0.3
```

- Očekáváno: flush vrátí `status: ok` s `rejected: 2`; události se
  **neposílají znovu** (specifikace OTLP opakování odmítnutých záznamů
  zakazuje — kolektor by je odmítl zas). Karta v server-config ukáže
  `rejected by collector: 2` a `last error: the collector rejected 2
  record(s): sink rejects on request`. Další flush se sinkem v normálu
  (`{"reject": 0}`) chybu smaže, počet odmítnutých zůstane (je souhrnný).
- **Send test** se sinkem v režimu `{"reject": 1}` ukáže neúspěch
  (`ok: false` s hláškou kolektoru) a pozastavené doručování neobnoví.

---

## Úklid

```bash
docker compose -f $F down -v
```
