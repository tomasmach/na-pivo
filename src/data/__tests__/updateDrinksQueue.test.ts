import AsyncStorage from '@react-native-async-storage/async-storage';
import {
  clearUpdateDrinksQueue,
  enqueueDrinkUpdate,
  flushUpdateDrinksQueue,
  removeQueuedDrinkUpdate,
  type DrinkUpdateEntry,
} from '../updateDrinksQueue';
import { updateDrink } from '../drinksClient';
import type { SubmitDrinkResult } from '../drinksClient';
import { flushDrinksQueue } from '../drinksQueue';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);

jest.mock('expo-secure-store', () => ({
  getItemAsync: jest.fn(async () => null),
  setItemAsync: jest.fn(async () => undefined),
  deleteItemAsync: jest.fn(async () => undefined),
}));

jest.mock('../drinksClient', () => ({
  ...jest.requireActual('../drinksClient'),
  updateDrink: jest.fn(async () => 'ok'),
}));

jest.mock('../drinksQueue', () => ({ flushDrinksQueue: jest.fn(async () => undefined) }));

// Account-bound cooldown behavior is exercised by drinkRateLimitRetry.test.ts.
jest.mock('../drinksRateLimit', () => ({
  ...jest.requireActual('../drinksRateLimit'),
  shouldPauseDrinkSync: jest.fn(async () => false),
}));

const STORAGE_KEY = 'na-pivo-update-drinks-queue';

async function readQueue(): Promise<DrinkUpdateEntry[]> {
  const raw = await AsyncStorage.getItem(STORAGE_KEY);
  return raw ? JSON.parse(raw) : [];
}

async function waitForExpectation(assertion: () => void | Promise<void>): Promise<void> {
  let lastError: unknown;
  for (let attempt = 0; attempt < 20; attempt += 1) {
    try {
      await assertion();
      return;
    } catch (error) {
      lastError = error;
      await Promise.resolve();
    }
  }
  throw lastError;
}

beforeEach(async () => {
  jest.clearAllMocks();
  (updateDrink as jest.Mock).mockResolvedValue('ok');
  await AsyncStorage.clear();
});

describe('enqueueDrinkUpdate', () => {
  it('sends the update and drops it from the queue on success', async () => {
    await enqueueDrinkUpdate({ client_id: 'a', beer_name: 'Kozel' });
    expect(updateDrink).toHaveBeenCalledWith('a', { beer_name: 'Kozel' }, expect.any(AbortSignal));
    expect(await readQueue()).toEqual([]);
  });

  it('keeps the latest name queued when the update must retry', async () => {
    (updateDrink as jest.Mock).mockResolvedValue('retry');
    await enqueueDrinkUpdate({ client_id: 'a', beer_name: 'Plzen' });
    await enqueueDrinkUpdate({ client_id: 'a', beer_name: 'Plzeň' });
    expect(await readQueue()).toEqual([{ client_id: 'a', beer_name: 'Plzeň' }]);
  });

  it('drops a permanently-rejected update from the queue', async () => {
    (updateDrink as jest.Mock).mockResolvedValue('permanent-error');
    await enqueueDrinkUpdate({ client_id: 'a', beer_name: 'Kozel' });
    expect(await readQueue()).toEqual([]);
  });
});

describe('removeQueuedDrinkUpdate', () => {
  it('removes a pending update without sending it again', async () => {
    (updateDrink as jest.Mock).mockResolvedValue('retry');
    await enqueueDrinkUpdate({ client_id: 'a', beer_name: 'Plzeň' });

    await expect(removeQueuedDrinkUpdate('a')).resolves.toBe(true);

    expect(await readQueue()).toEqual([]);
  });

  it('is a no-op when there is no pending update for the drink', async () => {
    await expect(removeQueuedDrinkUpdate('missing')).resolves.toBe(false);
  });

  it('keeps an update removed when removal runs during an in-flight flush', async () => {
    let resolveUpdate!: (value: SubmitDrinkResult) => void;
    (updateDrink as jest.Mock).mockReturnValueOnce(
      new Promise<SubmitDrinkResult>((resolve) => {
        resolveUpdate = resolve;
      }),
    );
    await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify([{ client_id: 'a', beer_name: 'Kozel' }]));

    const flushing = flushUpdateDrinksQueue();
    await waitForExpectation(() => expect(updateDrink).toHaveBeenCalledTimes(1));
    await expect(removeQueuedDrinkUpdate('a')).resolves.toBe(true);
    expect(await readQueue()).toEqual([]);

    resolveUpdate('retry');
    await flushing;
    expect(await readQueue()).toEqual([]);
  });
});

