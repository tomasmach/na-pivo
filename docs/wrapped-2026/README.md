# Wrapped 2026 · Jeden večer v hospodě

Roční shrnutí piv zapsaných v Na pivo. Prochází se po kartách jako Instagram stories a každá karta jde sdílet jako obrázek do story 1080 × 1920. Poslední karta má sdílení přímo na sobě, ostatní přes ikonu sdílení v liště. Data máme od 14. 6. 2026, kdy přibylo počítadlo.

Zdrojový návrh je rám `Wrapped 2026 · finál` v `na-pivo-redesign.pen`. Starší kola jsou na stránce `Wrapped · archiv` a neplatí. Návrh má ještě původní písma Archivo Black a Space Mono, platí písma z tabulky v sekci Barvy a písmo.

Každá karta je jedna věc z hospody a jednou se pohne tak, jak se ta věc hýbe doopravdy. Pak stojí.

| # | Karta | Předmět | Plocha | Obrázek |
|---|---|---|---|---|
| 1 | Celkem | tácek s čárkami | žlutá | [01](screens/01-celkem.jpg) |
| 2 | Večery | týden z tácků | černá | [02](screens/02-vecery.jpg) |
| 3 | Hospoda | vývěsní štít a vchod | žlutá | [03](screens/03-hospoda.jpg) |
| 4 | Pivo | křídová tabule | tabule | [04](screens/04-pivo.jpg) |
| 4b | Ty a ostatní | sklenice zblízka s cejchem | žlutá | |
| 5 | Parta | cedulka Rezervováno | černá | [05](screens/05-parta.jpg) |
| 6 | Nejsilnější večer | účtenka z té noci | žlutá | [06](screens/06-nejsilnejsi-vecer.jpg) |
| 7 | Typ a sdílení | sběratelská etiketa | černá | [07](screens/07-typ-a-sdileni.jpg) |

Krajní případy jsou v `screens/krajni-*.jpg`, rok se 3 pivy v `screens/3-piva-*.jpg`, obrázky do story všech sedmi typů v `share/` (1080 × 1920).

## Kde se otevře

V deníku je v pohledu Rok 2026 žluté tlačítko `Pivní rok 2026` a zůstane tam natrvalo. V profilu je nad odznaky žlutá karta přes celou šířku jako zmenšená první karta: `PIVNÍ ROK 2026` v Sofia Sans Extra Condensed, vedle čárky z tácku podle počtu piv a šipka. Karta v profilu je do 31. 12. 2026 včetně podle hodin telefonu. Tlačítko i karta se ukážou, jen když má člověk aspoň jedno pivo.

Jednou se Pivní rok otevře sám. Při spuštění appky ho telefon na pozadí načte a otevře ho přes tab, až nebude otevřené jiné okno při spuštění (dopis, připomínky, přezdívka) a až budou mít data aspoň jedno pivo. Bez internetu nebo s prázdným rokem se sám neotevře a zkusí to při dalším spuštění. V první relaci po instalaci počká na další spuštění. Po 31. 12. 2026 se už sám neotevře. Za viděný se počítá, jakmile se ukážou karty, ať už ho člověk otevřel sám z deníku nebo profilu, nebo se otevřel sám. Pak už se sám neotevře.

## Kdy se karta ukáže

Karta se ukáže, jen když na ni má člověk data. Wrapped má proto 2 až 8 karet a lišta stories má tolik segmentů, kolik karet člověk uvidí. Číslo etikety na kartě 7 (`Č. 8/8`, `Č. 2/2`) odpovídá pořadí a počtu karet.

| # | Podmínka | Data |
|---|---|---|
| 1 | vždy | počet piv, litry, útrata (jen když má člověk zapsané ceny), u roku do 4 piv datum a hospoda, pokud byla všechna piva jeden večer v jedné hospodě |
| 2 | aspoň 3 večery | počet večerů, počet večerů po dnech týdne, nejčastější den, měsíc s nejvíc pivy |
| 3 | nejčastější hospoda aspoň 2 večery | název hospody, večery v ní, večery celkem, počet hospod, počet měst |
| 4 | aspoň 5 piv | nejčastější pivo a jeho počet, celkem piv, další druhy s počty (nejvýš 2 řádky, zbytek jako „N dalších druhů“) |
| 5 | aspoň 1 večer s kamarádem ve stejné hospodě | kamarád s nejvíc společnými večery, počet těch večerů |
| 4b | v top 25 % podle počtu piv mezi aspoň 100 lidmi | podíl („top 5 %“), počet lidí, počet piv |
| 6 | aspoň 3 večery | večer s nejvíc pivy: datum, hospoda, počet piv |
| 7 | vždy | typ, piv, večerů, hospoda a pivo z karet 3 a 4, když se ukázaly |

