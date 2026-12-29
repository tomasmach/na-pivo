# Na pivo — DESIGN

Platí pro nový vzhled v `src/newlook` a `app/nv`. Hodnoty se sem nekopírují:
barvy, písma a stíny jsou v `src/newlook/theme.ts`, pohyb v `src/newlook/motion.ts`,
komponenty v `src/newlook/components/`. Tady je jen to, co kód neřekne.

## Zjednodušení

Když je spor mezi „vypadá to líp“ a „je toho na obrazovce míň“, vyhrává míň.
Prázdnější plocha, ne chudší produkt.

1. **Jedna primární akce.** Na obrazovce svítí právě jedna věc, zbytek je tichý.
2. **Tři bloky nad ohybem, víc ne.** Zbytek patří níž, do sheetu nebo o obrazovku dál.
3. **Jedna cesta k jedné věci.** Když přidáváš vstupní bod, nejdřív řekni, který
   existující rušíš.
4. **Okrajové akce do jednoho `…`.** Ne do hlavičky, karty ani plovoucí pilulky.
5. **Zruš dekoraci, která nic neříká.** Záře na pozadí, rámečky kolem rámečků,
   emoji v chromu, ikona u každého řádku.
6. **Slučuj sekce**, které člověk čte jako jednu věc.

Funkce se smí přestěhovat, ne potichu zmizet. Každý přesun vypiš v reportu jako
„odkud → kam“.

## Barva, plochy a sklo

- Jen tmavý režim. Barvy jen z `C`, žádný hex v obrazovce.
- **Plná žlutá plocha je v obsahu obrazovky nejvýš jednou** (`Button` s
  `kind="primary"`). Čtecí obrazovka nemusí mít žádnou. Žlutá v liště tabů se
  počítá zvlášť. Žlutý text nebo ikona patří aktivnímu stavu a akcentované akci.
- **Velká čísla jsou bílá**, ne žlutá.
- Průhlednost patří do barvy (alfa tokeny v `C`), ne `opacity` na kontejner, který
  zprůhlední i text.
- Žádný glow, halo ani plošný gradient přes obrazovku. Hranu u chromu řeší
  `TopFade` a `BottomFade`.
- **Sklo je chrome, ne obsah.** Lišta tabů a plovoucí ovládání, nikdy karta,
  plocha pod číslem ani primární tlačítko. Sklo se kreslí jen přes `Glass` a
  `GlassButton` z `chrome.tsx`, které mají plnou plochu pro zařízení bez Liquid
  Glass. Sklo se samo nehýbe a není interaktivní, aby se pod prstem nevlnilo.

## Rozvržení

- Na jedné úrovni smí mít `flex: 1` nejvýš jeden prvek. Ostatní mají pevnou výšku
  nebo `flexShrink: 1`.
- Velký prvek se dimenzuje z kontejneru (`onLayout`), čísla přes
  `adjustsFontSizeToFit` a `minimumFontScale`. Nikdy nepřeteče.
- Dlouhý název: `numberOfLines={1}` a `flexShrink: 1` na textu nebo obalu. Bez
  `flexShrink` vytlačí sousedy z obrazovky.
- Layout neskáče. Podmíněný prvek nad tlačítkem má pevnou výšku slotu, načítání drží
  výšku výsledku.
- **Procentní `maxHeight` na rodiči s výškou `auto` Yoga potichu zahodí.** Karta pak
  roste přes obrazovku a `ScrollView` v ní nescrolluje. Procento dej na prvek, jehož
  rodič má určitou výšku, kartě `flexShrink: 1`.

## Sheety, dialogy, toasty

Používej `Sheet`, `DialogHost`, `ToastHost` a `ButtonPair` z `overlays.tsx`.

- Krátký sheet obepíná obsah. `minHeight` jen pro pracovní plochu (mapa, editor).
- **Jeden záměr na sheet.** Sheet, který přidává, neubírá, a naopak. Pojmenuj ho
  slovesem nebo otázkou. Akci opačného směru dej do druhého sheetu. Po třech pivech
  člověk nečte a „+“ vedle „−“ je chybný tap.
