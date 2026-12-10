import React from 'react';
import { useRouter } from 'expo-router';
import { create } from 'zustand';

import { BEER_DEGREES, CZ_REGIONS, type BeerDegree, type CzRegion } from '@/data/beersClient';
import { t } from '@/i18n';
import { nvBack } from '@/newlook/navigation';

import { Icon } from '../../components/Icon';
import { Sheet } from '../../components/overlays';
import { Card, Row, T } from '../../components/ui';
import { C } from '../../theme';

/** The region and degrees the beer ranking is filtered to, and the city of the pub ranking; null is everything. */
export const useRankingRegion = create<{
  region: CzRegion | null;
  degree: BeerDegree | null;
  city: string | null;
  /** Cities the open pub list knows, for the city sheet. */
  cities: string[];
  /** Best first, or the bottom of the ranking first. */
  order: 'best' | 'bottom';
  setOrder: (order: 'best' | 'bottom') => void;
  set: (region: CzRegion | null) => void;
  setDegree: (degree: BeerDegree | null) => void;
  setCity: (city: string | null) => void;
  setCities: (cities: string[]) => void;
}>((set) => ({
  region: null,
  degree: null,
  city: null,
  cities: [],
  order: 'best',
  setOrder: (order) => set({ order }),
  set: (region) => set({ region }),
  setDegree: (degree) => set({ degree }),
  setCity: (city) => set({ city }),
  setCities: (cities) => set({ cities }),
}));

export function CitySheet() {
  const router = useRouter();
  const p = t.nv.piva.pubs;
  const current = useRankingRegion((st) => st.city);
  const cities = useRankingRegion((st) => st.cities);
  // A picked city stays pickable even when the other list does not know it.
  const options: (string | null)[] = [null, ...(current && !cities.includes(current) ? [current] : []), ...cities];
  return (
    <Sheet title={p.cityTitle} top={110}>
      <Card>
        {options.map((city, i) => (
          <Row
            key={city ?? 'all'}
            last={i === options.length - 1}
            title={city ?? p.city}
            titleColor={city === current ? C.yellow : C.white}
            trailing={city === current ? <Icon name="check" size={18} color={C.yellow} /> : null}
            onPress={() => {
              useRankingRegion.getState().setCity(city);
              nvBack(router);
            }}
          />
        ))}
      </Card>
    </Sheet>
  );
}

export function degreeLabel(degree: BeerDegree | null): string {
  return degree ? t.nv.piva.degrees[degree] : t.nv.piva.degreeAll;
}

export function DegreeSheet() {
  const router = useRouter();
  const p = t.nv.piva;
  const current = useRankingRegion((st) => st.degree);
  const options: (BeerDegree | null)[] = [null, ...BEER_DEGREES];
  return (
    <Sheet title={p.degreeTitle} scroll={false}>
      <Card>
        {options.map((degree, i) => (
          <Row
            key={degree ?? 'all'}
            last={i === options.length - 1}
            title={degree ? p.degrees[degree] : p.degreeAllOption}
            titleColor={degree === current ? C.yellow : C.white}
            trailing={degree === current ? <Icon name="check" size={18} color={C.yellow} /> : null}
            onPress={() => {
              useRankingRegion.getState().setDegree(degree);
              nvBack(router);
            }}
          />
        ))}
      </Card>
    </Sheet>
  );
}

export function regionLabel(region: CzRegion | null): string {
  return region ? t.nv.piva.regions[region] : t.nv.piva.region;
}

export function RegionSheet() {
  const router = useRouter();
  const p = t.nv.piva;
  const current = useRankingRegion((st) => st.region);
  const options: (CzRegion | null)[] = [null, ...CZ_REGIONS];
  const pick = (region: CzRegion | null) => {
    useRankingRegion.getState().set(region);
    nvBack(router);
  };
  return (
    <Sheet title={p.regionTitle} top={110}>
      <T s={15} c={C.text2} lh={1.4} style={{ marginTop: -8 }}>
        {p.regionSub}
      </T>
      <Card>
        {options.map((region, i) => (
          <Row
            key={region ?? 'all'}
            last={i === options.length - 1}
            title={regionLabel(region)}
            titleColor={region === current ? C.yellow : C.white}
            trailing={region === current ? <Icon name="check" size={18} color={C.yellow} /> : null}
            onPress={() => pick(region)}
          />
        ))}
      </Card>
    </Sheet>
  );
}