Útratu, časy a délku večera karty neukazují, kromě útraty na kartě 1. Data na ně jsou nespolehlivá.

## Barvy a písmo

| Token | Hodnota | Použití |
|---|---|---|
| žlutá | `#FFC400` (`C.yellow` v `src/newlook/theme.ts`) | plochy karet 1, 3, 6, etiketa, zvýraznění |
| inkoust | `#0A0A0A` | text a kresby na žluté, plocha karet 2, 5, 7 |
| papír | `#F7F7F2` | text na černé, cedulka, tácky na kartě 2 |
| účtenka | `#F3EFE6` s textem `#1A1712` | karta 6 |
| křída | `#F2F0EA` | text na tabuli |

| Písmo | Řez | Kde |
|---|---|---|
| Sofia Sans Extra Condensed | ExtraBold | velká čísla, titulky, etiketa |
| Sofia Sans | Bold | nadpis karty, fakta, tabulka na etiketě |
| Sofia Sans | SemiBold | lišta stories a tlačítka |
| Caveat | Bold | tabule na kartě 4 |

Wrapped používá stejná písma jako zbytek appky (`DISPLAY_FONT`, `font` a `HAND_FONT` v `src/newlook/theme.ts`).

Nadpis každé karty je Sofia Sans Bold 14, proložení 2, velkými písmeny: `LETOS MÁŠ V NA PIVO`, `TVOJE VEČERY`, `TVOJE HOSPODA`, `TVOJE PIVO`, `TVOJE PARTA`, `TVŮJ NEJSILNĚJŠÍ VEČER`, `TVŮJ TYP`. Na žluté je inkoustový, na černé žlutý.

Karta má plnou výšku obrazovky. Pod status barem je lišta stories (segmenty 3 bodů, mezera 4, název „Pivní rok 2026“, křížek) a obsah s okraji 20 bodů po stranách, 22 nahoře a 34 dole. Na žlutých kartách je status bar, lišta i křížek inkoustové.

## Karty

### 1 · Celkem

- Přes celou žlutou plochu jdou čárky jako na tácku od výčepního: čtyři svislé a pátá přes ně. Kreslí se z dat, ne z obrázku. Algoritmus je v `na-pivo-redesign.pen` jako skript `wrapped/tally.js`: skupiny po pěti v mřížce, sloupců `ceil(sqrt(skupin × 1,6))`, lehce náhodné natočení a posuny se stabilním seedem, tloušťka tahu klesá s počtem.
- Pod čárkami je počet piv v Sofia Sans Extra Condensed (260 bodů pro 1 až 2 číslice, 200 pro 3) a jednotka `PIV` / `PIVA` 44 bodů. Velikost čísla se řídí šířkou, nikdy se nezalomí.
- Linka 3 body a fakta v Sofia Sans Bold: `ZHRUBA 7,5 LITRU.` a `ZA PIVO ASI 740 KČ.` Druhý řádek jen se zapsanými cenami.
- Do 4 piv: velké čárky přes celou plochu a místo litrů `VŠECHNA 12. ZÁŘÍ V LOKÁLU.`, pokud to platí.
- 312 piv: čárky vytvoří hustou zeď, číslo 200 bodů.

### 2 · Večery

- Obří počet večerů žlutě (250 bodů pro 1 číslici, 200 pro 2, 150 pro 3), pod ním `VEČERY NA PIVU` / `VEČERŮ NA PIVU` 36.
- Graf týdne: 7 sloupců Po až Ne, každý večer je jeden tácek (kruh) ve sloupci svého dne, zdola nahoru. Nejčastější den je žlutý, ostatní papírové. Prázdný den má čárkovaný obrys. Průměr tácku je nejvýš 44 bodů a zmenšuje se tak, aby nejvyšší sloupec vyplnil výšku grafu.
- Pod grafem `Nejčastěji v pátek.` 28 a `NEJVÍC PIV PADLO V ŘÍJNU.` Sofia Sans Bold.

