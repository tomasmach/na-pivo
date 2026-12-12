// English mirror of ./wrapped.cs.ts. Keys must match (en.test.ts).
import { englishPlural } from '../enHelpers';
import type { wrappedCs } from './wrapped.cs';

const MONTHS = ['JANUARY', 'FEBRUARY', 'MARCH', 'APRIL', 'MAY', 'JUNE', 'JULY', 'AUGUST', 'SEPTEMBER', 'OCTOBER', 'NOVEMBER', 'DECEMBER'];
const DAYS = ['Mondays', 'Tuesdays', 'Wednesdays', 'Thursdays', 'Fridays', 'Saturdays', 'Sundays'];

export const wrappedEn: typeof wrappedCs = {
  storiesTitle: 'Beer year 2026',
  close: 'Close',
  share: 'Share card',
  soundOff: 'Mute sound',
  soundOn: 'Play sound',
  loading: 'Counting the tally…',
  offline: 'Your beer year needs the internet. Try again once you have signal.',
  empty: 'No beers this year yet. Your beer year shows up after your first one.',
  retry: 'Try again',
  entry: 'Beer year 2026',
  total: {
    kicker: 'THIS YEAR IN NA PIVO',
    unit: (n: number) => englishPlural(n, { one: 'BEER', other: 'BEERS' }),
    liters: (value: string, n: number) => `ABOUT ${value} ${n === 1 ? 'LITRE' : 'LITRES'}.`,
    spend: (czk: string) => `ABOUT ${czk} CZK ON BEER.`,
    oneNight: (beers: number, date: string, pub: string | null) => `${beers > 1 ? 'ALL ' : ''}ON ${date}${pub ? ` AT ${pub}` : ''}.`,
    oneNightSecret: (beers: number, date: string) => `${beers > 1 ? 'ALL ' : ''}ON ${date} AT A SECRET PUB.`,
  },
  evenings: {
    kicker: 'YOUR NIGHTS',
    title: (n: number) => englishPlural(n, { one: 'NIGHT OUT', other: 'NIGHTS OUT' }),
    weekdays: ['MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU'],
    day: (weekday: number) => `Mostly on ${DAYS[weekday]}.`,
    month: (month: number) => `MOST BEERS IN ${MONTHS[month]}.`,
  },
  pub: {
    kicker: 'YOUR PUB',
    secret: 'SECRET PUB',
    share: (n: number, total: number) => `${n} of ${total} nights.`,
    all: (pubs: number, cities: number) =>
      cities > 0
        ? `${pubs} ${englishPlural(pubs, { one: 'PUB', other: 'PUBS' })} IN ${cities} ${englishPlural(cities, { one: 'CITY', other: 'CITIES' })}.`
        : `${pubs} ${englishPlural(pubs, { one: 'PUB', other: 'PUBS' })} IN TOTAL.`,
  },
  beer: {
    kicker: 'YOUR BEER',
    of: (total: number) => `of ${total} ${englishPlural(total, { one: 'beer', other: 'beers' })}`,
    more: 'Plus:',
    rest: (n: number) => `${n} more ${englishPlural(n, { one: 'kind', other: 'kinds' })}`,
    times: (n: number) => `${n}×`,
  },
  crew: {
    kicker: 'YOUR CREW',
    reserved: 'RESERVED',
    with: (instrumental: string) => `With ${instrumental}`,
    you: (name: string) => `You and ${name}`,
    evenings: (n: number) => `${n} ${englishPlural(n, { one: 'night', other: 'nights' })}`,
    samePub: 'at the same pub.',
  },
  compare: {
    kicker: 'YOU VS EVERYONE',
    title: 'Poured past the line.',
    beers: (beers: number, top: string, _people: number, peopleText: string) =>
      `${beers} ${englishPlural(beers, { one: 'BEER', other: 'BEERS' })} PUT YOU IN THE TOP ${top}% OF ${peopleText} BEER LOVERS.`,
    top: (top: string) => `TOP ${top}%`,
    topWord: 'TOP',
    below: (share: string) => `${share}% OF BEER LOVERS BELOW THE LINE`,
    evenings: (top: string) => `ONLY ${top}% OF BEER LOVERS HAD THIS MANY NIGHTS OUT.`,
    pub: (top: string) => `ONLY ${top}% OF ITS GUESTS CAME THIS OFTEN.`,
    rank: 'RANK',
  },
  night: {
    kicker: 'YOUR BIGGEST NIGHT',
    noPub: 'NIGHT OUT',
    row: 'BEER',
    unit: (n: number) => englishPlural(n, { one: 'BEER', other: 'BEERS' }),
  },
  type: {
    kicker: 'YOUR TYPE',
    label: 'MY TYPE',
    year: 'BEER YEAR 2026',
    number: (index: number, count: number) => `NO. ${index}/${count}`,
    beers: 'BEERS',
    evenings: 'NIGHTS',
    pub: 'PUB',
    beer: 'BEER',
    brand: 'NA PIVO',
    web: 'na-pivo.cz/year',
    names: {
      'na-jedno': 'JUST ONE',
      partak: 'BUDDY',
      objevitel: 'EXPLORER',
      ochutnavac: 'TASTER',
      stamgast: 'REGULAR',
      klasik: 'CLASSIC',
      pohodar: 'EASYGOER',
    },
    mottos: {
      'na-jedno': 'This time it really was just one.',
      partak: 'Never out for a beer alone.',
      objevitel: 'You know half the town from the bar.',
      ochutnavac: 'No single brand can keep you.',
      stamgast: 'Loyalty pays. Especially at the bar.',
      klasik: 'Why change what works.',
      pohodar: 'A beer when it fits. No stress.',
    },
  },
  shareSheet: {
    message: (web: string) => `My beer year 2026. Get Na pivo https://${web}`,
    story: 'Share to story',
    save: 'Save image',
    more: 'Send elsewhere',
    inInstagram: 'The image is on your clipboard. Paste it into your Instagram story.',
    copied: 'The image is on your clipboard. Paste it into your story.',
    savedToPhotos: 'The image is in Photos.',
    shareError: 'Could not prepare the image. Try again.',
  },
};
