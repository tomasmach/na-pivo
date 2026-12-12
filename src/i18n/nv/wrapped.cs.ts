// Czech copy for the new look, area: wrapped. English mirror in ./wrapped.en.ts.
import { czechPlural } from '../plural';

const PIVO = { one: 'PIVO', few: 'PIVA', many: 'PIV' };
const VECER = { one: 'večer', few: 'večery', many: 'večerů' };
const HOSPODA = { one: 'HOSPODA', few: 'HOSPODY', many: 'HOSPOD' };
const MONTHS_IN = ['LEDNU', 'ÚNORU', 'BŘEZNU', 'DUBNU', 'KVĚTNU', 'ČERVNU', 'ČERVENCI', 'SRPNU', 'ZÁŘÍ', 'ŘÍJNU', 'LISTOPADU', 'PROSINCI'];
const ON_DAY = ['v pondělí', 'v úterý', 've středu', 've čtvrtek', 'v pátek', 'v sobotu', 'v neděli'];

/** How the number is read aloud starts with a cluster that wants "ze" / "ve": ze dvou, ze šesti, ze sta. */
function spokenCluster(n: number, z: boolean): boolean {
  const small = z ? [2, 3, 4, 6, 7, 12, 13, 14, 16, 17] : [2, 3, 4, 12, 13, 14];
  const tens = z ? [2, 3, 4, 6, 7] : [2, 3, 4];
  if (n < 20) return small.includes(n);
  if (n < 100) return tens.includes(Math.floor(n / 10));
  if (n < 1000) return n < 200 || small.includes(Math.floor(n / 100));
  return spokenCluster(Math.floor(n / 1000), z);
}
const z = (n: number) => (spokenCluster(n, true) ? 'ze' : 'z');
const v = (n: number) => (spokenCluster(n, false) ? 've' : 'v');

function litres(value: string, n: number): string {
  if (!Number.isInteger(n)) return `${value} LITRU`;
  return `${value} ${czechPlural(n, { one: 'LITR', few: 'LITRY', many: 'LITRŮ' })}`;
}