### 3 · Hospoda

- Černý štít s názvem hospody žlutě, 46 bodů pro krátké názvy, 22 pro dlouhé. Natočený o −2°, zalamuje se po slovech.
- Pod ním kresba vchodu do hospody (`assets/images/wrapped/hospoda-vchod.png`).
- Dole `3 večery ze 4.` 64 a `CELKEM 5 HOSPOD VE 2 MĚSTECH.` Sofia Sans Bold.

### 4 · Pivo

- Plocha je textura tabule (`assets/images/wrapped/tabule.jpg`) s 25% černým závojem.
- Název piva křídou (Caveat Bold 104, u dlouhých názvů 50) a žluté podtržení křídou.
- `11` Caveat 200 žlutě a vedle `z 15 piv`.
- Dole nápojový lístek: `K tomu:` a řádky „pivo · tečky · počet ×“. Nejvýš 2 další piva, zbytek jako `36 dalších druhů … 38×`.

### 5 · Parta

- Papírová cedulka `REZERVOVÁNO` (30), jméno `S Honzou` (40), žlutě podložené `3 večery` (54) a `ve stejné hospodě.` Sofia Sans Bold 17.
- Pod cedulkou žlutá kresba prázdného stolu pro dva (`assets/images/wrapped/stul-pro-dva-zluty.png`) a na něm dva žluté půllitry (`assets/images/wrapped/pullitr-zluty.png`, druhý zrcadlený).
- Jméno se ukazuje v 7. pádě („S Honzou“). Když tvar neumíme spolehlivě vytvořit, napíšeme `Ty a Honza`. Vokativ nepoužíváme.
- Dlouhé jméno se na cedulce zalomí po slovech a kresba stolu se zmenší.

### 6 · Nejsilnější večer

- Účtenka z termopapíru se zubatým spodním okrajem a stínem: název hospody, datum, řádek `PIVO 6×` a velké `6 PIV`.
- Pod účtenkou inkoustový rastr. Kreslí se kódem (`Halftone` v `src/newlook/screens/wrapped/parts.tsx`): řady teček, které ke spodku rostou.
- Dlouhý název hospody se zalomí v hlavičce účtenky.

### 7 · Typ a sdílení

- Pod náhledem obrázku je žluté tlačítko `Sdílet do story`, pod ním `Uložit obrázek` a na iOS ještě `Poslat jinam`.
- Obrázek do story je etiketa 1080 × 1920: hlavička `PIVNÍ ROK 2026` a `Č. 7/7`, `MŮJ TYP`, název typu přes celou šířku etikety (velikost podle délky názvu), heslo, kresba typu nad rastrem, tabulka `PIV`, `VEČERŮ`, `HOSPODA`, `PIVO` a pata `NA PIVO` / `na-pivo.cz/rok` (anglicky `na-pivo.cz/year`). Řádky hospoda a pivo chybí, když karta 3 nebo 4 chyběla.
- Na iOS vložíš do story obrázek ze schránky. Přes "Poslat jinam" na iOS a systémové sdílení na Androidu předá appka obrázek i text s odkazem. Cílová aplikace může text vynechat. Všechny karty jde uložit do Fotek.
- Odkazy `/rok` a `/year` otevřou český nebo anglický web s kampaní `beer-year`. Web nečte osobní výsledky. Každý pokus o sdílení zaznamená appka jako `ui_interaction` s `target=beer_year_share`, `action=share` a `mode=image`. Uložení obrázku se nepočítá.
- Karty 1 až 6 sdílí ikona v liště. Otevře sheet s náhledem obrázku 1080 × 1920: hotová karta bez animace, nahoře `PIVNÍ ROK 2026` a `NA PIVO`, dole stejná adresa jako na etiketě, okraje mimo pruhy, které v story zakrývá Instagram.

## Typy

Každý dostane právě jeden typ. Kresby jsou v `assets/images/wrapped/typ-*.png`, hotové obrázky v `share/`.

