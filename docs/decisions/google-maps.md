# Google Maps

Každé volání Google se platí, a proto má appka vlastní katalog hospod.

- Google se volá jen při výslovném hledání člověka (návrh, geokódování a reverzní geokódování adresy), při geokódování přidané hospody a v příkazech `refresh_google_pub_locations` a `fix_user_added_pub_locations`. Všechno sdílí denní strop `GOOGLE_MAPS_DAILY_CAP`.
- Okolí, kompas, posun mapy, počítadlo ani geofence Google nevolají. Pro okolí to hlídá test `test_near_never_calls_an_external_api`.
- Google Nearby Search není zdroj katalogu. Platí se za každý dotaz a obsah z Places se nesmí dlouhodobě ukládat. Ukládáme jen `google_place_id`.
