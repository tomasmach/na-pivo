# Pivní rok 2026 celého Česka: launch kit

Stav 17. 12. 2026. Koncept, nic se neposlalo ani nepublikovalo. Texty jsou bez Machova jména a počítají se značkovými účty Na pivo.

## Co stránka ukazuje

Ověřeno v kódu na `dev` (PR #520, `backend/pubs/web/beer_year.py`, `backend/pubs/beer_year.py`, šablona `backend/pubs/templates/web/public/beer_year.html`) a na lokálním běhu s vymyšlenými daty.

- Adresa: na-pivo.cz/pivni-rok-2026, anglicky na-pivo.cz/en/beer-year-2026 ("Czechia's beer year 2026"). Na produkci obě 17. 12. ráno vrací 404.
- Nahoře je nadpis "Pivní rok 2026 celého Česka" a citovatelné shrnutí ve čtyřech větách: "Od poloviny června, kdy appka začala piva počítat, do [datum] zapsalo v Na pivo [N] lidí dohromady [N] piv. Na pivo vyrazili [N]krát, piva padla v [N] hospodách a průměrná výprava měla [N] piva. Nejvíc výprav připadlo na [den] a nejvíc piv padlo v [měsíci]. Nejčastěji si lidi zapsali [pivo], [N] piv." Pod ním stojí "Čísla klidně cituj, jen odkaž na tuhle stránku." a do závěrečného přepočtu 2. 1. 2027 i "Zatím jsou průběžná, konečná tu budou 2. ledna 2027."
- Pak celkový počet piv s čárkami jako na tácku a řádky: lidí, kteří zapsali aspoň jedno pivo, výpravy na pivo, hospody se zapsaným pivem a piva na jednu výpravu.
- Sekce Kdy se pilo: výpravy po dnech v týdnu, piva po měsících a den s nejvíc pivy.
- Sekce Co se pilo: až 10 nejčastěji zapsaných piv.
- Sekce Kde se pilo: až 10 měst a až 10 hospod podle zapsaných piv.
- Sekce Za kolik se pilo: střední cena nejlevnějšího piva v hospodě, změna od prvního snímku cen v roce, 3 nejlevnější a 3 nejdražší města. Ukáže se, jen když za rok existují snímky cen z /ceny.
- Žlutý pruh "Udělej si svůj Pivní rok" s odkazy do App Store a Google Play s kampaní `beer-year-cz`.
- Metodika "Jak počítám": číslo o pivu, hospodě, městě, měsíci nebo dni se ukáže, jen když za ním je aspoň 10 lidí a nikdo z nich nezapsal víc než třetinu.
- Obrázek pro sdílení (1200 × 630) na na-pivo.cz/pivni-rok-2026/og.png: "Kolik piv lidi zapsali v Na pivo" (do závěrečného přepočtu "Průběžně: kolik piv lidi zapsali v Na pivo"), "Pivní rok 2026 celého Česka", počet piv žlutě, lidé, výpravy, hospody a adresa.

Na tři věci si dej pozor:

1. Appka piva počítá až od poloviny června. Homepage má leden až květen s nulou (ověřeno 17. 12.), README Pivního roku v appce uvádí 14. 6. 2026. Shrnutí na stránce původně začínalo "Od 1. ledna" a kdo by ho převzal doslova, mohl napsat "za celý rok". Teď začíná "Od poloviny června, kdy appka začala piva počítat". Na produkci se oprava projeví s backend deployem. Všechny texty níž taky říkají "od června".
2. Čísla stránky se liší od homepage. Stránka přičte k pivu z katalogu i stejně pojmenovaná piva napsaná ručně, takže Pilsner Urquell tam může mít víc než 20 181 z homepage. Výprava je den jednoho člověka, homepage počítá večery jinak. Útratu (3 972 537 Kč) stránka neukazuje. Do textů dávej jen čísla ze stránky.
3. App Store kampaň `beer-year-cz` v odkazu nese, ale App Analytics ji nezapočítá, protože v kódu je prázdný `APP_STORE_PROVIDER_TOKEN` (`backend/pubs/home_views.py`). Google Play instalace podle kampaně rozliší.

## 1. Kanály podle očekávaného dopadu

Dopad je můj odhad z velikosti publika, z toho, kolik českých pijáků tam je, a z toho, co místo dřív publikovalo. Čtenost žádného webu ověřit nešla. Pravidla subredditů ověřit nešla vůbec: Reddit automatické čtení blokuje a obcházení jsem nezkoušel. Počty členů jsou ze statistických webů třetích stran (redpulse.io, reddapi.dev), ne z Redditu.

Předpoklad pro všechno: Na pivo má značkové účty na Redditu, Instagramu, TikToku a Facebooku a značkový e-mail pro média. Jestli existují, jsem neověřil. Web na žádný z nich neodkazuje a v patičce každé stránky je jen Machův osobní e-mail.

1. **r/czech** (reddit.com/r/czech). Vysoký dopad: největší komunita s českými posty, kolem 615 až 649 tisíc členů podle dvou zdrojů, téma piva za celé Česko jí sedí. Pravidla neověřena. Značkový účet celý Reddit nezakazuje, ale nesmí skrývat, komu patří, a nesmí postovat skoro jen odkazy na vlastní web (pravidla Reddit Help, citovaná přes článek EGGKNITE). Za značku: nejspíš ano, ale nejdřív zprávu moderátorům (modmail), protože nový účet bez historie může automatický filtr skrýt. To je obecná zkušenost, pro tenhle sub neověřená. Formát: český titulek, obrázek nebo text s čísly, odkaz v těle nebo v prvním komentáři podle pravidel.
2. **Velká zpravodajská média přes tiskovou zprávu.** Vysoký dopad, menší šance. V prosinci a lednu píšou o číslech z hospod hlavně ekonomické rubriky: Blesk.cz (tip@blesk.cz, bere i lehčí témata), Seznam Zprávy (zpravy@seznam.cz), Novinky.cz (redakce@novinky.cz), ČTK (ctk@ctk.cz, pobočky Brno, Ostrava, Plzeň), iDNES.cz (kontakt neověřen). Zprávu ČTK přebírá ČT24 a další weby. Za značku: jen napůl. Ověřené články z let 2023 až 2026 skoro vždy citují jmenovaného analytika, který odpovídá na dotazy. Tisková zpráva jen za značku má menší šanci. TV a rádio potřebují člověka do vysílání. Žebříček konkrétních piv v těch článcích nebyl, takže nejčastější piva, den v týdnu a den s nejvíc pivy jsou nový úhel.
3. **Deník.cz a regionální weby s čísly za město.** Střední až vysoký dopad, pokud město nebo jeho hospody na stránce jsou. Deník má 72 regionálních vydání a sleduje ceny piva v Pivním indexu (Praha, Brno, Ostrava). Kontakt: formulář na denik.cz/o-deniku. Dál Brněnská Drbna (sefredaktor@brnenskadrbna.cz), Plzeňská Drbna (sefredaktor@plzenskadrbna.cz, neověřeno přímo), PrahaIN.cz (tipy@PrahaIN.cz, neověřeno přímo), Ostravan.cz (šéfredaktor na ostravan.cz/kontakty, neověřeno přímo). Za značku: tisková zpráva projde, ale počítej s dotazy k metodice.
4. **Pivní weby**: pivni.info, České pivo české zlato, oPivě.cz. Střední dopad, vysoká šance. pivni.info na kontaktní stránce píše "Chcete nám poslat tiskovou zprávu, upozornit na nepřesnost nebo nabídnout spolupráci?" (info@pivni.info), vlastní články naposledy 1. 12. 2026. ceskepivo-ceskezlato.cz přebírá pivní zprávy denně, i od PR agentur (info@ceskepivo-ceskezlato.cz nebo formulář). oPivě.cz vychází skoro denně (info@opive.cz), jestli bere cizí tiskové zprávy, je neověřené. Za značku: ano, stačí e-mail.
5. **Instagram a TikTok, carousel ze screenshotů.** Dopad stojí na tom, kolik sledujících značkové účty mají, a to nevím. Nový účet bez sledujících dosáhne málo. Pravidla: jen pravidla platformy. Za značku: ano.
6. **r/Prague** (reddit.com/r/Prague). Střední dopad: kolem 97 tisíc členů, píše se česky i anglicky, data za celé Česko jsou pro ni méně místní. Pravidla neověřena. Za značku: nejdřív modmail. Text anglicky s odkazem na anglickou stránku.
7. **YouTube "S Milošem Na Pivo"** (youtube.com/@smilosemnapivo). Publikum jsou přesně lidi, kteří chodí do českých hospod: 10,3 tisíce odběratelů, díl o brněnských hospodách má 161 tisíc zhlédnutí. Placené spolupráce kanál dělá. Za značku: napsat jde (veřejně je vidět Instagram kanálu), ale výsledek stojí na vztahu s autorem nebo na placené spolupráci. Potřebuje člověka nebo peníze.
8. **Anglická média pro cizince**: Expats.cz (formulář "Content - editorial", o cenách piva psali v lednu 2024), Prague Daily News (info@praguedaily.news), Brno Daily (press@brnodaily.cz). Střední až nízký dopad. Za značku: tisková zpráva a písemné odpovědi.
9. **r/czechrepublic** (kolem 50 tisíc členů) a **r/brno** (kolem 23,5 tisíce). Střední až nízký dopad, r/brno jen když Brno nebo brněnské hospody na stránce jsou. Pravidla neověřena, modmail předem. r/Ostrava, r/plzen a r/liberec se ověřit nepodařilo. Český pivní subreddit jsem nenašel.
10. **Newslettery**, které sbírají čtení z internetu: Datažurnál (datový tým Českého rozhlasu, rubrika "Čtení odjinud"), Pod čarou (Seznam Zprávy), Čtení na víkend (HN), Deli (CzechCrunch). Nízký přímý dosah, ale čtou je novináři. Jestli tipy berou, je neověřené.
11. **Facebooková skupina "Pivovary České republiky"** (facebook.com/groups/532533360135405). Střední dopad: v roce 2022 přes 18 tisíc členů, dnešní stav neověřen (Facebook bez přihlášení skupinu neukáže). Admin ji tehdy označil za nekomerční, takže post značky může zmizet. Za značku: spíš ne, postuje se z osobního profilu. Potřebuje člověka.
12. **Malé oborové kanály**: Sdružení přátel piva (info@pratelepiva.cz, 1 580 členů k 1. 11. 2025), časopis Pivo, Bier & Ale (další číslo se rozesílá 12. 1. 2027, uzávěrka neověřena), Drinking Cat a Gastro&Hotel (zveřejňují tiskové zprávy), pivovary.info. Nízký dopad, vysoká šance. Za značku: ano.
13. **r/dataisbeautiful** (přes 21 milionů členů). Pro české pijáky nízký dopad, globální publikum. Podle sekundárních zdrojů potřebuje "[OC]" v titulku, věcný titulek a zdroj dat a nástroj v prvním komentáři. Formát: jeden graf, třeba výpravy po dnech v týdnu. Za značku: neověřeno.

Placená cesta, o které rozhoduješ ty: Protext ČTK (protext@ctk.cz) rozešle tiskovou zprávu přes servis ČTK na víc než 15 portálů a projde i čistě za značku. Podle ceníku na protext.cz stojí zpráva do 1 800 znaků 7 400 Kč bez DPH (ověřeno 17. 12. 2026).

## 2. Texty za značku Na pivo

Zástupné údaje vyplň z živé stránky v den vydání, všude ze stejného přepočtu. Údaj, který stránka kvůli soukromí neukáže, vynech i s jeho větou nebo řádkem.

### Reddit, česky (r/czech, r/czechrepublic)

Titulek:

> [číslo ze stránky: celkem zapsaných piv] zapsaných piv za rok 2026: kdy, kde a co se v Česku pilo

Tělo:

> Na pivo je appka, kam si lidi zapisují piva u stolu. Z letošních zápisů jsme sečetli souhrn za celé Česko, stav k [číslo ze stránky: datum a čas posledního přepočtu]:
>
> - [číslo ze stránky: celkem zapsaných piv] piv od [číslo ze stránky: lidí, kteří zapsali aspoň jedno pivo] lidí, zapsané pivo má [číslo ze stránky: hospod se zapsaným pivem] hospod
> - na jednu výpravu na pivo vychází [číslo ze stránky: piva na jednu výpravu] piva
> - nejčastěji se chodilo [číslo ze stránky: nejčastější den, třeba "v pátek"], nejvíc piv padlo [číslo ze stránky: měsíc s nejvíc pivy, třeba "v srpnu"]
> - den s nejvíc pivy: [číslo ze stránky: den s nejvíc pivy], [číslo ze stránky: počet piv ten den] piv
> - nejčastěji zapsaná piva: [číslo ze stránky: 1. pivo] ([číslo ze stránky: jeho počet]), [číslo ze stránky: 2. pivo], [číslo ze stránky: 3. pivo]
> - nejvíc piv v hospodách: [číslo ze stránky: první tři města]
> - střední cena nejlevnějšího piva v hospodě: [číslo ze stránky: cena] Kč
>
> K číslům: počítadlo piv je v appce od poloviny června, takže leden až květen jsou prázdné a souhrn pokrývá hlavně druhou půlku roku. Jsou to jen piva, která si lidi sami zapsali, žádná spotřeba celého Česka. Číslo o pivu, hospodě nebo městě se ukáže, jen když za ním je aspoň 10 lidí a nikdo z nich nemá víc než třetinu. Do konce roku se přepočítává každé 3 hodiny, konečná čísla budou 2. ledna.
>
> Grafy po dnech a měsících a top 10 měst a hospod: https://na-pivo.cz/pivni-rok-2026
>
> Píše účet appky Na pivo. Na dotazy k číslům tady odpovíme.

Řádek s cenou vynech, když stránka sekci s cenami neukáže. Když pravidla subu nechtějí odkaz v těle, dej ho do prvního komentáře.

### Reddit, anglicky (r/Prague)

Titulek:

> Czechia's beer year 2026 from a beer-logging app: [číslo ze stránky: total beers] beers, most logged [číslo ze stránky: top beer], busiest night [číslo ze stránky: top weekday]

Tělo:

> Na pivo is a Czech app where people log the beers they have at the pub. We added up this year's logs for the whole country, as of [číslo ze stránky: last update]:
>
> - [číslo ze stránky: total beers] beers from [číslo ze stránky: people] people, [číslo ze stránky: pubs] pubs with at least one logged beer
> - most nights out on [číslo ze stránky: top weekday], most beers in [číslo ze stránky: top month]
> - most logged: [číslo ze stránky: beer 1], [číslo ze stránky: beer 2], [číslo ze stránky: beer 3]
> - median price of the cheapest beer in a pub: [číslo ze stránky: CZK] CZK
>
> The beer counter has only been in the app since mid-June, so January to May are empty. These are beers people logged themselves, not national consumption. A number about a beer, pub or city only shows when at least 10 people make it up and nobody wrote more than a third of it.
>
> Charts by weekday and month, top 10 cities and pubs: https://na-pivo.cz/en/beer-year-2026
>
> Posted by the Na pivo app account. Happy to answer questions about the numbers.

### Instagram, popisek ke carouselu

> Pivní rok 2026 celého Česka. [číslo ze stránky: celkem zapsaných piv] piv, která si lidi od poloviny června zapsali v Na pivo, rozpočítaná po dnech, měsících, pivech, městech a hospodách.
>
> Na pivo se nejčastěji chodilo [číslo ze stránky: nejčastější den], nejvíc piv padlo [číslo ze stránky: měsíc s nejvíc pivy] a nejčastěji si lidi zapsali [číslo ze stránky: 1. pivo].
>
> Je tvoje hospoda v top 10? Celý přehled je na na-pivo.cz/pivni-rok-2026, odkaz máš v profilu.
>
> Svůj vlastní Pivní rok najdeš v appce v deníku. Na pivo je zdarma a bez reklam.
>
> #pivo #ceskepivo #hospoda #pivnirok

### TikTok, popisek k fotkám

> Kolik piv lidi od poloviny června zapsali v Na pivo a kde se pilo nejvíc. Je tvoje hospoda v top 10? Celé na na-pivo.cz/pivni-rok-2026 #pivo #hospoda #pivnirok

Jestli jde adresa v popisku TikToku rozkliknout a jestli účet smí mít odkaz v profilu, jsem neověřil. Zkontroluj to v účtu před vydáním.

### Facebook, post do skupin, kde to pravidla dovolí

> Ahoj, mám pro skupinu čísla, která by tu mohla zajímat. V appce Na pivo si lidi letos zapsali [číslo ze stránky: celkem zapsaných piv] piv a zapsané pivo má [číslo ze stránky: hospod se zapsaným pivem] hospod. Nejčastěji [číslo ze stránky: 1. pivo], na pivo se nejvíc chodilo [číslo ze stránky: nejčastější den] a nejvíc piv padlo [číslo ze stránky: měsíc s nejvíc pivy]. Je tam i top 10 měst a hospod a za kolik se pilo:
> https://na-pivo.cz/pivni-rok-2026
>
> Appka piva počítá od června, takže jde hlavně o druhou půlku roku. Jestli sem podobné věci nepatří, klidně to smažte.

Do skupiny města přidej jednu větu, jen když město na stránce je: "[číslo ze stránky: město] je mezi městy [číslo ze stránky: pořadí]. s [číslo ze stránky: počet piv města] pivy."

## 3. Tisková zpráva (koncept, do 1 500 znaků)

S vyplněnými čísly má kolem 1 400 znaků včetně mezer. Počítal jsem s čísly podobné délky, jako jsou dnes na homepage.

> **Pivní rok 2026: lidi v Na pivo zapsali [číslo ze stránky: celkem zapsaných piv] piv, nejčastěji [číslo ze stránky: 1. pivo]**
>
> Česká appka Na pivo zveřejnila Pivní rok 2026 celého Česka, roční přehled ze všech piv, která si v ní lidi zapsali. Appka piva počítá od poloviny června. Do [číslo ze stránky: datum posledního přepočtu] si [číslo ze stránky: lidí] lidí zapsalo [číslo ze stránky: celkem zapsaných piv] piv. Zapsané pivo má [číslo ze stránky: hospod] hospod. Průměrná výprava na pivo měla [číslo ze stránky: piva na jednu výpravu] piva.
>
> Na pivo se nejčastěji chodilo [číslo ze stránky: nejčastější den] a nejvíc piv padlo [číslo ze stránky: měsíc s nejvíc pivy]. Den s nejvíc pivy byl [číslo ze stránky: den s nejvíc pivy] s [číslo ze stránky: počet] pivy. Nejčastěji si lidi zapsali [číslo ze stránky: 1. pivo] ([číslo ze stránky: jeho počet] piv), po něm [číslo ze stránky: 2. pivo] a [číslo ze stránky: 3. pivo]. Nejvíc piv v hospodách padlo v [číslo ze stránky: první tři města]. Střední cena nejlevnějšího piva v hospodě byla k [číslo ze stránky: datum ceny] [číslo ze stránky: cena] Kč.
>
> "Kdo si piva zapisuje, chodí nejčastěji [číslo ze stránky: nejčastější den] a nejčastěji si dá [číslo ze stránky: 1. pivo]," uvádí Na pivo.
>
> Všechna čísla jsou souhrny přes všechny uživatele. Údaj o pivu, hospodě, městě nebo dni stránka ukáže, jen když za ním je aspoň 10 lidí a nikdo z nich nezapsal víc než třetinu. Do konce roku se čísla přepočítávají každé 3 hodiny, konečná se spočítají 2. ledna 2027 a potom zůstanou beze změny.
>
> Celý přehled s grafy a žebříčky: https://na-pivo.cz/pivni-rok-2026 (anglicky https://na-pivo.cz/en/beer-year-2026). Čísla můžete citovat s odkazem na stránku.
>
> Na pivo je pivní deníček pro iOS a Android. Pivo se zapíše jedním klepnutím u stolu, kompas ukáže nejbližší hospodu a parta vidí, kde kdo sedí. Appka je zdarma a bez reklam.
>
> Kontakt pro média: [e-mail za značku]

Citovatelná věta musí být fakt ze stránky. Kdyby čísla přinesla něco zajímavějšího, třeba den s nejvíc pivy na svátek, vyměň ji za ten fakt. Řádek s cenou vynech, když stránka ceny neukáže. Pro regionální redakce přidej větu o jejich městě nebo hospodách ze žebříčku.

## 4. Carousel ze screenshotů stránky

Každý snímek je výřez jednoho bloku stránky i s nadpisem, položený na plochu 1080 × 1350 (4:5) v barvě pozadí stránky. Stránka je tmavá, takže okraj splyne s výřezem. Nic se netočí ani nekreslí.

Postup: otevři na-pivo.cz/pivni-rok-2026 v anonymním okně telefonu, ať v hlavičce není přihlášený účet. Udělej screenshoty, každý blok ořízni po okraj a vlož na plochu (Canva, Figma nebo podobně). Pro TikTok stejné výřezy na plochu 1080 × 1920.

| # | Blok na stránce | Co je na snímku |
|---|---|---|
| 1 | obrázek pro sdílení a pod ním čárky z prvního bloku. Obrázek otevři přes adresu z `og:image` ve zdroji stránky (s `?v=`), holá adresa `og.png` může být až den stará z cache. Počet piv na obrázku porovnej se stránkou | "Kolik piv lidi zapsali v Na pivo" (do závěrečného přepočtu začíná "Průběžně:"), "Pivní rok 2026 celého Česka", žlutě [číslo ze stránky: celkem zapsaných piv] piv, pod tím [číslo ze stránky: lidí] lidí, [číslo ze stránky: výprav] výprav na pivo, [číslo ze stránky: hospod] hospod a adresa stránky. Pod obrázkem čárky jako na tácku s popiskem, při dnešním počtu "Jedna čárka za 1 000 piv" |
| 2 | Kdy se pilo, karta po dnech | "Na pivo nejčastěji [číslo ze stránky: nejčastější den]", sloupce Po až Ne s počtem výprav, nejsilnější den je zvýrazněný |
| 3 | karta po měsících a pod ní Den s nejvíc pivy | "Nejvíc piv padlo [číslo ze stránky: měsíc]", sloupce led až pro s počty, "Den s nejvíc pivy [číslo ze stránky: datum], [číslo ze stránky: počet] piv" |
| 4 | Co se pilo | "Nejčastěji zapsaná piva", až 10 řádků s počty |
| 5 | Kde se pilo, Města | až 10 měst s počtem piv v hospodách |
| 6 | Hospody | až 10 hospod s městem a počtem piv |
| 7 | Za kolik se pilo | "[číslo ze stránky: cena] Kč za nejlevnější pivo v hospodě", tři nejlevnější a tři nejdražší města |
| 8 | žlutý pruh "Udělej si svůj Pivní rok" | "Zapisuj piva v Na pivo a appka ti z nich složí tvůj rok", tlačítka App Store a Google Play |

Když stránka sekci s cenami neukáže, dej místo snímku 7 řádky z prvního bloku (lidé, výpravy, hospody, piva na jednu výpravu).

Žebříčky 4 až 6 mají až 10 řádků a na telefonu jsou vyšší než 4:5. Blok do plochy zmenši. Když bude text moc malý, ořízni na prvních 5 a zbytek nech jako důvod kliknout na odkaz.

## 5. Plán vydání

### Než cokoli vyjde

- Stránka potřebuje backend deploy z `dev`. Po deployi spočítá čísla worker. Jeho smyčka běží každých 5 minut a první výpočet proběhne hned, protože žádný uložený rok ještě není. Výjimka je první deploy mezi 1. 1. 4:00 a 2. 1. 4:00: tehdy se počítá až 2. 1. po 4:00, rovnou konečná čísla. Do té doby stránka ukazuje "Pivní rok se ještě počítá", vyhledávače ji nevidí a nemá obrázek pro sdílení. Nic nesdílej, dokud neukazuje čísla. Facebook a další si náhled odkazu ukládají.
- Vyplň zástupné údaje ve všech textech najednou ze stejného přepočtu. Starší post se pak od stránky mírně liší, proto texty říkají "stav k".
- Ke každému odkazu mimo Reddit a tiskovou zprávu přidej `?utm_campaign=` s názvem kanálu, třeba `pr26-ig`, `pr26-tiktok`, `pr26-fb`, `pr26-newsletter`. Webové statistiky Na pivo kampaň z adresy převezmou (malá písmena, číslice, tečka, pomlčka, podtržítko, nejvýš 48 znaků) a počítají zobrazení i kliknutí do obchodů. Reddit poznají podle odkazující domény, jen když ji prohlížeč předá, a r/czech od r/Prague nerozliší. Kdo chce subreddity rozlišit, dá i jim vlastní kampaň, třeba `pr26-rczech` a `pr26-rprague`. Tisková zpráva má čistý odkaz, ať ho novináři zkopírují beze smetí.
- Měřítko: noví uživatelé a aktivní pijáci za týden proti týdnu 7. až 13. 12.

### Den deploye

1. Pošli modmail moderátorům r/czech a r/Prague ze značkového účtu: krátce, co je stránka, že účet patří Na pivo a jestli smí datový post.
2. Instagram a TikTok: carousel s popisky. Facebooková stránka Na pivo, pokud existuje: odkaz s obrázkem pro sdílení.
3. Tisková zpráva pivním webům, které o tiskové zprávy stojí nebo je přebírají: pivni.info, ceskepivo-ceskezlato.cz, oPivě.cz. A Sdružení přátel piva.
4. Velká média (Blesk, Seznam Zprávy, Novinky, ČTK) jen když rozhodneš, kdo za Na pivo odpoví na dotazy. Bez toho je šance malá.
5. Večer post do r/czech, pokud moderátoři odpověděli kladně nebo pravidla post dovolují (pravidla si přečti ručně na old.reddit.com/r/czech/about/rules).

### Za 2 dny

1. r/Prague anglicky, pokud modmail dopadl dobře. Anglická média: Expats.cz, Prague Daily News, Brno Daily.
2. Regionální úhel: pro každé město ze žebříčku jedna věta do tiskové zprávy a poslat ji jeho Deníku, Drbně, PrahaIN nebo Ostravanu. r/brno jen když Brno na stránce je.
3. Instagram story se snímkem hospod a otázkou "Je tam tvoje hospoda?".
4. Tip newsletterům: Datažurnál, Pod čarou, Čtení na víkend, Deli.

### Mezi svátky (27. až 30. 12.)

1. Média v posledních letech psala sváteční čísla z hospod mezi 21. a 28. 12. Redakcím, které neodpověděly, pošli jednou krátké připomenutí s čerstvými čísly.
2. Instagram a TikTok: post se snímky 2 a 3 (dny a měsíce) a větou, že Pivní rok se uzavře v noci na 1. ledna a konečná čísla budou 2. ledna. Pro stávající uživatele: "Svůj Pivní rok máš v appce v deníku."
3. Facebookové skupiny, pokud za značku post udělá člověk z osobního profilu.

### 31. 12. až 2. 1.

Ověřeno v kódu: rok stránky končí 1. 1. 2027 ve 4:00 ráno, protože den na pivu začíná ve 4:00. Do té doby se čísla přepočítávají každé 3 hodiny. Celý Nový rok pak stránka ukazuje poslední průběžná čísla a nahoře píše, že konečná budou 2. ledna. Závěrečný přepočet proběhne jednou, 2. 1. 2027 po 4:00, a bude v něm celá silvestrovská noc i piva, která telefon bez signálu poslal až na Nový rok. Potom se čísla už nezmění, stránka zůstane na stejné adrese a v metodice se objeví "Rok skončil. Čísla jsem spočítal naposledy [datum a čas] a už se nemění." Do závěrečného přepočtu má i obrázek pro sdílení nad názvem slovo "Průběžně".

1. 31. 12.: Instagram story "poslední den Pivního roku" s aktuálním počtem piv.
2. 2. 1. po 4:00, až stránka ukáže "Rok skončil" a uběhne aspoň 20 minut (do té doby může náhled odkazu ukázat starý obrázek "Průběžně" a držet ho den): vyplň texty konečnými čísly. Na Instagramu a TikToku nový carousel "Konečná čísla Pivního roku 2026". Na Redditu jen úprava původního postu, žádný nový.
3. 4. 1. (pondělí): tisková zpráva s konečnými čísly médiím a pivním webům, které o ni stály. Větu o přepočítávání v ní nahraď větou "Čísla jsou konečná, spočítaná 2. ledna 2027."
4. 22. až 28. 1.: v tomhle týdnu v posledních dvou letech vycházela roční čísla gastra. Konečný Pivní rok se k nim hodí jako doplněk s novým úhlem (piva podle značek, dny v týdnu). Svaz pivovarů zveřejňuje roční spotřebu až na jaře (za rok 2025 to bylo 28. 4. 2026), do té doby čerstvá celostátní pivní čísla chybí.

## Co se ověřit nepodařilo

- Pravidla všech subredditů (Reddit blokuje automatické čtení). Ručně: old.reddit.com/r/czech/about/rules, /r/Prague/about/rules, /r/czechrepublic/about/rules, /r/brno/about/rules, /r/dataisbeautiful/about/rules.
- Jestli existují značkové účty Na pivo a značkový e-mail.
- Dnešní stav a pravidla facebookových skupin, protože Facebook chce přihlášení.
- Čtenost všech webů, kontakty iDNES.cz a iROZHLAS (weby blokují čtení).
- Odkazy a profily na TikToku a podmínky odkazu v profilu.

Zdroje k jednotlivým tvrzením jsou v průzkumech, které tenhle dokument shrnuje (Reddit, pivní komunita, média, 17. 12. 2026).
