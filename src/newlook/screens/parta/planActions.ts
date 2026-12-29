import { Platform } from 'react-native';
import * as Linking from 'expo-linking';

import { generateUuidV4 } from '@/data/account';
import {
  endFriendPubActivity,
  respondToActivity,
  type ActivityResponseKind,
  type FriendProfile,
} from '@/data/friendsClient';
import { enqueueFriendOp, isRetriableFriendError, queueFriendOps } from '@/data/friendsQueue';
import { snapshotGeneration } from '@/data/friendsSnapshot';
import type { PartaPlan } from '@/data/partaPlansClient';
import { t } from '@/i18n';
import { useSettingsStore } from '@/stores/settingsStore';
import { buildNavigationUrl } from '@/utils/maps';

import { dialog, toast } from '../../ui/store';
import { personName, planTime, planTitle } from './partaModel';
import { usePartaStore } from './partaStore';

const EVENING_HOURS = 4;

/** Route to the plan's place: coordinates when known, else the typed address. */
export function navigationUrl(plan: PartaPlan): string | null {
  const provider = useSettingsStore.getState().navigationProvider;
  if (plan.lat != null && plan.lng != null) return buildNavigationUrl({ lat: plan.lat, lng: plan.lng }, provider);
  const query = plan.address.trim();
  if (!query) return null;
  if (provider === 'mapy') return `https://mapy.com/fnc/v1/search?${new URLSearchParams({ query }).toString()}`;
  return `https://www.google.com/maps/dir/?${new URLSearchParams({ api: '1', destination: query }).toString()}`;
}

export async function openNavigation(plan: PartaPlan): Promise<boolean> {
  const url = navigationUrl(plan);
  if (!url) return false;
  await Linking.openURL(url);
  return true;
}

/**
 * Opens the system "new event" form prefilled with the plan, so nothing is
 * written without the user confirming it. iOS 17+ and Android need no calendar
 * permission for that form; older iOS asks once. Native module: needs a new build.
 */
export async function addPlanToCalendar(plan: PartaPlan): Promise<'saved' | 'closed' | 'failed'> {
  try {
    const Calendar = await import('expo-calendar/legacy');
    const start = new Date(planTime(plan));
    const event = {
      title: planTitle(plan),
      startDate: start,
      endDate: new Date(start.getTime() + EVENING_HOURS * 60 * 60 * 1000),
      location: plan.address || plan.name,
      notes: plan.message || undefined,
    };
    let result;
    try {
      result = await Calendar.createEventInCalendarAsync(event);
    } catch (error) {
      if (Platform.OS !== 'ios') throw error;
      const permission = await Calendar.requestCalendarPermissionsAsync();
      if (!permission.granted) return 'failed';
      result = await Calendar.createEventInCalendarAsync(event);
    }
    // Android only ever reports "done"; iOS tells a save from a close.
    return result.action === 'saved' ? 'saved' : 'closed';
  } catch {
    return 'failed';
  }
}

/**
 * Answers a ping or plan, with an optional message for its Domluva. Without a signal both wait
 * in the queue; the message keeps its client id, so a request that did get through adds no copy.
 */
export async function respondToPlan(plan: Pick<PartaPlan, 'id' | 'myResponse'>, response: ActivityResponseKind, message = ''): Promise<'sent' | 'queued' | 'refused'> {
  const store = usePartaStore.getState();
  store.setMyResponse(plan.id, response);
  const clientId = generateUuidV4();
  const generation = snapshotGeneration();
  const result = await respondToActivity(plan.id, response, message ? { clientId, body: message } : undefined);
  if (result.ok) return 'sent';
  // Signed out meanwhile: neither the answer nor the message belongs to the next account.
  if (generation !== snapshotGeneration()) return 'refused';
  if (isRetriableFriendError(result)) {
    // A connection that carries nothing takes the whole timeout again, so the sheet does not wait for the delivery.
    await queueFriendOps([
      { op: 'rsvp', activityId: plan.id, response },
      ...(message ? [{ op: 'talk-message' as const, activityId: plan.id, clientId, body: message, at: new Date().toISOString() }] : []),
    ]);
    return 'queued';
  }
  store.setMyResponse(plan.id, plan.myResponse);
  toast({ kind: 'error', title: result.detail, icon: 'circle-alert' });
  return 'refused';
}

/** Jdu / Možná / Nemůžu tapped under a push, before any ticket is on screen. */
export async function answerFromPush(activityId: string, response: ActivityResponseKind): Promise<void> {
  const previous = usePartaStore.getState().plans?.find((plan) => plan.id === activityId)?.myResponse ?? null;
  const outcome = await respondToPlan({ id: activityId, myResponse: previous }, response);
  if (outcome === 'queued') toast({ kind: 'offline', title: t.nv.parta.answerQueued, icon: 'cloud-off' });
}

/** Ends my own pub ping after a confirm; without signal the end waits in the friends queue. */
export function endPing(plan: PartaPlan, onEnded?: () => void): void {
  dialog({
    title: t.nv.parta.endPingTitle,
    body: t.nv.parta.endPingBody,
    actions: [
      { label: t.nv.parta.back },
      {
        label: t.nv.parta.endPingConfirm,
        kind: 'danger',
        onPress: () =>
          void endFriendPubActivity(plan.id).then(async (result) => {
            if (!result.ok && !isRetriableFriendError(result)) {
              toast({ kind: 'error', title: result.detail, icon: 'circle-alert' });
              return;
            }
            if (!result.ok) await enqueueFriendOp({ op: 'end', clientId: plan.id, activityId: plan.id });
            usePartaStore.getState().removePlan(plan.id);
            toast(result.ok ? { kind: 'info', title: t.nv.parta.pingEnded, icon: 'beer' } : { kind: 'offline', title: t.nv.parta.pingEndQueued, icon: 'cloud-off' });
            onEnded?.();
          }),
      },
    ],
  });
}