| Typ | Heslo | Kresba |
|---|---|---|
| Na jedno (do 4 piv) | Tentokrát to fakt platilo. | malé pivo na tácku |
| Parťák | Na pivo nikdy sólo. | dva půllitry |
| Objevitel | Půl města znáš od výčepu. | kompas na mapě |
| Ochutnávač | Na jedné značce tě nikdo neudrží. | degustační prkénko |
| Štamgast | Věrnost se cení. Hlavně u výčepu. | korbel na háčku |
| Klasik | Proč měnit, co funguje. | plzeňská sklenice |
| Pohodář | Pivo, když se hodí. Bez stresu. | lehátko s půllitrem |

Zadání určuje jen hranici pro Na jedno a přibližné zastoupení (Parťák asi třetina, Na jedno a Štamgast každý asi pětina). Přesná pravidla pro ostatní typy zatím nejsou.

## Pohyb

Každá karta má jeden nástup při příchodu a pak stojí. Žádná smyčka, žádné poskakování. Další karta přijde na ťuknutí vpravo nebo sama po 7 s, předchozí na ťuknutí vlevo, podržení stories pozastaví a schová lištu. Při omezeném pohybu je karta hned v konečném stavu a haptika ťukne jednou. Nástup je výjimka z §10 DESIGN.md, viz sekce Wrapped 2026 tamtéž.

Další karta se načepuje přes předchozí: její plocha stoupá zespodu jako pivo do sklenice, s bublinkami a rostoucí pěnou nahoře, za 0,56 s. Lišta stories je součástí karty, takže se přebarví přesně tam, kudy projde pěna. Nástup karty začne, jakmile pivo dosáhne nahoru. První karta se načepuje do černé obrazovky. Zpět a opakování první karty jen prolnou. Při omezeném pohybu se načepování nahradí prolnutím.

Nadpis každé karty se vypíše jako na psacím stroji za blokovým kurzorem. Obsah karty při nástupu lehce couvne z přiblížení 1,05 na 1.

| # | Nástup |
|---|---|
| 1 | Čárky se kreslí jedna po druhé, číslo roste s nimi. Čárka 50 ms s krátkým cvaknutím. U stovek piv po pětkách, celé nejvýš 2 s. Po poslední čárce číslo dopadne s úderem a tácek se otřese. |
| 2 | Tácky se převracejí ve vzduchu a dopadají do sloupců den po dni zdola nahoru. Nejčastější den přijde poslední a žlutý, jeho poslední tácek pošle po stole kruh a číslo dopadne. |
| 3 | Štít spadne na řetězech, řetězy ho chytí a obrazovka sebou trhne, jednou se zhoupne a usadí. Pak vystoupí vchod a slovo po slově se zespoda vysune počet večerů. |
| 4 | Název piva se napíše křídou, z křídy se práší, a podtrhne se. Pak se dopíše počet a zbytek lístku. |
| 5 | Cedulka se postaví a zvýrazňovač podtrhne počet večerů. Na stůl přijedou z boků dva půllitry, nakloní se k sobě, ťuknou si a vystříkne pivo s pěnou. |
| 4b | Cejch se přetáhne zleva doprava přes celou kartu, pod ním vystoupají bublinky a podíl vypadne zpod pěny a dopadne na cejch s úderem. |
| 6 | Účtenka vyjede z pokladny shora po krátkých posunech jako z tiskárny a chvěje se s ní, utrhne se s cuknutím a velké číslo se dotiskne naposled. |
| 7 | Etiketa se plácne na obrazovku jako nálepka, obrazovka sebou trhne, od krajů odletí prach a etiketou jednou přejede odlesk. |

Časování a easing berou tokeny z `src/newlook/motion.ts`, kde to jde.

## Ty a ostatní

Pivní rok porovnává člověka se všemi, kdo letos zapsali aspoň jedno započítané pivo. Ukáže jen podíl lidí („top 5 %“) a jejich počet, nikdy čísla, jména ani účty ostatních. Podíl počítá všechny, kdo dosáhli aspoň stejného čísla, takže věta "tolik večerů má jen 5 % pivařů" platí i při shodě. Porovnání se ukáže, jen když chválí: člověk je v top 25 % a skupina má aspoň 100 lidí (hospoda aspoň 30). Podíl se zaokrouhluje vždy nahoru, pod 1 % na desetiny („top 0,4 %“).

