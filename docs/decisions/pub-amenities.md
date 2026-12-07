# Vybavení hospod je komunitní pravda, ne soukromé hodnocení

Platí od července 2026. Kód: `backend/pubs/api` (vybavení a Mapér), `src/data/pubAmenities*`.

## Rozhodnutí

- Vybavení (platba kartou, šipky, zahrádka…) jsou objektivní fakta o místě. Hlas je veřejný příspěvek a server z hlasů skládá agregát pro všechny. `PubRating` zůstává soukromá vzpomínka a s vybavením se nemíchá, ani v úložišti v telefonu.
- Spojuje se po jednotlivém vybavení podle `updatedAt` (LWW), ne po celém hlášení. PUT mění jeden hlas. Chybějící klíč znamená "beze změny", odvolání je výslovné `value: null`.
- Platba je jeden tristav `payment_card` (`no` = jen hotovost). Dva klíče by dovolily protichůdné hlasy. Kouření je neaktivní a vrátí se jen produktovým rozhodnutím.
- `seating_garden` od komunity a `has_garden` z Firmy.cz existují vedle sebe a ani jeden nepřepisuje druhý.
- XP za mapování počítá server. Toast smí ukázat odhad, profil jen serverové číslo. XP je jednou za `(účet, hospoda, vybavení)`, bonus prvního mapéra je jednou za hospodu a přepínání hlasu nic nepřináší.
- Filtrovaná mapa může být jednou placená, přispívání zůstane zdarma. Paywall se zatím nestaví.

## Otevřená rizika

- Dvě hospody v jedné buňce geohash-8 (asi 38 m) sdílí agregát. Před filtrem mapy musí server dělit hlasy i podle jména.
- Sezónní fakta (zahrádka v zimě) vypadají jako nezmapovaná. Ptáme se jen na stavební fakta.
- Žebříček Mapérů musí XP přepočítat na serveru, dnešní XP je jen osobní postup.
