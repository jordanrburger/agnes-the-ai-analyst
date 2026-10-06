# Pilotní provoz denního upozornění na čerstvost dat

Ukazuje vám dashboard včerejší čísla? Tento pilot zavádí malé upozornění, které vám dá vědět včas.

## Co znamená čerstvost dat

Čerstvost dat říká, jak nedávno dostala datová sada nová data. Je to jako s pečivem: ráno je výborné, o den později už ne. Když jsou data zastaralá, dashboardy ukazují stará čísla. Podle nich se pak lidé rozhodují špatně. Náš tým sleduje 12 datových sad a každá má být hotová do 09:00.

## Jak upozornění funguje

Každé ráno v 09:00 systém projde všech 12 datových sad. Pokud některá chybí, počká ještě 30 minut. Této čekací době říkáme odklad. Dává pomalé sadě férovou šanci dokončit načtení. Pokud sada chybí i v 09:30, systém pošle zprávu lidem ze seznamu příjemců.

## Jak upozornění nastavit

Postupujte podle těchto kroků:

1. Otevřete nastavení upozornění a nastavte termín na 09:00.
2. Nastavte odklad na 30 minut.
3. Přidejte lidi, kteří mají zprávu dostat.
4. Stiskněte Odeslat test. Systém vám pošle ukázkové upozornění.
5. Otevřete protokol doručení a zkontrolujte, že zprávu dostali všichni.

## Varování

Před plánovanou údržbou upozornění pozastavte. Údržba může načtení záměrně zpozdit a falešný poplach nikdo nepotřebuje. Pamatujte, že upozornění neznamená ztrátu dat. Většina zpožděných dat prostě dorazí o něco později.

## Výsledky pilotu

Pilot běžel sedm dní. Upozornění denně kontrolovalo 12 datových sad, tedy celkem 84 kontrol. Poslalo šest zpráv, čtyři ukázaly skutečné zpoždění načtení. Dvě přišly při plánované údržbě, kdy jsme měli upozornění pozastavit. Polovina zpráv dorazila do dvou minut.

| Ukazatel | Výsledek |
|---|---|
| Sledované datové sady | 12 |
| Provedené kontroly | 84 |
| Odeslaná upozornění | 6 |
| Skutečná zpoždění načtení | 4 |
| Upozornění při plánované údržbě | 2 |
| Medián doby doručení | 2 minuty |