describe('flushUpdateDrinksQueue', () => {
  it('retries queued updates and keeps only retryable failures', async () => {
    (updateDrink as jest.Mock).mockResolvedValue('retry');
    await enqueueDrinkUpdate({ client_id: 'a', beer_name: 'Kozel' });
    await enqueueDrinkUpdate({ client_id: 'b', beer_name: 'Plzeň' });

    (updateDrink as jest.Mock).mockImplementation(async (clientId: string) =>
      clientId === 'a' ? 'ok' : 'retry',
    );
    await flushUpdateDrinksQueue();

    expect(await readQueue()).toEqual([{ client_id: 'b', beer_name: 'Plzeň' }]);
  });

  it('is a no-op on an empty queue', async () => {
    await flushUpdateDrinksQueue();
    expect(updateDrink).not.toHaveBeenCalled();
  });

  it('persists a newer update while an older delivery is still in flight', async () => {
    let resolveUpdate!: (value: SubmitDrinkResult) => void;
    // Every send retries so the trailing flush keeps both updates queued (the
    // point here is that the mid-flight enqueue is not clobbered).
    (updateDrink as jest.Mock).mockResolvedValue('retry');
    (updateDrink as jest.Mock).mockReturnValueOnce(
      new Promise<SubmitDrinkResult>((resolve) => {
        resolveUpdate = resolve;
      }),
    );

    const first = enqueueDrinkUpdate({ client_id: 'a', beer_name: 'Kozel' });
    await waitForExpectation(() => expect(updateDrink).toHaveBeenCalledTimes(1));

    const second = enqueueDrinkUpdate({ client_id: 'b', beer_name: 'Plzeň' });
    await waitForExpectation(async () => {
      expect((await readQueue()).map((entry) => entry.client_id)).toContain('b');
    });

    resolveUpdate('retry');
    await first;
    await second;
    expect((await readQueue()).map((entry) => entry.client_id).sort()).toEqual(['a', 'b']);
  });

  it('keeps a newer update for the same client_id when an older in-flight op settles', async () => {
    let resolveUpdate!: (value: SubmitDrinkResult) => void;
    // The trailing flush re-attempts but retries, so the newer name stays queued
    // (the point here is that the stale in-flight result does not clobber it).
    (updateDrink as jest.Mock).mockResolvedValue('retry');
    (updateDrink as jest.Mock).mockReturnValueOnce(
      new Promise<SubmitDrinkResult>((resolve) => {
        resolveUpdate = resolve;
      }),
    );

    const first = enqueueDrinkUpdate({ client_id: 'a', beer_name: 'Plzen' });
    await waitForExpectation(() => expect(updateDrink).toHaveBeenCalledTimes(1));

    const second = enqueueDrinkUpdate({ client_id: 'a', beer_name: 'Plzeň' });
    await waitForExpectation(async () => {
      expect(await readQueue()).toEqual([{ client_id: 'a', beer_name: 'Plzeň' }]);
    });

    resolveUpdate('ok');
    await first;
    await second;
    expect(await readQueue()).toEqual([{ client_id: 'a', beer_name: 'Plzeň' }]);
  });

  it('keeps the queue cleared when clear runs during an in-flight flush', async () => {
    let resolveUpdate!: (value: SubmitDrinkResult) => void;
    (updateDrink as jest.Mock).mockReturnValueOnce(
      new Promise<SubmitDrinkResult>((resolve) => {
        resolveUpdate = resolve;
      }),
    );
    await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify([{ client_id: 'a', beer_name: 'Kozel' }]));

    const flushing = flushUpdateDrinksQueue();
    await waitForExpectation(() => expect(updateDrink).toHaveBeenCalledTimes(1));
    await clearUpdateDrinksQueue();
    expect(await readQueue()).toEqual([]);

    resolveUpdate('retry');
    await flushing;
    expect(await readQueue()).toEqual([]);
  });

  it('runs exactly one trailing pass for a flush requested mid-flight', async () => {
    let resolveUpdate!: (value: SubmitDrinkResult) => void;
    (updateDrink as jest.Mock)
      .mockReturnValueOnce(
        new Promise<SubmitDrinkResult>((resolve) => {
          resolveUpdate = resolve;
        }),
      )
      .mockResolvedValue('retry');
    await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify([{ client_id: 'a', beer_name: 'Kozel' }]));

    const first = flushUpdateDrinksQueue();
    const second = flushUpdateDrinksQueue();
    await waitForExpectation(() => expect(updateDrink).toHaveBeenCalledTimes(1));
    // While the first pass is in flight, no second concurrent pass starts.
    expect(updateDrink).toHaveBeenCalledTimes(1);

    resolveUpdate('retry');
    await first;
    await second;
    // The mid-flight caller scheduled exactly one trailing pass — not zero (so a
    // mid-flush enqueue is retried) and not more than one (no busy loop).
    expect(updateDrink).toHaveBeenCalledTimes(2);
    expect(await readQueue()).toEqual([{ client_id: 'a', beer_name: 'Kozel' }]);
  });
});

