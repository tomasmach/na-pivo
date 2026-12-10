import { useState } from 'react';
import { Share } from 'react-native';

import { fetchFriendInviteCode, type FriendInvite } from '@/data/friendsClient';
import { trackUiInteraction } from '@/data/uxTelemetry';
import { t } from '@/i18n';
import { selectIsSignedIn, useAccountStore } from '@/stores/accountStore';

import { useNvRouter } from '../../duo/details';
import { toast } from '../../ui/store';

export function friendInviteLink(invite: FriendInvite | null | 'loading'): string {
  return invite && invite !== 'loading' ? invite.webUrl || invite.url : '';
}

export async function shareFriendInvite(link: string): Promise<void> {
  trackUiInteraction('friend_invite_share', 'share');
  if (!link) return toast({ kind: 'offline', title: t.friends.codeOffline });
  await Share.share({ message: t.friends.shareMessage(link) }).catch(() => undefined);
}

export function useSendFriendInvite() {
  const router = useNvRouter();
  const signedIn = useAccountStore(selectIsSignedIn);
  const needsNickname = useAccountStore((st) => signedIn && st.profile != null && !st.profile.nickname?.trim());
  const [busy, setBusy] = useState(false);
  const send = async () => {
    if (!signedIn || needsNickname) return router.push('/nv/sprava-party');
    if (busy) return;
    setBusy(true);
    const account = useAccountStore.getState().session?.accountId;
    const invite = await fetchFriendInviteCode();
    setBusy(false);
    if (useAccountStore.getState().session?.accountId !== account) return;
    await shareFriendInvite(friendInviteLink(invite));
  };
  return { send, busy };
}
