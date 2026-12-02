# Sledované ukazatele: rozhraní

TEAG-1989, vstupní revize df32361425213cec9f650003eb1c2f2efa2f7f13.

Jedna služba app/services/monitoring.py poskytuje stejný uložený výsledek přes Home, REST, CLI a MCP. Sledování odkazuje na existující metriku nebo číselný dotaz artefaktu. Existující i nové Home piny se automaticky sledují v osobní sadě; odepnutí ukončí příslušné sledování. Čtení nespouští analýzu. Hodnota, ověření a agentovo hodnocení jsou oddělené.

REST kořen je /api/v1/monitoring, CLI skupina agnes monitoring a MCP nástroje mají prefix monitoring_. Sada uchovává osobní nebo společný rozsah, publikum, agenta, explicitní kontext a plán. Výchozí plán je daily 07:00 UTC. Stránkované seznamy používají data/has_more/next_cursor a hledají v celém přístupném souboru.

Čtení nemění osobní stav. Doručení zaznamenává konkrétní revize skutečně ukázané člověku. Potvrzení a odložení nemění obchodní stav; významně nová revize se může znovu připomenout. Nový čas běhu sám takovou revizi nevytváří.

Serverové instrukce doporučí externímu agentovi načíst server_info a monitoring_brief. Server nemůže zaručit, že libovolný klient instrukce poslechne nebo proaktivně promluví; akceptace ověří skutečný podporovaný klient s novým připojením. Nepřidávají se skryté přílohy SQL výsledků ani probouzení klienta mimo aktivní práci.

Home používá jedinou existující sekci Your numbers a její MetricTile. Připnutý zdroj si ponechává živou hodnotu; přidané hodnocení výslovně uvádí uložený podklad a čas. Stejné metric_id nebo dvojice artifact_id/query_name vytvoří jednu kartu, různé sady mohou mít vlastní hodnocení uvnitř. Vybraný sledovaný zdroj bez připnutí se přidá do stejné mřížky, bez zápisu pinu. Upozornění patří do existujícího Your day/Inboxu; odkaz monitoring_finding otevře detail až po novém ověření přístupu. Přečtení Inboxu není potvrzení obchodní situace. Odepnutí ukončuje automatické sledování daného pinu; nezávislé společné či vlastní sady si uchovávají samostatný výběr. Stejný pin a osobní výběr spravuje i MCP; odstranění automatického ukazatele či sady odepne odpovídající čísla. Interní původ ukazatele není vstupem API. Běžné úpravy ponechají původ, změna zdroje vyžaduje nový pin. Ukáže plán, minulé období a trend současně, s rozlišením procentních bodů. Běžné akce jsou přidat, odebrat, vyhodnotit, vysvětlit, potvrdit a odložit; složitější nastavení probíhá přes chat/MCP.

Společný výsledek vyžaduje společná čísla i kontext. Osobní viewer-mode výsledek se nesdílí jako výsledek vlastníka. Omezený AgentPrincipal zatím osobní sady vůbec neotevře; potřebují přihlášení člověka nebo jeho osobní token. Společné sady nadále respektují průnik oprávnění volajícího agenta. Oprávnění a platnost důkazů se ověřují při každém čtení.

Akceptace prokáže shodné snapshoty a revize, skutečný PG API postup, odmítnutí cizích dat, účinek odebrání oprávnění, potlačení opakování, desktop/mobil/klávesnici a skutečný agentní běh. GLOSSARY, dokumentace, C4, audit, rollout sweep, OpenAPI a trojí pokrytí endpointů patří do stejné dodávky.