- Výjimka: řádky „Dnešní piva“ na počítadle nejsou sheet. Mají „−“, počet a „+“.
  Plus zapíše stejný nápoj bez otázky, minus ubere poslední zápis a u posledního
  kusu se zeptá dialogem, protože po zmizení řádku najede pod prst další nápoj.

## Pohyb

Nový vzhled se nehoupe: žádná pružina, bounce, elastic, back easing ani zvětšení.
Trvání, křivky a hotové animace bere z `motion.ts` (`DURATION`, `EASE_ENTER`,
`EASE_EXIT`, `enter`, `exit`, `fadeIn`, `riseIn`, `layoutMove`, `useKeyboardLift`).
Hýbe se průhlednost a malé posuny. Celá plocha jede jen u sheetu.

**Žádné smyčkové animace.** Bublinky, pulzování ani dýchající ikona. Pohyb je jen
reakce na tap, příchod nového záznamu a čekání na skutečný stav, které skončí se
stavem.

- **Sheet** vyjede zespoda se závojem a zavře se stejnou cestou, routa sama nic
  neanimuje. Výměna obsahu na stejné routě se prolne na místě.
- **Stisk** dělá `Press`: ztlumí a lehce zmenší na UI vlákně, layout se nehne.
  Vlastní stisk nestav.
- **Změna hodnoty** se prolne na místě. Při otevření obrazovky se nic neanimuje.
- **Piny na mapě** jsou jediný delší let: pin doletí do bubliny nebo z ní vyletí,
  aby bylo vidět, kam hospoda zmizela. Pin bez bubliny se prolne na místě.
- **Omezit pohyb:** posuny odpadnou, krátká prolnutí zůstanou, stisk jen ztlumí,
  haptika zůstává. Sheet a tlačítko dál jedou s klávesnicí, aby je nezakryla.
- Nativní chování platformy (gumový okraj, přechody stacku) zůstává.

**Výjimka: Pivní rok** (`src/newlook/screens/wrapped/`). Každá karta je jedna věc
z hospody (tácek s čárkami, týden z tácků, štít, tabule, sklenice s cejchem, rezervace,
účtenka, etiketa) na plné žluté nebo černé ploše, s kresbou v tiskovém stylu a písmem
Sofia Sans Extra Condensed, Sofia Sans Bold a Caveat jako zbytek appky. Karta má jeden nástup při příchodu, nejvýš
2 s, a pak stojí. Další karta se přes předchozí načepuje zespodu s pěnou (0,56 s),
zpět jen prolne. Při omezeném pohybu je karta hned hotová, načepování nahradí
prolnutí a haptika ťukne jednou. Návrh, data a texty jsou v
`docs/wrapped-2026/README.md`.

## Kresba a ikony

- Kresba musí nést data. Nejdřív skutečná věc (mapa, velké číslo), kreslí se jen
  to, co se jinak přečíst nedá: směr na ciferníku (`Dial.tsx`), odznaky.
- Co jde říct číslem, řekne se číslem. Prstenec ani gauge číslo nenahrazuje.
- Kresba je vektor (`react-native-svg`), barvy z `C`, reaguje na data, ne na čas,
  a dekorativní kresba je skrytá před čtečkou.
- Ikony jsou jen Lucide přes `Icon`. Ikona musí něco rozlišovat. V titulku detailu
  většinou nepatří.

## Přístupnost

- Dotykový cíl aspoň 44 pt. Menší vizuál doplň `hitSlop`.
- Každý `Press` má `accessibilityRole` a label, který říká, co se stane. Neinteraktivní
  karta má roli `text`. Skryté gesto (long press) potřebuje `accessibilityHint`.
- Ozdobné vrstvy: `accessibilityElementsHidden`, `importantForAccessibility="no"`,
  `pointerEvents="none"`.
- Text jde přes `T` a `D` z `ui.tsx`, které omezují zvětšení písma. Holý `Text` musí
  mít `maxFontSizeMultiplier`.

## Texty

