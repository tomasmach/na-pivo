import { useEffect, useState } from 'react';
import { usePathname, useRouter, type Href } from 'expo-router';

import { isLocalE2E } from '@/data/localE2E';
import { REDESIGN_LETTER_VERSION } from '@/data/localReleaseNote';
import { getCurrentAppVersion } from '@/data/releaseNotesClient';
import { t } from '@/i18n';
import {
  getSeenPubReminderOnboardingVersion,
  markPubReminderOnboardingSeen,
  shouldShowPubReminderOnboarding,
} from '@/notifications/pubReminderOnboarding';
import { badgeName } from '@/profile/badgeText';
import { getSeenNicknameNudgeVersion, markNicknameNudgeSeen, shouldShowNicknameNudge } from '@/profile/nicknameNudge';
import { useAccountBadges } from '@/profile/useAccountBadges';
import { selectNeedsNickname, useAccountStore } from '@/stores/accountStore';
import { useBadgeStore } from '@/stores/badgeStore';
import { useLaunchModalMutex } from '@/stores/launchModalMutex';
import { useOnboardingStore } from '@/stores/onboardingStore';
import { useReleaseStore } from '@/stores/releaseStore';
import { useSettingsStore, waitForSettingsHydration } from '@/stores/settingsStore';
import { markPublicNightsAsked, shouldAskPublicNights } from '@/vycep/publicNightsAsk';

import { toast } from '../../ui/store';
import { inWrappedSeason } from '../wrapped/model';
import { prefetchWrapped } from '../wrapped/useWrapped';
import { wrappedSeen, wrappedSeenNow } from '../wrapped/wrappedSeen';
import { badgeIcon, observeLevel, useMe } from './profilModel';

const TAB_PATHS = new Set(['/nv', '/nv/kompas', '/nv/piva', '/nv/stamgast', '/nv/vycep', '/nv/parta']);

let levelCheck: string | null = null;
let nudgeChecked = false;
let reminderChecked = false;
let publicNightsChecked = false;
let letterOpened = false;
let wrappedChecked: string | null = null;
let wrappedReady: string | null = null;
let openSheet: string | null = null;

function release(id: string) {
  useLaunchModalMutex.getState().release(id);
}

/**
 * The new look has no BadgeHost, nickname nudge or pub-reminder explainer of
 * its own, so the header avatar, which sits on every tab, raises them: a medal
 * toast when a badge goes up, the level-up sheet once per new level, the
 * one-time ask to post nights publicly, the beer year once per install when it
 * has loaded with beers in it, and the pub-reminder offer and the nickname
 * prompt once per app version. The redesign letter comes before all of them, so
 * they wait until the release check settles. Sheets only open over a tab, one at
 * a time: each holds the launch-modal mutex until the user is back on a tab.
 */
