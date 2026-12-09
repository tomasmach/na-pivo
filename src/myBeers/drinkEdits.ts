import { enqueueDelete, flushDeleteDrinksQueue } from '@/data/deleteDrinksQueue';
import { enqueueDrink, flushDrinksQueue, removeQueuedDrink, updateQueuedDrinkBeerName, updateQueuedDrinkPlaceTime } from '@/data/drinksQueue';
import { buildHistoricalDrinkEntry } from '@/data/drinksHistorySync';
import { geohash8 } from '@/data/geohash';
import type { Pub } from '@/data/pubs';
import { enqueueDrinkUpdate, removeQueuedDrinkUpdate } from '@/data/updateDrinksQueue';
import { deleteVisitByClientId, syncVisit } from '@/data/visitsSync';
import { isContextPubKey } from '@/drinks/drinkTypes';
import { useAccountStore } from '@/stores/accountStore';
import { findSessionByStart, rejectedFieldOf, useTallyStore, type DrinkFix, type TallyDrink, type TallyPub, type TallySession } from '@/stores/tallyStore';

function syncSession(startedAt: string): void {
  const { current, history } = useTallyStore.getState();
  const session = findSessionByStart(current, history, startedAt);
  if (session) syncVisit(session, new Date().toISOString());
}

/** Renames already logged drinks of one evening; offline the change waits in the queue. */
export function renameSessionDrinks(startedAt: string, drinks: TallyDrink[], beerName: string): void {
  const changed = drinks.filter((drink) => drink.beerName !== beerName);
  if (changed.length === 0) return;
  for (const drink of changed) useTallyStore.getState().updateDrinkNameInSession(startedAt, drink.id, beerName);
  syncSession(startedAt);
  for (const drink of changed) {
    void updateQueuedDrinkBeerName(drink.id, beerName).then((state) => {
      if (state !== 'queued') void enqueueDrinkUpdate({ client_id: drink.id, beer_name: beerName });
    });
  }
}

/** Deletes one logged drink; the evening's visit goes too when it was the last one. */
export function deleteSessionDrink(startedAt: string, drinkId: string): boolean {
  const removed = useTallyStore.getState().removeDrinkFromSession(startedAt, drinkId);
  if (!removed) return false;
  const { current, history } = useTallyStore.getState();
  const left = [current, ...history].find((session) => session?.clientId === removed.sessionClientId);
  if (removed.remainingDrinks > 0 && left) syncVisit(left, new Date().toISOString());
  else if (removed.remainingDrinks === 0) deleteVisitByClientId(removed.sessionClientId);
  void removeQueuedDrinkUpdate(removed.drinkId);
  void removeQueuedDrink(removed.drinkId).then((pulledFromQueue) => {
    // Persist a DELETE before waiting for an in-flight POST. The
    // server's removal tombstone also protects a restart in between.
    if (!pulledFromQueue) {
      useAccountStore.getState().forgetDiaryDrink(removed.drinkId);
      void enqueueDelete(removed.drinkId, { deliver: false })
        .then(() => flushDrinksQueue())
        .then(() => flushDeleteDrinksQueue())
        .catch(() => undefined);
    }
  });
  return true;
}

/** Corrects a drink the server refused and sends it again under its own client_id; offline it waits in the queue. */
export function fixSessionDrink(startedAt: string, drink: TallyDrink, fix: DrinkFix): boolean {
  const store = useTallyStore.getState();
  if (!store.fixDrinkInSession(startedAt, drink.id, fix)) return false;
  const { current, history } = useTallyStore.getState();
  const session = findSessionByStart(current, history, startedAt);
  if (!session) return false;
  syncVisit(session, new Date().toISOString());
  const fixed = session.drinks.find((candidate) => candidate.id === drink.id);
  const entry = fixed ? buildHistoricalDrinkEntry(session, fixed) : null;
  if (!entry) {
    store.markDrinkRejected(drink.id, rejectedFieldOf(drink));
    return false;
  }
  void enqueueDrink(entry).then((delivered) => {
    if (delivered) useTallyStore.getState().markDrinkSynced(drink.id);
  });
  return true;
}

/** Moves one logged drink to another pub and/or time; offline the change waits in the queue. */
export function moveSessionDrink(startedAt: string, drinkId: string, change: { at: string; pub?: Pub }): boolean {
  const { current, history } = useTallyStore.getState();
  const session = [current, ...history].find(
    (candidate): candidate is TallySession => !!candidate && candidate.startedAt === startedAt && candidate.drinks.some((drink) => drink.id === drinkId),
  );
  if (!session) return false;
  const { pub, at } = change;
  const externalId = pub && pub.id && !pub.id.startsWith('tally:') ? pub.id : null;
  const place: TallyPub = pub
    ? { pubKey: geohash8(pub.lat, pub.lng), pubName: pub.name, pubCity: pub.city, ...(externalId ? { pubExternalId: externalId } : {}) }
    : session;
  const moved = useTallyStore.getState().moveDrinkInSession(startedAt, drinkId, place, at);
  if (!moved) return false;

  const now = new Date().toISOString();
  if (moved.fromClientId !== moved.to.clientId) {
    if (moved.from && moved.from.drinks.length > 0) syncVisit(moved.from, now);
    else if (!isContextPubKey(session.pubKey)) deleteVisitByClientId(moved.fromClientId);
  }
  syncVisit(moved.to, now);

  const wirePub = pub ? { name: pub.name, lat: pub.lat, lng: pub.lng, city: pub.city, externalId } : undefined;
  const city = wirePub?.city?.trim();
  void updateQueuedDrinkPlaceTime(drinkId, { drankAt: at, pub: wirePub }).then(() =>
    enqueueDrinkUpdate({
      client_id: drinkId,
      drank_at: at,
      ...(wirePub ? { name: wirePub.name, lat: wirePub.lat, lng: wirePub.lng, external_id: wirePub.externalId, ...(city ? { city } : {}) } : {}),
    }),
  );
  return true;
}
