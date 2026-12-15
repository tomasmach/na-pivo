# Výzva k prvnímu pivu na Kompasu

Kdo nainstaluje appku poprvé a nemá zapsané žádné pivo, vidí po úvodu na mapě nad kartou hospody kartu „Zapiš první pivo“. Ťuknutí otevře Štamgasta s počítadlem. Karta zmizí po prvním zapsaném nápoji, po křížku, nebo když se člověk přihlásí do účtu, který už piva má. Stávající instalace ji nikdy neuvidí, ani když jim appka úvod ukáže poprvé.

- Proč: v týdnu 7. až 13. 12. 2026 zapsalo pivo 71 ze 194 nových účtů. Kdo zapsal, otevřel počítadlo v 66 případech ze 71, kdo nezapsal, jen ve 42 ze 123. Nezapisující končili hlavně na Kompasu.
- Jedna nabídka naráz: přednost má žádost o polohu a hláška, že filtr nic nenašel. Odmítnutá poloha a prázdné okolí kartu pustí.
- Stav nese `firstBeerPrompt` v `useOnboardingStore`. Zapne ho jen rozhodnutí o úvodu pro novou instalaci, takže přežije i přerušený úvod.

## Měření

`ui_interaction` s `target = first_beer_prompt` a akcí `shown` (jednou po každém vykreslení karty, jakmile je mapa v popředí; za spuštění appky jich může přijít víc a měření bere první), `tap` nebo `decline`. Zapsané pivo je `DrinkLog` účtu. Bez sítě se události ztratí jako všechna ostatní telemetrie.

Události odcházejí v dávkách po 15 s, takže pivo zapsané hned po ťuknutí může na server dorazit dřív než `shown`. Proto okno začíná 5 minut před prvním `shown`. Po přihlášení do staršího účtu se události anonymního účtu přesunou k němu, proto se nepočítá účet, který měl pivo už před tímto oknem.

```sql
WITH seen AS (
  SELECT account_id, MIN(created_at) AS seen_at FROM pubs_clientevent
  WHERE event = 'ui_interaction' AND context->>'target' = 'first_beer_prompt'
    AND context->>'action' = 'shown' AND account_id IS NOT NULL
  GROUP BY account_id
), fresh AS (
  SELECT * FROM seen WHERE NOT EXISTS (
    SELECT 1 FROM pubs_drinklog d WHERE d.account_id = seen.account_id AND d.drink_type = 'beer'
      AND d.created_at < seen.seen_at - INTERVAL '5 minutes')
)
SELECT
  COUNT(*) AS seen,
  COUNT(*) FILTER (WHERE EXISTS (
    SELECT 1 FROM pubs_clientevent c WHERE c.account_id = fresh.account_id AND c.event = 'ui_interaction'
      AND c.context->>'target' = 'first_beer_prompt' AND c.context->>'action' = 'tap')) AS tapped,
  COUNT(*) FILTER (WHERE EXISTS (
    SELECT 1 FROM pubs_drinklog d WHERE d.account_id = fresh.account_id AND d.drink_type = 'beer'
      AND d.created_at >= fresh.seen_at - INTERVAL '5 minutes'
      AND d.created_at < fresh.seen_at + INTERVAL '24 hours')) AS beer_within_24h
FROM fresh;
```