export function useProfilWatchers() {
  const router = useRouter();
  const pathname = usePathname();
  const onTab = TAB_PATHS.has(pathname);
  const accountId = useAccountStore((s) => s.profile?.id ?? null);
  const sessionAccount = useAccountStore((s) => s.session?.accountId ?? null);
  const needsNickname = useAccountStore(selectNeedsNickname);
  const firstLaunch = useOnboardingStore((s) => s.firstLaunchSession);
  const remindersOn = useSettingsStore((s) => s.pubReminderEnabled);
  const holder = useLaunchModalMutex((s) => s.holder);
  const releaseSettled = useReleaseStore((s) => s.checkSettled);
  const letterPending = useReleaseStore((s) => s.pendingNote?.version === REDESIGN_LETTER_VERSION);
  const states = useAccountBadges();
  const { xp, isSignedIn } = useMe();
  const level = xp?.level ?? null;
  const [hydrated, setHydrated] = useState(() => useBadgeStore.persist.hasHydrated());
  const [wrappedLoaded, setWrappedLoaded] = useState(0);

  useEffect(() => useBadgeStore.persist.onFinishHydration(() => setHydrated(true)), []);

  useEffect(() => {
    if (!onTab || !openSheet) return;
    release(openSheet);
    openSheet = null;
  }, [onTab]);

  useEffect(() => {
    if (!hydrated || !accountId || !states) return;
    const raised = useBadgeStore
      .getState()
      .observe(accountId, Object.fromEntries(states.map((state) => [state.key, state.tier])));
    const medals = states.filter((state) => raised.includes(state.key));
    const first = medals[0];
    if (!first) return;
    toast({
      kind: 'medal',
      icon: badgeIcon(first.key),
      title: medals.length === 1 ? t.badges.toastOne(badgeName(first)) : t.badges.toastMany(medals.length),
      sub: medals.length === 1 ? undefined : medals.map((state) => badgeName(state)).join(', '),
      href: medals.length === 1 ? `/nv/odznak?id=${first.key}` : '/nv/odznaky',
    });
  }, [accountId, hydrated, states]);

  useEffect(() => {
    const open = (id: string, href: Href) => {
      openSheet = id;
      router.push(href);
    };

    if (!releaseSettled) return;

    if (onTab && letterPending && !firstLaunch && !letterOpened) {
      if (useLaunchModalMutex.getState().claim('letter')) {
        letterOpened = true;
        open('letter', '/nv/vzkaz');
      }
    }

    if (onTab && !firstLaunch && sessionAccount && wrappedChecked !== sessionAccount && !isLocalE2E() && inWrappedSeason(new Date())) {
      wrappedChecked = sessionAccount;
      const account = sessionAccount;
      void (async () => {
        if ((await wrappedSeen()) || !(await prefetchWrapped(account))) return;
        wrappedReady = account;
        setWrappedLoaded((n) => n + 1);
      })();
    }

    if (onTab && wrappedReady != null) {
      if (wrappedReady !== sessionAccount || wrappedSeenNow() || !inWrappedSeason(new Date())) {
        wrappedReady = null;
      } else if (useLaunchModalMutex.getState().claim('wrapped')) {
        wrappedReady = null;
        open('wrapped', '/nv/wrapped');
      }
    }

    if (onTab && !firstLaunch && !publicNightsChecked) {
      if (useLaunchModalMutex.getState().claim('public-nights')) {
        publicNightsChecked = true;
        void shouldAskPublicNights().then((ask) => {
          if (!ask) {
            release('public-nights');
            return;
          }
          void markPublicNightsAsked();
          open('public-nights', '/nv/verejne-noci');
        });
      }
    }

    if (onTab && isSignedIn && accountId && level != null) {
      const key = `${accountId}:${level}`;
      if (levelCheck !== key && useLaunchModalMutex.getState().claim('level-up')) {
        levelCheck = key;
        void observeLevel(accountId, level).then((up) => {
          if (up) open('level-up', { pathname: '/nv/novy-level', params: { since: up.since } });
          else release('level-up');
        });
      }
    }

    if (onTab && !firstLaunch && !remindersOn && !reminderChecked) {
      if (useLaunchModalMutex.getState().claim('pub-reminder')) {
        reminderChecked = true;
        const version = getCurrentAppVersion();
        void (async () => {
          await waitForSettingsHydration();
          const seenVersion = await getSeenPubReminderOnboardingVersion();
          const pubReminderEnabled = useSettingsStore.getState().pubReminderEnabled;
          if (!shouldShowPubReminderOnboarding({ currentVersion: version, seenVersion, pubReminderEnabled })) {
            release('pub-reminder');
            return;
          }
          await markPubReminderOnboardingSeen(version);
          open('pub-reminder', '/nv/pripominky');
        })();
      }
    }

    if (onTab && needsNickname && !firstLaunch && !nudgeChecked) {
      if (useLaunchModalMutex.getState().claim('nickname')) {
        nudgeChecked = true;
        const version = getCurrentAppVersion();
        void getSeenNicknameNudgeVersion().then((seen) => {
          if (!shouldShowNicknameNudge({ currentVersion: version, seenVersion: seen })) {
            release('nickname');
            return;
          }
          void markNicknameNudgeSeen(version);
          open('nickname', '/nv/dokoncit-ucet');
        });
      }
    }
  }, [accountId, firstLaunch, holder, isSignedIn, letterPending, level, needsNickname, onTab, releaseSettled, remindersOn, router, sessionAccount, wrappedLoaded]);
}