describe('moving a drink to another pub and time', () => {
  const move = { client_id: 'a', drank_at: '2026-12-08T18:30:00.000Z', name: 'Lokál', lat: 50.09, lng: 14.43, city: 'Praha', external_id: 'mapy:1' };

  it('keeps the move queued across retries', async () => {
    (updateDrink as jest.Mock).mockResolvedValue('retry');
    await enqueueDrinkUpdate(move);
    expect(updateDrink).toHaveBeenCalledWith('a', { drank_at: move.drank_at, name: 'Lokál', lat: 50.09, lng: 14.43, city: 'Praha', external_id: 'mapy:1' }, expect.anything());
    expect(await readQueue()).toEqual([move]);
  });

  it('a later move replaces the whole pub and keeps an unsent rename', async () => {
    (updateDrink as jest.Mock).mockResolvedValue('retry');
    await enqueueDrinkUpdate({ client_id: 'a', beer_name: 'Kozel' });
    await enqueueDrinkUpdate(move);
    await enqueueDrinkUpdate({ client_id: 'a', drank_at: '2026-12-08T19:00:00.000Z', name: 'U Tygra', lat: 50.08, lng: 14.42, external_id: null });
    expect(await readQueue()).toEqual([
      { client_id: 'a', beer_name: 'Kozel', drank_at: '2026-12-08T19:00:00.000Z', name: 'U Tygra', lat: 50.08, lng: 14.42, external_id: null },
    ]);
  });

  it('drops a stored move without coordinates as unreadable', async () => {
    await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify([{ client_id: 'a', drank_at: move.drank_at, name: 'Lokál' }, { client_id: 'b', drank_at: 'never' }]));
    await flushUpdateDrinksQueue();
    expect(updateDrink).not.toHaveBeenCalled();
  });

  it('lets a drink still being posted land before its edit', async () => {
    const order: string[] = [];
    (flushDrinksQueue as jest.Mock).mockImplementationOnce(async () => {
      order.push('post');
    });
    (updateDrink as jest.Mock).mockImplementationOnce(async () => {
      order.push('patch');
      return 'ok';
    });
    await enqueueDrinkUpdate(move);
    expect(order).toEqual(['post', 'patch']);
  });
});