| Kde | Co se porovnává | Podoba |
|---|---|---|
| karta 4b | počet piv | velké „TOP 6 %“ nad cejchem, pod ním „POD ČÁROU 94 % PIVAŘŮ“, „Natočeno nad cejch.“ |
| karta 2 | počet večerů | žlutý řádek strojopisem pod měsícem |
| karta 3 | večery v nejčastější hospodě mezi jejími hosty | řádek strojopisem pod počtem hospod |
| karta 6 | nejvíc piv za večer | řádek „POŘADÍ“ na účtence |
| etiketa | počet piv | řádek „POŘADÍ“ v tabulce |

Worker na serveru nejvýš jednou za hodinu přepočítá, kolik lidí dosáhlo které hodnoty, a uloží jen tyhle počty do tabulky `WrappedRank`. Otevření Pivního roku tak čte pár řádků a neprochází data všech. Účty čekající na smazání se nepočítají. Než worker po nasazení poprvé doběhne, má `compare` všechny hodnoty `null`. Pole `compare` v odpovědi je navíc; appky bez něj ho ignorují a server bez něj vrací `null`.

## Zvuk

Pod stories hraje pomalá polka s harmonikou a dechy jako z jukeboxu v rohu hospody. Rozezní se za 1,5 s s první kartou, hraje dokola a při zavření stories utichne. Hraje i v tichém režimu telefonu. Tlačítko s reproduktorem v liště ji ztlumí a ztlumení platí do restartu appky. Hudbu, kterou člověk zrovna poslouchá v jiné appce, nezastaví a hraje přes ni. Nezávisí na nastavení zvuků v appce, které je ve výchozím stavu vypnuté a řídí jen cinknutí při příchodu do hospody.

Pohyby mají zvukové efekty, které padnou na stejný okamžik jako pohyb a haptika. Ztlumení v liště ztlumí hudbu i efekty. Při omezeném pohybu karta stojí hned hotová a efekty nehrají.

