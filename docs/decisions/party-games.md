# Hry u stolu

Mobilní klient her zmizel s novým vzhledem, server je dál obsluhuje kvůli vydaným verzím 2.0.

- Skóre jsou události, ne stav. Dva souběžné body i zápisy z offline telefonu se sečtou a nic se neslučuje.
- `catalog_key` server nevaliduje. Nová hra v appce nepotřebuje deploy backendu a starší telefon ukáže aspoň jméno hry.
- Hry na pití nemají vítěze a jejich skóre se nepočítá do žádného žebříčku. Žebříček party řadí zapsaná piva, ne hry.
- Stream (SSE, ASGI) se ptá DB jednou za vteřinu a po 10 minutách klienta pošle znovu. Kolem 250 dotazů za vteřinu je strop, pak se mění jen `game_events_since`. Bez streamu (rollback na WSGI) funguje `GET …/games?since=`.