UI tyká, mluví lidsky a lehce vtipně, autor píše v první osobě. Pivo se čepuje,
netočí (hospoda ale klidně „točí Plzeň“). Text přesně popisuje akci a nemění fakta
ani čísla. Slovesa bez rodu („Zapiš“, ne „zapsal jsi“),
label tlačítka říká výsledek tapu („Ještě jedno“, ne „Přidat položku“), žádné emoji
v UI. Chyba mluví hospodsky a bez omluv („nedotáhlo se“). Prázdný stav je jedna
věta a jedna akce, ne „0 výsledků“.

## Antipatterns

Tohle už jednou bylo a bylo zabito, spolu s glow, smyčkami a ukazateli výše:

1. Obrazovka se otevře na filtru nebo pickeru místo na odpovědi. Pořadí je čísla,
   tvar čísel, ovladač.
2. Řada soupeřících akčních pilulek pod obsahem. Filtrační chipy nad seznamem jsou
   v pořádku, filtrují tentýž seznam.
3. Falešný skeleton bez skutečného čekání.
4. Dvě nabídky najednou. Vždycky jedna, vybraná prioritou.
5. Rámeček na rámečku. Co nemusí být ohraničené, je jen glyf nebo text.
6. Nový vzor kvůli jedné obrazovce.

## Produktová pravidla obrazovek

- **Kompas** se na telefonu otevírá na mapě s živým ciferníkem v rohu a kartou
  cílové hospody dole. Klepnutí na ciferník otevře kompas přes celou obrazovku.
  Tajná hospoda nemá na mapě zvýrazněný pin ani čáru, čára by mířila na její pin.
- **Cizí profil** je stejná obrazovka jako tvoje. Nemá sérii ani rekordy a
  statistiky jsou jen agregáty: „12 hospod“ ano, seznam kterých dvanáct ne.
- **Souboj** je já proti jednomu parťákovi, nikdy tabulka party. Nikde není vítěz
  ani celkové skóre, každý řádek říká jen, kdo vede v něm. Kdo nesdílí pití, souboj
  nemá a obrazovka nekreslí nuly. Útrata se ukáže, jen když ji zapnuli oba, a
  chybějící ceny nejsou nula.
- **Žebříček party** řadí mě a přijaté kamarády podle piv, hospod a mapování. Kdo
  pití nesdílí, je v něm bez čísel a bez pořadí.
- **Domluva** je jedna na cinknutí nebo plán a čtou ji všichni pozvaní, i když spolu
  v partě nejsou. Kdo odpověděl Možná nebo Nemůžu, ví dál jen hostitel. Končí
  s cinknutím a cinknutí z jiné hospody začíná novou. Číslo u Party počítá nové zprávy
  a žádosti, ostatní novinky jsou jen tečka.
- **iPhone Duo** (`src/newlook/duo/`): navigace a akce stránky stojí ve sloupci
  u hodin, kniha dělí tab v ohybu na obrazovku a její dvojče. Pravá půlka je tichá:
  jantarové tlačítko je v ní šedé, výběr vlevo nese `C.yellowSoft`.
- **Android Live Activity** je trvalá notifikace. Systémový Live Update nežádá,
  Android ho dá jen své šabloně, která vypadá jako cizí appka. Odpočet nemá,
  překreslení po odjezdu je jen nepřesný alarm.
- **Web** má plnou jantarovou plochu jednou na stránce. Chybějící díl přidej jako
  partial do `backend/pubs/templates/web/components/`, ne do šablony stránky.
  Ukáže je `/_komponenty`.

## Co nedělat

- **Světlý režim.** Odložený vědomě, zdvojil by práci na každé obrazovce.
- **Cokoliv, co radí, kdy jde řídit.** Odhad promile jen jako odhad
  ([alcohol-estimate](docs/decisions/alcohol-estimate.md)).
- **Vítěz hry na pití.** Hra na pití nikoho nekorunuje
  ([party-games](docs/decisions/party-games.md)).

## Otevřená rozhodnutí

- **Auto-friendship.** Doporučení: auto-návrh, ne automatická vazba. Sedět s někým
  v hospodě není souhlas s trvalou vazbou.
