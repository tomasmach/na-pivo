/**
 * Czech UI strings. Source of truth for every user-facing word in the app.
 * Structured by screen/component so adding a second locale later is trivial.
 */

import { czechPlural } from './plural';
import type { OutsidePlaceContext, ServingType } from '@/drinks/drinkTypes';
import { nvCs } from './nv/cs';

/** Format a serving volume in ml as a Czech litre string with a decimal comma:
 *  500 → "0,5 l", 1000 → "1 l", 330 → "0,33 l", 475 → "0,475 l". */
export function formatVolume(ml: number): string {
  const text = String(Number((ml / 1000).toFixed(3)));
  return `${text.replace('.', ',')} l`;
}

/** "v 21:47" but "ve 23:58": Czech needs "ve" before dva, tři, čtyři, dvanáct… */
function atTime(time: string): string {
  const hour = Number.parseInt(time, 10);
  return [2, 3, 4, 12, 13, 14, 20, 21, 22, 23].includes(hour) ? `ve ${time}` : `v ${time}`;
}

export const cs = {
  /** The new look (app/nv), one sub-object per area in ./nv. */
  nv: nvCs,

  common: {
    cancel: 'Zrušit',
    ok: 'OK',
    friendFallback: 'Kamarád',
    drinkerFallback: 'Pivař',
  },

  // — "Zmapuj hospodu" (community pub amenities + Mapér) —
  mapPub: {
    // Amenity labels / chips (mirror the catalogue in src/data/amenities.ts)
    amenities: {
      payment_card: { label: 'Platba kartou' },
      seating_garden: { label: 'Zahrádka / terasa' },
      seating_barrier_free: { label: 'Bezbariérový přístup' },
      game_darts: { label: 'Šipky' },
      game_billiards: { label: 'Kulečník' },
      game_foosball: { label: 'Stolní fotbal' },
      game_jukebox: { label: 'Jukebox' },
      atmosphere_live_music: { label: 'Živá hudba' },
      atmosphere_sports_tv: { label: 'Sport v televizi' },
      practical_wifi: { label: 'Wi-Fi' },
      practical_parking: { label: 'Parkování' },
      practical_vape_friendly: { label: 'E-cigarety a IQOS povoleny' },
    },
  },

  permissions: {
    // Google Play prominent-disclosure requirement: say explicitly that the app
    // collects location data, what for, that it goes to the server, and that
    // with reminders on it happens even when the app is closed or not in use.
    body:
      'Na pivo sbírá údaje o tvé poloze, aby našlo hospody v okolí a namířilo šipku. Aktuální nebo přibližná poloha se kvůli hledání hospod posílá na můj server. Když si zapneš hospodské připomínky, kontroluju polohu, i když je appka zavřená nebo ji zrovna nepoužíváš. GPS trasu ani historii polohy neukládám.',
    openSettings: 'Otevřít Nastavení',
  },

  settings: {
    language: {
      cs: 'Čeština',
      en: 'English',
    },
    accountCard: {
      ctaSignedIn: 'Můj účet',
      ctaSignedOutSubtitle: 'Deník i parta v novém mobilu',
      signedOutTitle: 'Přihlásit se',
    },
    distance: {
      unlimited: 'Bez limitu',
      kmShort: 'km',
      meters: (meters: number) => `${meters} m`,
    },
    pubReminders: {
      openSettings: 'Otevřít Nastavení',
      denied: {
        'notifications-denied': {
          title: 'Notifikace zůstaly vypnuté',
          body:
            'Připomínku bez notifikací nemám jak poslat. Zapni je v Nastavení a zkus to znovu.',
        },
        'foreground-location-denied': {
          title: 'Nejdřív povol základní polohu',
          body:
            'Poloha při používání je základ pro kompas i hospody v okolí. Až ji povolíš, dořeším polohu „vždy“ pro připomínky.',
        },
        'background-location-denied': {
          title: 'Chybí poloha „vždy“',
          body:
            'Poloha při používání stačí pro kompas. Hospodská připomínka ale běží, i když je appka zavřená, takže telefon musí mít polohu nastavenou na „Vždy“.',
        },
      },
    },
    beerCountReminder: {
      intervalShort: (minutes: number) => `${minutes} min`,
    },
    marketingEmails: {
      title: 'Novinky e-mailem',
      subtitle: 'Tipy a nabídky. Kdykoli je vypneš.',
    },
  },

  report: {
    attachmentSourceTitle: 'Odkud vezmeš fotku?',
    attachmentCamera: 'Vyfotit',
    attachmentLibrary: 'Vybrat z galerie',
    attachmentPermissionTitle: 'Bez povolení to nepůjde',
    attachmentPermissionDenied: 'Povol přístup k foťáku nebo galerii a zkus to znovu.',
    attachmentPermissionBlocked: 'Přístup je vypnutý. Zapni ho v Nastavení telefonu.',
    attachmentOpenSettings: 'Otevřít Nastavení',
    attachmentErrorTitle: 'Fotka se nepovedla',
    attachmentErrorBody: 'Zkus vybrat jinou fotku nebo to pošli bez ní.',
  },

  contribute: {
    // "Vyfoť menu" — AI OCR helper that prefills the beer rows from a photo.
    scanMenu: {
      sheetTitle: 'Naskenuju ti menu',
      camera: 'Vyfotit',
      library: 'Z galerie',
      unavailableToast: 'Skenování teď nejede, přidej piva ručně',
      dailyCapToast: 'Dnešní limit skenování je pryč, zkus to zase zítra',
      rateLimitedToast: 'Moc rychle po sobě, dej tomu chvíli',
      badImageToast: 'Z téhle fotky to nepřečtu, zkus ostřejší záběr',
      permissionDenied: 'Pusť k tomu foťák nebo galerii v Nastavení a zkus to znovu',
      errorToast: 'Skenování se nepovedlo, zkus to znovu',
    },
  },

  addPub: {
    locationUnavailable: 'Polohu se teď nepodařilo zjistit. Zkus to ještě jednou venku nebo blíž k oknu.',
  },

  account: {
    emailPlaceholder: 'tvuj@email.cz',
    loading: 'Pracuju…',

    // — Inline validation —
    errorSessionStorage: 'Přihlášení se nepodařilo bezpečně uložit. Odemkni telefon a zkus to znovu.',
    errorAccountMismatch: 'V telefonu máš piva z jiného účtu. Přihlas se původním účtem, nebo se nejdřív odhlas.',
    errorEmailInvalid: 'Zadej platný e-mail.',
    errorPasswordShort: 'Heslo musí mít alespoň 8 znaků.',
    errorGeneric: 'Něco se pokazilo. Zkus to prosím znovu.',
    resetSentToast: 'Pokud účet existuje, poslal jsem odkaz a kód pro obnovu.',

    // — Post-register / verification —
    verifyEmailSentToast: 'Ověřovací e-mail je na cestě.',
    unlinkCta: 'Odpojit',
    unlinkConfirmTitle: (provider: string) => `Odpojit ${provider}?`,
    unlinkConfirmBody: 'Přihlásíš se pak jen zbývajícími způsoby.',
    unlinkedToast: 'Odpojeno.',
    setPasswordToast: 'Heslo nastaveno.',

    // — Danger zone —
    deleteConfirmCancel: 'Zrušit',
    deleteToast: 'Účet bude smazán.',
    resetDoneToast: 'Heslo změněno.',
    errorResetCodeMissing: 'Zadej kód z e-mailu.',
    sessionExpired: 'Přihlášení vypršelo. Přihlas se znovu, piva uložená v telefonu zůstanou v bezpečí.',
  },

  communityEvents: {
    distance: {
      under_1_km: 'do 1 km',
      '1_3_km': '1 až 3 km',
      '3_8_km': '3 až 8 km',
      '8_15_km': '8 až 15 km',
    },
    hostFallback: 'Pořadatel',
    reportComment: 'Nahlášeno z přehledu komunitních setkání.',
  },

  photoDiary: {
    takePhoto: 'Vyfotit pivo',
    pickFromLibrary: 'Vybrat z galerie',
  },

  friends: {
    addByNickname: 'Pozvat',
    requestSent: 'Pozvánka letí ke stolu.',
    requestAccepted: 'Je v partě.',
    shareError: 'Nepodařilo se dát vědět partě.',
    // Solo, genderless rewrite (retired the corporate "jsme").
    noResults: 'Nikdo takový tu není. Zkus jinou přezdívku nebo pošli pozvánku odkazem.',
    // Snapshot-aware: the screen now renders the last-known graph behind this.
    offline: 'Parta se teď nenačetla. Ukazuju poslední, co vím.',

    // — Identity gate (§A2) —
    coldStartAnonTitle: 'Přidej se k partě',
    coldStartAnonBody:
      'Přihlas se nebo si založ účet. Pak tě kámoši najdou podle přezdívky.',
    coldStartAnonCta: 'Přihlásit se',
    coldStartSetupTitle: 'Jak ti má parta říkat?',
    coldStartSetupBody: 'Doplň si přezdívku, ať tě kámoši najdou.',
    coldStartSetupCta: 'Doplnit přezdívku',
    codeOffline: 'Kód dostaneš, až chytneš signál.',
    shareMessage: (link: string) =>
      `Přidej si mě na Na pivo, ať víš, kdy jdu na jedno: ${link}`,
    claimDone: 'Hotovo, čeká na potvrzení.',
    claimExpired: 'Pozvánka už vypršela. Ať ti kámoš pošle novou.',
    claimInvalid: 'Tuhle pozvánku neznám.',
    claimLoading: 'Načítám pozvánku…',
    claimSelf: 'To je tvůj vlastní kód.',
    unblockAction: 'Odblokovat',
    unblockTitle: (name: string) => `Odblokovat ${name}?`,
    unblockBody: 'Zase tě uvidí a může tě pozvat. Do party se tím nevrátí.',
    unblocked: 'Odblokováno.',
    fallbackName: 'Kámoš',
  },

  badges: {
    nextRow: (name: string) => `Na řadě: ${name}`,
    groups: {
      pubs: 'Hospody',
      rhythm: 'Rytmus',
      beer: 'Pivo',
      social: 'Parta a fotky',
      mapping: 'Mapování',
      moments: 'Chvíle',
    },
    names: {
      beers: 'Čárkař',
      pubs: 'Poutník',
      regular: 'Štamgast',
      tasted: 'Ochutnávač',
      cities: 'Cestovatel',
      weeks: 'Týden co týden',
      ratings: 'Recenzent',
      friends: 'Parta',
      mapped: 'Kartograf',
      firstMaps: 'Prvomapér',
      completed: 'Pořádkumil',
      facts: 'Pivní detektiv',
      photos: 'Fotograf',
      contest: 'FotoPivař',
      softDrinks: 'Řidič',
      weekdays: 'Celý týden',
      months: 'Kolo roku',
      outsidePub: 'Chatař',
      outdoors: 'Pod širákem',
      bottles: 'Lahváčový filozof',
      cans: 'Plechovkáč',
      nightOwl: 'Noční sova',
      lunch: 'Pivo k obědu',
      christmasEve: 'Štědrý den',
      newYearsEve: 'Silvestr',
      beerDay: 'Den piva',
    },
    about: {
      beers: 'Všechna piva v deníku. Počítá se jen součet, nikdy tempo.',
      pubs: 'Hospody, kde máš zapsané pivo nebo návštěvu. Každá se počítá jednou.',
      regular: 'Nejvíc návštěv jedné hospody.',
      tasted: 'Různá piva v deníku. Stejné pivo podruhé se nepočítá.',
      cities: 'Města, kde máš zapsané pivo.',
      weeks: 'Nejdelší řada týdnů po sobě, ve kterých máš aspoň jedno pivo.',
      ratings: 'Hospody, které máš ohodnocené.',
      friends: 'Kamarádi v partě.',
      mapped: 'Hospody, které máš zmapované.',
      firstMaps: 'Hospody, které máš zmapované jako první.',
      completed: 'Hospody, které máš zmapované naplno.',
      facts: 'Fakta o hospodách, která máš zapsaná.',
      photos: 'Pivní fotky, které máš nahrané.',
      contest: 'Vyhraná kola fotosoutěže.',
      softDrinks: 'Nealko v deníku, třeba když řídíš.',
      weekdays: 'Pivo v každý den týdne.',
      months: 'Pivo v každém měsíci roku.',
      outsidePub: 'Pivo mimo hospodu.',
      outdoors: 'Pivo venku pod širým nebem.',
      bottles: '25 lahváčů v deníku.',
      cans: '25 plechovek v deníku.',
      nightOwl: 'Pivo po půlnoci.',
      lunch: 'Pivo mezi 11. a 14. hodinou.',
      christmasEve: 'Pivo na Štědrý den.',
      newYearsEve: 'Pivo na Silvestra.',
      beerDay: 'Pivo na Mezinárodní den piva, první pátek v srpnu.',
    },
    // Volume badges (Čárkař, lahváče, plechovky) stay plain on purpose.
    quips: {
      pubs: 'Hospoda za každým rohem a ty víš, za kterým.',
      regular: 'Tady už ti čepují dřív, než si řekneš.',
      cities: 'Pivo chutná všude trochu jinak. Ověřeno.',
      ratings: 'Hospodský tvůj názor možná nečte. Ostatní ano.',
      weeks: 'Na tenhle rytmus se dá spolehnout.',
      weekdays: 'Každý den v týdnu už má svoje pivo.',
      months: 'Leden nebo srpen, pivo chutná pořád.',
      tasted: 'Na čepu tě už máloco překvapí.',
      softDrinks: 'Kdo řídí, pije nealko. Respekt.',
      friends: 'Je s kým zajít na jedno.',
      photos: 'Pivo nejdřív vyfotit, pak teprve ochutnat.',
      contest: 'Tvoje fotka porazila všechny ostatní.',
      mapped: 'Mapa je díky tobě o kus přesnější.',
      firstMaps: 'První zápis do mapy patří tobě.',
      completed: 'Hospoda zmapovaná do posledního věšáku.',
      facts: 'Víš, kde mají zahrádku i kde berou kartu.',
      outsidePub: 'Pivo chutná i mimo hospodu.',
      outdoors: 'Nejlepší zahrádka je ta bez stolů.',
      beerDay: 'Svátek, který se slaví u výčepu.',
      nightOwl: 'Večer se protáhl přes půlnoc.',
      lunch: 'Polední menu s pěnou.',
      christmasEve: 'Kapr, cukroví a pivo k tomu.',
      newYearsEve: 'Do nového roku s pěnou.',
    },
    unit: {
      beers: (n: number) => czechPlural(n, { one: 'pivo', few: 'piva', many: 'piv' }),
      pubs: (n: number) => czechPlural(n, { one: 'hospoda', few: 'hospody', many: 'hospod' }),
      regular: (n: number) => czechPlural(n, { one: 'návštěva', few: 'návštěvy', many: 'návštěv' }),
      tasted: (n: number) => czechPlural(n, { one: 'různé pivo', few: 'různá piva', many: 'různých piv' }),
      cities: (n: number) => czechPlural(n, { one: 'město', few: 'města', many: 'měst' }),
      weeks: (n: number) => czechPlural(n, { one: 'týden v řadě', few: 'týdny v řadě', many: 'týdnů v řadě' }),
      ratings: (_n: number) => 'hodnocení',
      friends: (n: number) => czechPlural(n, { one: 'kamarád', few: 'kamarádi', many: 'kamarádů' }),
      mapped: (n: number) => czechPlural(n, { one: 'hospoda', few: 'hospody', many: 'hospod' }),
      firstMaps: (n: number) => czechPlural(n, { one: 'hospoda', few: 'hospody', many: 'hospod' }),
      completed: (n: number) => czechPlural(n, { one: 'hospoda', few: 'hospody', many: 'hospod' }),
      facts: (n: number) => czechPlural(n, { one: 'fakt', few: 'fakta', many: 'faktů' }),
      photos: (n: number) => czechPlural(n, { one: 'fotka', few: 'fotky', many: 'fotek' }),
      contest: (n: number) =>
        czechPlural(n, { one: 'vyhrané kolo', few: 'vyhraná kola', many: 'vyhraných kol' }),
      softDrinks: (n: number) => czechPlural(n, { one: 'nealko', few: 'nealka', many: 'nealek' }),
    },
    still: (amount: string) => `Ještě ${amount}`,
    levelOf: (tier: string, count: string) => `Úroveň ${tier} ze ${count}`,
    toLevel: (tier: string) => `Do úrovně ${tier}`,
    levels: 'Úrovně',
    done: 'Hotovo',
    allLevels: 'Víc už se vyrazit nedá.',
    toastOne: (name: string) => `Nová medaile: ${name}`,
    toastMany: (n: number) =>
      czechPlural(n, { one: 'Nová medaile', few: `Přibyly ${n} nové medaile`, many: `Přibylo ${n} nových medailí` }),
    earned: 'Získáno',
    locked: 'Ještě ne',
    secretName: 'Tajné',
    secretAbout: 'Co to je, zjistíš, až ho získáš.',
    secretStatus: 'Přijde samo',
    inDays: (n: number) =>
      n === 0 ? 'Dnes' : n === 1 ? 'Zítra' : czechPlural(n, { one: `Za ${n} den`, few: `Za ${n} dny`, many: `Za ${n} dní` }),
    slotsOf: (have: number, total: number) => `${have} ${total === 7 ? 'ze' : 'z'} ${total}`,
    weekdays: ['Po', 'Út', 'St', 'Čt', 'Pá', 'So', 'Ne'],
    months: ['led', 'úno', 'bře', 'dub', 'kvě', 'čvn', 'čvc', 'srp', 'zář', 'říj', 'lis', 'pro'],
    missingDays: (n: number) => czechPlural(n, { one: 'Chybí ti ještě 1 den.', few: `Chybí ti ještě ${n} dny.`, many: `Chybí ti ještě ${n} dní.` }),
    missingMonths: (n: number) =>
      czechPlural(n, { one: 'Chybí ti ještě 1 měsíc.', few: `Chybí ti ještě ${n} měsíce.`, many: `Chybí ti ještě ${n} měsíců.` }),
    allDays: 'Máš všechny dny.',
    allMonths: 'Máš všechny měsíce.',
    keepDays: 'Dny se sbírají napořád, klidně s odstupem měsíců.',
    keepMonths: 'Měsíce se sbírají napořád, klidně přes víc let.',
    friendsSee: 'Tenhle odznak vidí i tvoje parta.',
    onlyYou: 'Tenhle vidíš jen ty.',
  },
  profile: {
    noAccountNick: 'Zatím bez účtu',
    noAccountCaption: 'Piva ti počítám i tak.',
    nicknameMissing: 'Doplň přezdívku',
    levelMaxed: 'Máš všechno, jsi legenda.',
    levelNoAccount: 'Level ti naskočí s účtem.',
    // Fallback name under the avatar when no display name is set.
    noDisplayName: 'Bez jména',

    // — Visibility badge —
    visibilityPublic: 'Veřejný profil',
    visibilityPrivate: 'Soukromý profil',

    // — One-screen privacy choice after registration —
    privacy: {
      title: 'Jak chceš být vidět?',
      body: 'Vyber si, kdo tě v Na pivu najde. Kdykoli to změníš v profilu.',
      publicTitle: 'Veřejný profil',
      publicBody: 'Lidi tě najdou podle jména nebo přezdívky a uvidí tě v žebříčcích.',
      privateTitle: 'Jen pro partu',
      privateBody: 'Veřejně tě nikdo nenajde. Profil uvidí jen tvoji kamarádi.',
      promise: 'Přesnou polohu ani soukromý pivní deník tahle volba nikdy nezveřejní.',
      confirm: 'Potvrdit a jít na pivo',
      saving: 'Ukládám…',
      skipAfterError: 'Pokračovat beze změny',
      error: 'Nastavení se nepodařilo uložit. Zkus to znovu, nebo pokračuj beze změny.',
    },

    // — Shared profile form copy —
    form: {
      nicknameTaken: 'Tahle přezdívka je zabraná',
      nicknameInvalid: 'Neplatná přezdívka',
      nicknameTooShort: 'Aspoň 3 znaky',
      nicknameTooLong: 'Nejvíc 20 znaků',
      nicknameCharset: 'Jen písmena bez diakritiky, číslice, _ a .',
      nicknameReserved: 'Tahle přezdívka není dostupná',
      avatarUploadError: 'Fotku se nepodařilo nahrát. Zkus to prosím znovu.',
      permissionBody: 'Pro výběr fotky potřebuju přístup ke knihovně fotek. Povol ho v Nastavení.',
      permissionBlockedBody: 'Přístup k fotkám je zakázaný. Povol ho v systémovém Nastavení a zkus to znovu.',
    },

    // — Edit screen —
    edit: {
      errorGeneric: 'Něco se pokazilo. Zkus to prosím znovu.',
    },
  },

  counter: {
    outsideLabel: (context: OutsidePlaceContext) =>
      ({ private: 'Doma / na chatě', outdoors: 'Venku', other: 'Mimo hospodu' })[context],
    // A local, optional hydration nudge. It makes no health, sobriety, BAC, or
    // driving claim. `count` is the beer that triggered it (4, 8, 12...).
    waterNudge: (count: number) => {
      const lines = [
        'Jestli chceš, dej si teď i sklenici vody.',
        'Sklenice vody by teď taky neuškodila.',
        'Co takhle krátká pauza a sklenice vody?',
      ];
      const index = Math.max(0, Math.round(count / 4) - 1) % lines.length;
      return lines[index];
    },

    // — Sync —
    // Server hard-rejected a drink over the daily anti-abuse cap ("drink_limited"):
    // the entry stays in the local diary only, so no data is lost — just not synced.
    drinkLimitedToast: 'Dneska už toho bylo na server moc, tenhle zápis zůstává jen v tvém deníčku.',
    // Server refused a drink as invalid: it stays in the diary, flagged for fixing.
    drinkRejectedToast: (count: number) =>
      czechPlural(count, {
        one: 'Jeden zápis se neuložil. Najdeš ho v Deníku.',
        few: `${count} zápisy se neuložily. Najdeš je v Deníku.`,
        many: `${count} zápisů se neuložilo. Najdeš je v Deníku.`,
      }),
    resumeSub: (summary: string) => `Posledně tady: ${summary}.`,
    // The rapid-drink guard is inline now: the tap does NOT count until this is
    // confirmed, and letting it time out means "no".
    rapidInlineConfirm: 'Ještě jedno',
    scanDrinksEmpty: 'Na fotce jsem žádný nápoj nepřečetl.',
    cameraMenuNeedsPub: 'Vyber hospodu a pak klepni na foťák znovu',
    // Offered when a recent evening at this pub auto-completed and can continue.
    resumeEvening: 'Pokračovat ve večeru',
    servingTypeLabel: (serving: ServingType) =>
      ({
        unknown: 'Nevím',
        draft: 'Čepované',
        bottle: 'Lahváč',
        can: 'Plechovka',
        plastic_bottle: 'PETka',
        other: 'Jinak',
      })[serving],
    cancel: 'Zrušit',
  },

  // "Výčep" — the public feed of finished nights (the beer-diary take on a
  // Strava feed). A night shows up here only when its owner explicitly hangs
  // it up; the copy keeps repeating what is shown (counts, pubs, date, length)
  // and what never leaves the diary (money, location, individual beers). The
  // one-tap reaction is a "runda" — a symbolic round bought for the author.
  vycep: {
    storyCopied: 'Zkopírováno. Otevři Instagram a vlož do story.',
    storyShareError: 'Nálepku se nepovedlo připravit. Zkus to znovu.',
  },

  myBeers: {
    editDrinkPlaceholder: 'Název nápoje',
    editDrinkCancel: 'Zrušit',
    editDrinkEmpty: 'Bez názvu to nepůjde.',
    deleteDrinkTitle: 'Odebrat jeden nápoj?',
    deleteDrinkBody: 'Počet na řádku snížím o jeden.',
    deleteDrinkConfirm: 'Odebrat',
    deleteDrinkCancel: 'Zrušit',
    // A drink the server refused: shown under its row until fixed or removed.
    drinkRejected: 'Tohle se neuložilo, mám to jen v telefonu. Oprav to, nebo odeber.',
    // The refused field is the place or time, which the drink form cannot change.
    drinkRejectedRemoveOnly: 'Tohle se neuložilo a opravit to tady nejde. Odeber to.',
    // One line in the fix sheet for the field that was refused.
    fixDrinkHintVolume: 'Tuhle velikost jsem nevzal. Vyber jinou.',
    fixDrinkHintPrice: 'Tuhle cenu jsem nevzal. Zkus 1 až 1000 Kč.',
    fixDrinkHintName: 'Tenhle název jsem nevzal. Zkus ho napsat jinak.',
    fixDrinkTitle: 'Oprav zápis',
    fixDrinkSubmit: 'Uložit znovu',
    fixDrinkSaved: 'Beru. Zkusím to uložit znovu.',
    // — Personal pub rating ("Stálo to za návrat?") —
    verdictLike: 'Dobrý',
    verdictDislike: 'Slabý',
  },

  // "Výkon" includes practical monthly/yearly trends. Pivní Wrapped remains a
  // separate narrative recap.
  stats: {
    // — Empty state —
    emptyTitle: 'Zatím není co měřit',
    emptyBody: 'Začni počítat piva a ráno tu najdeš svůj výkon: kolik jich padlo, jak rychle a kde.',
  },

  whatsNew: {
    defaultTitle: 'Co je nového',
  },

  tours: {
    privateRun: 'Jen tvůj průchod',
    mine: 'Moje tour',
    edit: 'Upravit', editTour: 'Upravit tour',
    untitled: 'Rozepsaná tour', draft: 'Rozepsaná', continueDraft: 'Pokračovat v rozepsané tour',
    ready: 'Připravená', imported: 'Uložená', active: 'Právě jdete', ended: 'Ukončeno',
    name: 'Název', optional: 'Bez termínu',
    whenTitle: 'Kdy jdete?', whenToday: 'dnes', whenTomorrow: 'zítra',
    whenPast: (day: string) => `${day} už bylo`, whenOtherTime: 'Jiný čas',
    whenDone: 'Hotovo', whenClear: 'Bez termínu',
    whenDst: 'Tahle hodina kvůli změně času neexistuje.',
    whenEarlierWeeks: 'Předchozí týdny', whenLaterWeeks: 'Další týdny',
    whenTimeDown: 'O čtvrt hodiny dřív', whenTimeUp: 'O čtvrt hodiny později',
    whenUnavailable: 'nejde vybrat',
    pastTitle: 'Termín už proběhl', pastMessage: 'Vyber nový, nebo tour ulož bez termínu.',
    pickNewDate: 'Vybrat nový termín', saveWithoutDate: 'Uložit bez termínu',
    suggestedTitle: (day: number | null) => day === null ? 'Tour po hospodách' : `${['Pondělí', 'Úterý', 'Středa', 'Čtvrtek', 'Pátek', 'Sobota', 'Neděle'][day]} po hospodách`,
    pickerDone: (pubs: string) => `Hotovo · ${pubs}`,
    needTwo: 'Vyber aspoň 2 hospody.', needOne: 'Přidej ještě aspoň jednu hospodu.',
    pickerFull: 'Víc než 8 se nevejde. Nějakou odeber.',
    nearStop: (n: number) => `Kousek od ${n}. zastávky`, walkMinutes: (minutes: number) => `${minutes} min pěšky`,
    removeChipA11y: (name: string) => `Odebrat ${name}`,
    saveChanges: 'Uložit změny',
    unsavedTitle: 'Uložit změny v tour?', discardDraftTitle: 'Zahodit rozepsanou tour?', discard: 'Zahodit změny', stay: 'Zůstat',
    replaceStop: 'Vyměnit zastávku', removeStop: 'Odebrat zastávku',
    publishPublic: 'Zveřejnit pro všechny', updatePublic: 'Aktualizovat veřejnou verzi', unpublish: 'Stáhnout z veřejných',
    sharePublic: 'Sdílet veřejný odkaz', unpublishTitle: 'Stáhnout z veřejných?', unpublishMessage: 'Kdo si ji uložil, tomu zůstane.',
    publicState: 'Veřejná', publicHiddenState: 'Skrytá po nahlášení', fromPublic: 'Z veřejných', publicTour: 'Veřejná tour',
    seenByAll: 'Tohle uvidí všichni', notSeenByOthers: 'Tohle ostatní neuvidí',
    seenTitle: (title: string) => `Název „${title}“`,
    seenStops: (pubs: string, distance: string) => `${pubs} v tomhle pořadí, asi ${distance} pěšky`,
    seenChallenges: (n: number) => czechPlural(n, { one: 'Výzva u 1 hospody', few: `Výzvy u ${n} hospod`, many: `Výzvy u ${n} hospod` }),
    seenProfile: 'Tvoje přezdívka a profil', hiddenMeetup: 'Datum a čas srazu', hiddenPrivate: 'Tvoje piva a poloha',
    publishNameNote: 'Když je v názvu něčí jméno, radši ho změň. Název uvidí každý.',
    publishUndoNote: 'Z veřejných ji můžeš kdykoli stáhnout. Kdo si ji mezitím uložil, tomu zůstane.',
    rulesPrefix: 'Zveřejněním souhlasíš s ', rulesLink: 'pravidly pro veřejné tour', rulesSuffix: '.',
    publishAction: 'Zveřejnit', rulesUrl: 'https://na-pivo.cz/podminky#verejne-tour',
    signIn: 'Přihlásit se', pickNickname: 'Vybrat přezdívku', openPrivacy: 'Otevřít soukromí',
    report: 'Nahlásit', reportTitle: 'Nahlásit tuhle tour?',
    reportMessage: 'Přestane se ti ukazovat. Když ji nahlásí víc lidí, schová se všem, dokud se na ni nepodívám.',
    reported: 'Nahlášeno. V tomhle telefonu ti ji už neukážu.', reportFailed: 'Nahlášení se nepovedlo odeslat. Zkus to znovu.',
    backToTours: 'Zpět na Tour de pub',
    publicMeta: (city: string, pubs: string, distance: string) => [city, `${pubs}, asi ${distance} pěšky`].filter(Boolean).join(' · '),
    crewAlone: 'Zatím bez party', crewInvite: 'Přizvat partu', crewInviteMore: 'Přizvat další',
    crewGoing: (n: number) => `${n} v partě`, crewLeftMember: (names: string[]) => names.length > 1 ? `${names.join(', ')} už s vámi nejdou` : `${names[0]} už s vámi nejde`,
    crewCounted: 'Přidal jsem tě k lidem, co ji prošli.', crewPending: 'Až chytíš signál, přidám tě k lidem, co ji prošli.',
    crewClosed: 'Průchod je uzavřený, nikdo další se nepřidá.', crewRefused: 'Do party se už přidat nešlo. Tour můžeš jít i po svém.',
    crewRefusedOrganizer: 'Partu k týhle tour teď přizvat nejde. Tour můžeš jít i po svém.',
    crewSheetNote: 'Kdo to naskenuje, přidá se k vám. Uvidí tvoji přezdívku a kdo další jde.',
    crewQrA11y: 'QR kód pro připojení k partě',
    // Cinknutí to friends from Parta who are not at the table; "parta" on the tour screen is the crew, so these say "kámoši".
    crewPing: 'Cinknout kámošům', crewPingShort: 'Cinknout', crewPingThem: 'Cinknout jim',
    crewPingAway: 'Kámoši, co tu nejsou',
    crewPingNote: (title: string, pub: string, heading: boolean, together: boolean) =>
      `Dám vědět, že ${together ? 'jdete' : 'jdeš'} tour „${title}“ a ${heading ? (together ? 'kam míříte' : 'kam míříš') : (together ? 'kde sedíte' : 'kde sedíš')}: ${pub}.`,
    crewPingSent: 'Cinknuto. Kámoši to vidí v Partě.', crewPingQueued: 'Cinknu, až chytneš signál.',
    crewPingGhost: 'Máš zapnutý neviditelný režim, cinknutí by nikomu nepřišlo.', crewPingAllHere: 'Všichni kámoši už jdou s tebou.',
    crewPingMessage: (title: string) => `Tour de pub: ${title}`,
    crewPrivacyTitle: 'Kdo co vidí',
    crewPrivacyBody: 'Parta vidí jen, kdo jde s vámi. Zastávky a piva zůstávají v telefonu. Když projdeš aspoň polovinu hospod, započítám tě do čísla u tour.',
    crewPrivacyOptedOut: 'Parta vidí jen, kdo jde s vámi. Zastávky a piva zůstávají v telefonu. Do čísla u tour tě nezapočítám.',
    crewOptOut: 'Nezapočítávat mě', crewOptIn: 'Započítávat mě',
    crewLeave: 'Odejít z tour', crewLeaveTitle: 'Odejít z tour?', crewLeaveMessage: 'Tvůj průchod skončí a parta uvidí, že už nejdeš.',
    crewInvitedBy: (name: string) => `${name} tě bere na tour`,
    crewAlreadyGoing: (name: string, others: number) => czechPlural(others, { one: `${name} a ${others} další už jdou`, few: `${name} a ${others} další už jdou`, many: `${name} a ${others} dalších už jdou` }),
    crewJoin: 'Jdu s vámi', crewSignInJoin: 'Přihlásit se a jít s vámi',
    crewJoinPrivacy: 'Parta uvidí jen, že jdeš s ní. Hospody a piva zůstanou v tvém telefonu.',
    crewActiveRun: 'Už máš jednu tour rozchozenou.', crewActiveRunMessage: 'Ukončit ji a jít s partou?', crewEndAndJoin: 'Ukončit a jít s partou',
    crewHistory: (n: number, counted: boolean) => [n > 1 ? `${n} v partě` : 'Bez party', counted ? 'započítáno' : null].filter(Boolean).join(' · '),
    peopleCount: (n: number) => n > 0 ? czechPlural(n, { one: `Prošel ji ${n} člověk`, few: `Prošli ji ${n} lidé`, many: `Prošlo ji ${n} lidí` }) : 'Zatím ji nikdo neprošel',
    publicWithPeople: (n: number) => `Veřejná · ${czechPlural(n, { one: `prošel ji ${n} člověk`, few: `prošli ji ${n} lidé`, many: `prošlo ji ${n} lidí` })}`,
    discoverStopsRange: { '2-3': '2 až 3 hospody', '4-5': '4 až 5 hospod', '6-8': '6 až 8 hospod' },
    discoverNoLocation: 'Polohu nemám, napiš město nebo hospodu.',
    discoverNothingNear: 'Do 25 km od tebe zatím nikdo nic nezveřejnil. Nejbližší jsou tyhle:', discoverNothingNearFiltered: 'Do 25 km od tebe s těmahle filtry nic není. Nejbližší jsou tyhle:',
    discoverNothing: 'Zatím tu nic není. Naplánuj první a zveřejni ji.',
    discoverNothingFiltered: 'S těmahle filtry nic nemám.', discoverNothingFor: (q: string) => `Na „${q}“ nic nemám. Zkus město nebo jinou hospodu.`, discoverClearFilters: 'Zrušit filtry',
    discoverOffline: 'Bez spojení nové tour nenačtu. Svoje tour máš dál v telefonu.', discoverFailed: 'Nedotáhlo se.',
    discoverPeople: (n: number) => czechPlural(n, { one: `prošel ji ${n} člověk`, few: `prošli ji ${n} lidé`, many: `prošlo ji ${n} lidí` }),
    discoverWithChallenges: 's výzvami',
    challenge: 'Výzva',
    addChallenge: 'Přidat výzvu', editChallenge: 'Upravit výzvu', saveChallenge: 'Uložit výzvu',
    challengeHint: 'Něco, co zvládne každý u stolu.',
    challengeCount: (length: number, max: number) => `${length}/${max}`,
    stops: 'Zastávky', reorderDone: 'Hotovo', moveUp: 'Posunout nahoru',
    moveDown: 'Posunout dolů',
    undo: 'Vrátit',
    firstStop: 'Místo srazu',
    start: 'Vyrazit', run: 'Tvůj průchod', nextStop: 'Další zastávka', navigate: 'Navigovat',
    visited: 'Navštíveno', skipped: 'Přeskočeno', markVisited: 'Označit jako navštívenou',
    undoMark: 'Vrátit označení', end: 'Ukončit tour',
    endTitle: 'Ukončit průchod?', endMessage: 'Dosavadní zastávky zůstanou v tvém přehledu.',
    anotherRun: 'Už máš jednu tour rozchozenou.', anotherRunMessage: 'Ukončit ji a vyrazit na tuhle?',
    endAndStart: 'Ukončit a vyrazit', runPrivacy: 'Označení vidíš jen ty. Pivo ani návštěvu do deníku nepřidá.',
    allDone: 'Všechny zastávky máš za sebou.', repeat: 'Vytvořit kopii',
    localNotice: 'Nepublikované plány a průchody jsou jen v telefonu. Odhlášením nebo odinstalací o ně přijdeš.',
    shareLink: 'Sdílet odkaz',
    invite: 'Pozvánka na tour', import: 'Uložit tour', openSaved: 'Otevřít uloženou tour',
    importUpdate: 'Je tu novější plán', updateMessage: 'Plán se změnil. Tvůj dosavadní průchod zůstane podle původního plánu.',
    update: 'Přijmout nový plán', checkUpdate: 'Zkontrolovat nový plán',
    invalidLink: 'Odkaz už neplatí nebo tour není dostupná.',
    delete: 'Smazat tour', deleteTitle: 'Smazat tuhle tour?',
    deleteMessage: 'Smažeš plán i jeho místní průchody. Sdílený odkaz se zruší online.',
    conflict: 'Na účtu je jiná verze', conflictMessage: 'Tvoje změny zůstaly v telefonu. Vyber verzi z účtu, nebo si vlastní změny nech jako novou tour.',
    useServer: 'Použít verzi z účtu', keepBoth: 'Zachovat jako novou tour',
    restore: 'Obnovit plány z účtu', restored: 'Plány z účtu obnoveny', retry: 'Zkusit znovu',
    close: 'Zavřít', back: 'Zpět', cancel: 'Zrušit', more: 'Možnosti tour', loading: 'Načítám tour',
    map: 'Mapa', expandMap: 'Zvětšit mapu',
    searchEmpty: 'Žádné hospody. Zkus jiné město nebo posuň mapu.',
    searchOffline: 'Nová místa se nenačetla. Vybírat můžeš z dříve načtených hospod.',
    searchError: 'Hospody se nenačetly. Zkus to znovu.',
    openingHoursUnknown: 'Otevírací dobu nemám ověřenou.', fullPubDetail: 'Detail hospody',
    runOf: (visited: number, total: number) => `${visited} ${[2, 3, 4, 6, 7].includes(total) ? 'ze' : 'z'} ${total} hospod`,
    nextPub: (name: string, minutes?: number) => `další ${name}${minutes ? `, asi ${minutes} min` : ''}`,
    open: 'Otevřít',
    logBeerAt: (stop: number) => `Zapsat pivo na ${['jedničce', 'dvojce', 'trojce', 'čtyřce', 'pětce', 'šestce', 'sedmičce', 'osmičce'][stop - 1] ?? stop}`,
    youAreHere: 'Tady sedíte', today: 'Dnes',
    onDay: ['V pondělí', 'V úterý', 'Ve středu', 'Ve čtvrtek', 'V pátek', 'V sobotu', 'V neděli'],
    closedOn: (day: string) => `${day} zavřeno`,
    onTheWaySince: (time: string) => `Na cestě od ${time}`,
    progress: (visited: number, total: number) => `${visited} / ${total} navštíveno`,
    walkLeg: (distance: string, minutes: number) => `${distance} · asi ${minutes} min pěšky`,
    navigateMinutes: (minutes: number) => `Navigovat · ${minutes} min`,
    errors: {
      network: 'Bez spojení se plán nezveřejní. Změny máš dál v telefonu.',
      storage: 'Změny se nepodařilo uložit do telefonu. Zkus to znovu.',
      invalid: 'Doplň název a 2 až 8 různých hospod. Datum může být nejvýš 90 dní dopředu.',
      date: 'Zadej platné datum do 90 dní a čas ve tvaru 18:00, nebo nech sraz bez termínu.',
      limit: 'Máš plný seznam tour. Nejdřív některou smaž.',
      duplicate: 'Tuhle hospodu už v tour máš.',
      stopLimit: 'Do jedné tour se vejde nejvýš 8 hospod.',
      session: 'Účet se změnil. Vrať se na Moje tour.',
      auth: 'Obnov přihlášení a zkus to znovu. Tvoje změny zůstaly v telefonu.',
      unavailable: 'Tour se nepodařilo načíst. Zkus to znovu.',
      navigation: 'Mapy se nepodařilo otevřít. Zkus to znovu.',
      publicSignIn: 'Zveřejnit může jen přihlášený.', publicNickname: 'Nejdřív si vyber přezdívku. Bude u tvých veřejných tour.',
      publicPrivate: 'Veřejné tour jdou jen s veřejným profilem.', publicRules: 'Nejdřív odsouhlas pravidla pro veřejné tour.',
      publicText: 'Tohle nezveřejním. Veřejné tour nesmí být o tom, kdo víc nebo rychleji vypije, ani obsahovat odkazy nebo telefonní čísla.',
      publicTitle: (title: string) => `Název „${title}“ nezveřejním. Veřejné tour nesmí být o tom, kdo víc nebo rychleji vypije, ani obsahovat odkazy nebo telefonní čísla.`,
      publicThrottled: 'Moc pokusů najednou. Zkus to za chvíli.',
      publicChallenge: (name: string) => `${name}: tuhle výzvu nezveřejním. Veřejné výzvy nesmí být o tom, kdo víc nebo rychleji vypije, ani obsahovat odkazy nebo telefonní čísla.`,
      publicUnknownPub: (name: string) => `${name}: tuhle hospodu u veřejné tour neznám. Vyměň ji za hospodu z hledání.`,
      publicHiddenPub: (name: string) => `${name}: tuhle hospodu komunita skryla. Vyměň ji za jinou.`,
      publicHidden: 'Tour je skrytá po nahlášení. Podívám se na ni.', publicLimit: (count: number) => `Veřejných tour můžeš mít nejvýš ${count}. Nejdřív některou stáhni.`,
      publicNetwork: 'Bez spojení tour nezveřejním. Máš ji dál v telefonu.',
    },
  },
  xp: {
    account: {
      rookie: 'Zelenáč',
      taster: 'Ochutnávač',
      journeyman: 'Pivní tovaryš',
      barkeep: 'Výčepní',
      brewmaster: 'Sládek',
      beerMaster: 'Pivní mistr',
      beerLegend: 'Pivní legenda',
    },
    mapper: {
      newcomer: 'Nováček',
      noticer: 'Všímálek',
      regular: 'Štamgast',
      connoisseur: 'Znalec',
      pubSage: 'Hospodský mudrc',
      cartographer: 'Pivní kartograf',
      localLegend: 'Legenda lokálu',
    },
  },

  clientErrors: {
    offline: 'Server teď není dostupný.',
    account: 'Účet teď není připravený.',
    auth: 'Přihlášení vypršelo.',
    network: 'Síť neodpovídá. Zkus to za chvíli.',
    save: 'Nepodařilo se to uložit. Zkus to znovu.',
    actionFailed: 'Tohle se teď nepovedlo.',
    eventsSignIn: 'Pro domácí setkání se nejdřív přihlas.',
    incompleteResponse: 'Server poslal neúplná data.',
  },

  liveActivity: {
    pubFallback: 'Pivní večer',
    beerFallback: 'Pivo',
    beerWord: (count: number) =>
      czechPlural(count, { one: 'pivo', few: 'piva', many: 'piv' }),
    latestBeerFallback: 'Poslední pivo',
    latestAt: (time: string) => `zapsáno v ${time}`,
    firstBeerPouring: 'První pivo se teprve čepuje',
    addBeer: 'Ještě jedno',
    addBeerA11y: 'Přidat stejné pivo',
    openCounter: 'Otevřít počítadlo',
    homeTransit: (time: string, stop: string) =>
      `Domů ${time}${stop ? ` · ${stop}` : ''}`,
    homeTransitCountdown: 'za',
    homeTransitMissed: 'Už jedeš nočkou',
    homeTransitA11y: (time: string, stop: string, line: string) =>
      `Poslední přímý spoj domů${line ? `, linka ${line}` : ''}, odjezd ${time}${stop ? ` ze zastávky ${stop}` : ''}`,
  },

  homeTransit: {
    title: 'Poslední přímý spoj domů',
    /** GTFS route_type: 0 tram, 1 metro, 2 vlak, 3 bus, 4 přívoz, 7 lanovka, 11 trolejbus. */
    vehicleLine: (routeType: number | null, line: string) => {
      const vehicle =
        { 0: 'Tramvaj', 1: 'Metro', 2: 'Vlak', 3: 'Bus', 4: 'Přívoz', 7: 'Lanovka', 11: 'Trolejbus' }[
          routeType ?? -1
        ] ?? 'Linka';
      return `${vehicle} ${line}`;
    },
    route: (line: string, from: string, to: string) => `${line ? `${line} · ` : ''}${from} → ${to}`,
    leavesIn: (minutes: number) =>
      minutes < 60
        ? `za ${Math.max(minutes, 1)} min`
        : `za ${Math.floor(minutes / 60)} h ${minutes % 60} min`,
    openIdos: 'Kudy domů v IDOS',
    openIdosA11y: 'Kudy domů, otevře hledání spojení v IDOS',
    footnote: 'Bez nočních linek · ROPID, CC\u00a0BY\u00a04.0, upraveno',
  },

  notifications: {
    pubReminderChannel: 'Připomínky v hospodě',
    pubReminderTitle: (pubName: string) => `Sedíš v ${pubName}?`,
    pubReminderBody: 'Otevři počítadlo a připiš si čárku.',
    beerCountChannel: 'Připomínky počítadla',
    beerCountTitle: 'Nezapisuješ si pivo?',
    beerCountBody: 'Klepni a přidej další čárku do počítadla.',
    homeTransitChannel: 'Poslední přímý spoj domů',
    homeTransitTitle: 'Za 20 minut ti jede poslední přímý spoj domů',
    homeTransitBody: (line: string, time: string, stop: string) =>
      `${line ? `Linka ${line} odjíždí` : 'Odjíždí'} ${atTime(time)}${stop ? ` ze zastávky ${stop}` : ''}.`,
    closingTimeChannel: 'Zavíračka',
    closingTimeTitle: (pubName: string, time: string) => `${pubName || 'Tvoje hospoda'} zavírá ${atTime(time)}`,
    closingTimeBody: (places: string[]) =>
      places.length === 1
        ? `Déle má otevřeno ${places[0]}.`
        : `Déle mají otevřeno ${places.slice(0, -1).join(', ')} a ${places[places.length - 1]}.`,
    closingTimeBodyHidden: (count: number) =>
      count === 1
        ? 'Kousek odsud má déle otevřeno ještě jedna hospoda.'
        : `Kousek odsud mají déle otevřeno ještě ${count} hospody.`,
    closingTimePlace: (pubName: string, distance: string) => `${pubName} (${distance})`,
    closingTimeAction: (pubName: string, distance: string) => `${pubName || 'Hospoda'} · ${distance}`,
  },

  beerWatch: {
    failedToast: 'Teď se to nepovedlo. Zkus to za chvíli.',
    unknownBeerToast: 'Tohle pivo zatím neznám, takže ho hlídat neumím.',
    tooManyToast: 'Hlídáš už 50 piv. Nějaké odeber a pak přidej další.',
    radiusFailed: 'Vzdálenost se neuložila. Zkus to znovu.',
    loadFailed: 'Hlídaná piva se nedotáhla.',
  },

  homePoint: {
    permissionDenied:
      'Poloha je vypnutá. Domov si označ ťuknutím do mapy, nebo si polohu povol v nastavení telefonu.',
    emptyQueryError: 'Napiš adresu nebo město, které mám najít.',
    notFoundError: 'Tohle místo se nepodařilo najít. Zkus doplnit ulici, číslo nebo město.',
    searchFailedError: 'Místo se teď nepodařilo dohledat. Zkus to prosím znovu.',
  },

  auth: {
    genericRetry: 'Něco se pokazilo. Zkus to prosím znovu.',
    network: 'Nepodařilo se spojit se serverem. Zkontroluj připojení a zkus to znovu.',
    invalidSession: 'Server neposlal platné přihlášení. Zkus to prosím znovu.',
    unsupported: 'Tohle na tvém telefonu nejde.',
    socialMisconfigured: 'Google přihlášení teď není správně nastavené. Zkus zatím přihlášení e-mailem.',
    socialPlayServices: 'Google Play služby nejsou dostupné nebo potřebují aktualizaci. Aktualizuj je v Google Play, nebo se přihlas e-mailem.',
    socialAccountPicker: 'Výběr Google účtu se nepodařilo otevřít. Zkontroluj účet v telefonu, zkus to znovu, nebo se přihlas e-mailem.',
    socialFailed: 'Přihlášení přes poskytovatele se nezdařilo. Zkus to prosím znovu.',
    signInFailed: 'Přihlášení se nezdařilo.',
  },
  tourInvites: {
    invite: 'Pozvat partu',
    send: (n: number) => n > 0 ? `Pozvat ${n} ${czechPlural(n, { one: 'kámoše', few: 'kámoše', many: 'kámošů' })}` : 'Pozvat',
    alreadyInvited: 'Už má pozvánku',
    linkChanged: 'Odkaz se změnil, pozvi znovu',
    shareElsewhere: 'Poslat odkaz jinam',
    noFriends: 'V partě zatím nikoho nemáš. Odkaz ale pošleš komukoli.',
    friendsOffline: 'Partu teď nenačtu. Zkus to, až chytíš signál.',
    ghost: 'Máš zapnutý neviditelný režim, pozvánka by nikomu nepřišla.',
    sent: (n: number) => n > 0
      ? `Pozval jsem ${n} ${czechPlural(n, { one: 'kámoše', few: 'kámoše', many: 'kámošů' })}. Kdo má zapnuté notifikace, ví to hned.`
      : 'Všichni vybraní už pozvánku mají.',
    rosterSummary: (invited: number, going: number) => going > 0
      ? `Pozváno ${invited} · ${czechPlural(going, { one: 'jde', few: 'jdou', many: 'jde' })} ${going}` : `Pozváno ${invited}`,
    inboxTitle: 'Pozvánky',
    invitedBy: (name: string) => `${name} tě zve`,
    going: 'Jdu',
    notGoing: 'Nejdu',
    changeToGoing: 'Nakonec jdu',
    changeToNotGoing: 'Nakonec nejdu',
    answeredGoing: 'Jdeš. Tour máš uloženou v telefonu.',
    answeredDeclined: 'Tentokrát nejdeš. Když si to rozmyslíš, dej vědět tady.',
    answerVisible: (name: string) => `Odpověď uvidí ${name}.`,
    errors: {
      notFriends: 'Pozvat jde jen kámoše z party.',
      limit: 'Na jednu tour pozveš nejvýš 50 kámošů.',
      unsupported: 'Pozvánky teď nejdou poslat. Pošli zatím odkaz jinam.',
      gone: 'Tuhle tour už nenacházím.',
      network: 'Pozvánka teď neodešla. Zkus to znovu.',
      answer: 'Odpověď neodešla. Zkus to znovu, až chytíš signál.',
    },
  },
  tourReminders: {
    channel: 'Srazy tour',
    title: (tour: string) => `Dneska ${tour}`,
    /** Czech says „ve“ before hours that start with a consonant cluster: ve dvě, ve čtrnáct, ve dvacet. */
    at: (time: string) => `${[2, 3, 4, 12, 13, 14, 20, 21, 22, 23].includes(Number(time.slice(0, 2))) ? 've' : 'v'} ${time}`,
    bodyAt: (at: string, pub: string) => (pub ? `Sraz ${at} · ${pub}` : `Sraz ${at}`),
    bodyToday: (pub: string) => (pub ? `Sraz dneska · ${pub}` : 'Sraz dneska'),
  },
  alcohol: {
    whenToday: (time: string) => `dnes kolem ${time}`,
    whenTomorrow: (time: string) => `zítra kolem ${time}`,
    whenDate: (date: string, time: string) => `${date} kolem ${time}`,
  },
} as const;

/**
 * Structural shape every locale must satisfy: string literals widen to
 * `string`, functions keep their parameter lists, keys stay identical.
 */
type Widen<T> = T extends string
  ? string
  : T extends (...args: infer A) => infer R
    ? (...args: A) => Widen<R>
    : T extends object
      ? { readonly [K in keyof T]: Widen<T[K]> }
      : T;

export type Strings = Widen<typeof cs>;