export const wrappedCs = {
  storiesTitle: 'Pivní rok 2026',
  close: 'Zavřít',
  share: 'Sdílet kartu',
  soundOff: 'Ztlumit zvuk',
  soundOn: 'Pustit zvuk',
  loading: 'Sčítám čárky…',
  offline: 'Pivní rok potřebuje internet. Zkus to, až chytíš signál.',
  empty: 'Letos tu ještě nemáš žádné pivo. Pivní rok se ukáže po prvním zápisu.',
  retry: 'Zkusit znovu',
  entry: 'Pivní rok 2026',
  total: {
    kicker: 'LETOS MÁŠ V NA PIVO',
    unit: (n: number) => czechPlural(n, PIVO),
    liters: (value: string, n: number) => `ZHRUBA ${litres(value, n)}.`,
    spend: (czk: string) => `ZA PIVO ASI ${czk} KČ.`,
    oneNight: (beers: number, date: string, pub: string | null) =>
      `${beers > 1 ? 'VŠECHNA ' : ''}${date}${pub ? ` V HOSPODĚ ${pub}` : ''}.`,
    oneNightSecret: (beers: number, date: string) => `${beers > 1 ? 'VŠECHNA ' : ''}${date} V TAJNÉ HOSPODĚ.`,
  },
  evenings: {
    kicker: 'TVOJE VEČERY',
    title: (n: number) => czechPlural(n, { one: 'VEČER NA PIVU', few: 'VEČERY NA PIVU', many: 'VEČERŮ NA PIVU' }),
    weekdays: ['PO', 'ÚT', 'ST', 'ČT', 'PÁ', 'SO', 'NE'],
    day: (weekday: number) => `Nejčastěji ${ON_DAY[weekday]}.`,
    month: (month: number) => `NEJVÍC PIV PADLO V ${MONTHS_IN[month]}.`,
  },
  pub: {
    kicker: 'TVOJE HOSPODA',
    secret: 'TAJNÁ HOSPODA',
    share: (n: number, total: number) => `${n} ${czechPlural(n, VECER)} ${z(total)}\u00A0${total}.`,
    all: (pubs: number, cities: number) =>
      cities > 0
        ? `CELKEM ${pubs} ${czechPlural(pubs, HOSPODA)} ${v(cities).toUpperCase()}\u00A0${cities} ${cities === 1 ? 'MĚSTĚ' : 'MĚSTECH'}.`
        : `CELKEM ${pubs} ${czechPlural(pubs, HOSPODA)}.`,
  },
  beer: {
    kicker: 'TVOJE PIVO',
    of: (total: number) => `${z(total)}\u00A0${total} ${czechPlural(total, { one: 'piva', few: 'piv', many: 'piv' })}`,
    more: 'K tomu:',
    rest: (n: number) => `${n} ${czechPlural(n, { one: 'další druh', few: 'další druhy', many: 'dalších druhů' })}`,
    times: (n: number) => `${n}×`,
  },
  crew: {
    kicker: 'TVOJE PARTA',
    reserved: 'REZERVOVÁNO',
    with: (instrumental: string) => `S ${instrumental}`,
    you: (name: string) => `Ty a ${name}`,
    evenings: (n: number) => `${n} ${czechPlural(n, VECER)}`,
    samePub: 've stejné hospodě.',
  },
  compare: {
    kicker: 'TY A OSTATNÍ',
    title: 'Natočeno nad\u00A0cejch.',
    beers: (beers: number, top: string, people: number, peopleText: string) =>
      `${beers} ${czechPlural(beers, PIVO)} TĚ ŘADÍ MEZI ${top}\u00A0% NEJPILNĚJŠÍCH ${z(people).toUpperCase()}\u00A0${peopleText} PIVAŘŮ.`,
    top: (top: string) => `TOP ${top}\u00A0%`,
    topWord: 'TOP',
    below: (share: string) => `POD ČÁROU ${share}\u00A0% PIVAŘŮ`,
    evenings: (top: string) => `TOLIK VEČERŮ MÁ JEN ${top}\u00A0% PIVAŘŮ.`,
    pub: (top: string) => `TAK ČASTO SEM CHODÍ JEN ${top}\u00A0% HOSTŮ.`,
    rank: 'POŘADÍ',
  },
  night: {
    kicker: 'TVŮJ NEJSILNĚJŠÍ VEČER',
    noPub: 'NA PIVU',
    row: 'PIVO',
    unit: (n: number) => czechPlural(n, PIVO),
  },
  type: {
    kicker: 'TVŮJ TYP',
    label: 'MŮJ TYP',
    year: 'PIVNÍ ROK 2026',
    number: (index: number, count: number) => `Č. ${index}/${count}`,
    beers: 'PIV',
    evenings: 'VEČERŮ',
    pub: 'HOSPODA',
    beer: 'PIVO',
    brand: 'NA PIVO',
    web: 'na-pivo.cz/rok',
    names: {
      'na-jedno': 'NA JEDNO',
      partak: 'PARŤÁK',
      objevitel: 'OBJEVITEL',
      ochutnavac: 'OCHUTNÁVAČ',
      stamgast: 'ŠTAMGAST',
      klasik: 'KLASIK',
      pohodar: 'POHODÁŘ',
    },
    mottos: {
      'na-jedno': 'Tentokrát to fakt platilo.',
      partak: 'Na pivo nikdy sólo.',
      objevitel: 'Půl města znáš od výčepu.',
      ochutnavac: 'Na jedné značce tě nikdo neudrží.',
      stamgast: 'Věrnost se cení. Hlavně u výčepu.',
      klasik: 'Proč měnit, co funguje.',
      pohodar: 'Pivo, když se hodí. Bez stresu.',
    },
  },
  shareSheet: {
    message: (web: string) => `Můj pivní rok 2026. Stáhni si Na pivo https://${web}`,
    story: 'Sdílet do story',
    save: 'Uložit obrázek',
    more: 'Poslat jinam',
    inInstagram: 'Obrázek je ve schránce. V Instagramu ho vlož do story.',
    copied: 'Obrázek je ve schránce. Vlož ho do story.',
    savedToPhotos: 'Obrázek je ve Fotkách.',
    shareError: 'Obrázek se nepovedlo připravit. Zkus to znovu.',
  },
};