| Pohyb | Efekt | Zdroj (Freesound, CC0) |
|---|---|---|
| načepování karty | pivo z kohoutu | [428334](https://freesound.org/s/428334/) zembacraftworks |
| 1 čárky, číslo | fixa po papíru, půllitr o stůl | [337088](https://freesound.org/s/337088/) Anthousai, [454222](https://freesound.org/s/454222/) kyles |
| 2 tácky, poslední tácek | ťuknutí do kartonu (nejvýš 14), půllitr o stůl | [364932](https://freesound.org/s/364932/) newagesoup, 454222 |
| 3 štít na řetězech | řetězy | [263619](https://freesound.org/s/263619/) zaneclampett |
| 4 tabule | křída | [398491](https://freesound.org/s/398491/) Anthousai |
| 5 cedulka, půllitry | ťuknutí do kartonu, přiťuknutí sklenic | 364932, [673315](https://freesound.org/s/673315/) Dentrabert |
| 6 účtenka | tiskárna účtenek, utržení papíru | [210094](https://freesound.org/s/210094/) Soundscape_Leupha, [181773](https://freesound.org/s/181773/) keweldog |
| 7 etiketa | plácnutí novin | [67040](https://freesound.org/s/67040/) waterboy920 |

Efekty jsou výřezy z náhledů na Freesoundu, mono, AAC 64 kb/s, každý pod 1,2 s, dohromady 92 kB. Křída a fixa jsou odšuměné, protože jsou nahrané potichu.

## Texty

Texty jsou bez rodu („máš 15 piv“, ne „vypil jsi“). Čeština skloňuje podle čísla, plurály jdou přes `plural(...)`. Angličtina je návrh, bez pomlček typu em dash.

| Klíč | cs | en |
|---|---|---|
| storiesTitle | Pivní rok 2026 | Beer year 2026 |
| total.kicker | LETOS MÁŠ V NA PIVO | THIS YEAR IN NA PIVO |
| total.liters | ZHRUBA {liters} LITRU. | ABOUT {liters} LITRES. |
| total.spend | ZA PIVO ASI {czk} KČ. | ABOUT {czk} CZK ON BEER. |
| total.oneNight | VŠECHNA {date} V {pub}. | ALL ON {date} AT {pub}. |
| evenings.kicker | TVOJE VEČERY | YOUR NIGHTS |
| evenings.title | VEČERY NA PIVU | NIGHTS OUT |
| evenings.day | Nejčastěji v {den}. | Mostly on {day}s. |
| evenings.month | NEJVÍC PIV PADLO V {měsíc}. | MOST BEERS IN {month}. |
| pub.kicker | TVOJE HOSPODA | YOUR PUB |
| pub.share | {n} večery ze {total}. | {n} of {total} nights. |
| pub.all | CELKEM {pubs} HOSPOD VE {cities} MĚSTECH. | {pubs} PUBS IN {cities} CITIES. |
| beer.kicker | TVOJE PIVO | YOUR BEER |
| beer.of | z {total} piv | of {total} beers |
| beer.more | K tomu: | Plus: |
| beer.rest | {n} dalších druhů | {n} more kinds |
| crew.kicker | TVOJE PARTA | YOUR CREW |
| crew.reserved | REZERVOVÁNO | RESERVED |
| crew.with | S {jméno} | With {name} |
| crew.samePub | ve stejné hospodě. | at the same pub. |
| night.kicker | TVŮJ NEJSILNĚJŠÍ VEČER | YOUR BIGGEST NIGHT |
| type.kicker | TVŮJ TYP | YOUR TYPE |
| type.label | MŮJ TYP | MY TYPE |
| compare.kicker | TY A OSTATNÍ | YOU VS EVERYONE |
| compare.title | Natočeno nad cejch. | Poured past the line. |
| compare.beers | {n} PIV TĚ ŘADÍ MEZI {top} NEJPILNĚJŠÍCH ZE {people} PIVAŘŮ. | {n} BEERS PUT YOU IN THE TOP {top} OF {people} BEER LOVERS. |
| compare.evenings | TOLIK VEČERŮ MÁ JEN {top} PIVAŘŮ. | ONLY {top} OF BEER LOVERS HAD THIS MANY NIGHTS OUT. |
| compare.pub | TAK ČASTO SEM CHODÍ JEN {top} HOSTŮ. | ONLY {top} OF ITS GUESTS CAME THIS OFTEN. |
| compare.below | POD ČÁROU {podíl} % PIVAŘŮ | {share}% OF BEER LOVERS BELOW THE LINE |
| compare.rank | POŘADÍ | RANK |
| compare.top | TOP {top} | TOP {top} |
| share.story | Sdílet do story | Share to story |
| share.save | Uložit obrázek | Save image |

Anglické názvy typů a hesla zatím nemáme.

## Assety

| Soubor | Rozměr | Použití |
|---|---|---|
| `assets/images/wrapped/hospoda-vchod.png` | 990 × 765 | karta 3 |
| `assets/images/wrapped/tabule.jpg` | 800 × 1200 | karta 4 |
| `assets/images/wrapped/stul-pro-dva-zluty.png` | 957 × 740 | karta 5 |
| `assets/images/wrapped/pullitr-zluty.png` | 300 × 330 | karta 5 |
| `assets/images/wrapped/typ-*.png` | 660 × 540, prkénko 924 × 756 | etiketa typu |
| `assets/sounds/wrapped/slow-tempo-polka.m4a` | 97,6 s, stereo, 44,1 kHz, AAC 80 kb/s | hudba pod stories |
| `assets/sounds/wrapped/{cepovani,fixa,bouchnuti,tacek,retez,krida,tuknuti,tiskarna,trhnuti,placnuti}.m4a` | do 1,2 s, mono, AAC 64 kb/s | efekty, viz Zvuk |

Hudba je "Slow Tempo Polka Instrumental Tune" od NickPanek z Pixabay, https://pixabay.com/music/polka-slow-tempo-polka-instrumental-tune-253961/. Je pod Pixabay Content License: zdarma i komerčně, bez uvedení autora, ale ne jako samostatný soubor ke stažení. Pixabay ji označuje jako vygenerovanou s pomocí AI. Úprava: ořez na 97,6 s před závěrečné ticho, hlasitost −16 LUFS, doznění 0,4 s.

Kresby jsou černé s bílými místy (pěna) na průhledném pozadí, v trojnásobném rozlišení, bez poloprůhledného okraje. Kresba stolu a půllitru na kartě 5 je žlutá. Sada je vygenerovaná znovu 3. 12. 2026 jedním stylem (dřevoryt s rastrem).
