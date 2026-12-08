import type { SharedValue } from 'react-native-reanimated';

import { intlLocale } from '@/i18n';

import type { WrappedCardKind, WrappedData } from '../model';
import type { Surface } from '../parts';

export type CardProps = {
  data: WrappedData;
  t: SharedValue<number>;
  /** Rendered into the 1080 × 1920 story image instead of the phone. */
  story: boolean;
  index: number;
  count: number;
  /** The person hides pub names (Nastavení). */
  secret: boolean;
};

export const SURFACE: Record<WrappedCardKind, Surface> = {
  total: 'yellow',
  evenings: 'ink',
  pub: 'yellow',
  beer: 'board',
  compare: 'yellow',
  crew: 'ink',
  night: 'yellow',
  type: 'ink',
};

/** "2026-09-12" as a local calendar day. */
export function dayDate(day: string): Date {
  const [y, m, d] = day.split('-').map(Number);
  return new Date(y, (m ?? 1) - 1, d ?? 1);
}

/** "12. ZÁŘÍ" */
export function dayMonth(day: string): string {
  return dayDate(day).toLocaleDateString(intlLocale, { day: 'numeric', month: 'long' }).toUpperCase();
}

/** "14. 8. 2026" */
export function dayFull(day: string): string {
  return dayDate(day).toLocaleDateString(intlLocale, { day: 'numeric', month: 'numeric', year: 'numeric' });
}

export function decimal(value: number): string {
  return value.toLocaleString(intlLocale, { maximumFractionDigits: 1 });
}

function roundedTop(topPercent: number): number {
  return topPercent >= 1 ? Math.ceil(topPercent) : Math.ceil(topPercent * 10) / 10;
}

/** "5" for top 4.82 %, "0,4" under one percent: always rounded up, never flattering past the truth. */
export function topShare(topPercent: number): string {
  return roundedTop(topPercent).toLocaleString(intlLocale, { maximumFractionDigits: 1 });
}

/** "95" for top 4.82 %, "99,6" for top 0.4 %: everyone under the person's line, from the same rounded share. */
export function belowShare(topPercent: number): string {
  return (100 - roundedTop(topPercent)).toLocaleString(intlLocale, { maximumFractionDigits: 1 });
}

export function whole(value: number): string {
  return Math.round(value).toLocaleString(intlLocale);
}
