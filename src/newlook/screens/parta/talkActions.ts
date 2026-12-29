import { generateUuidV4 } from '@/data/account';
import { reportProfileContent } from '@/data/auth';
import { enqueueFriendOp, isRetriableFriendError } from '@/data/friendsQueue';
import { snapshotGeneration } from '@/data/friendsSnapshot';
import { deleteTalkMessage, sendTalkMessage, updateTalk, type TalkMessage } from '@/data/partaChatClient';
import { t } from '@/i18n';
import { usePartaSignalStore } from '@/stores/partaSignalStore';

import { dialog, toast } from '../../ui/store';
import { usePartaStore } from './partaStore';
import { dropMessage, dropPending, reloadTalk, setPending, useTalkStore } from './talkStore';

/** Sends one message. Without a signal it waits in the queue; a refusal gives the text back to the field. */
export async function sendMessage(activityId: string, body: string): Promise<void> {
  const clientId = generateUuidV4();
  const at = new Date().toISOString();
  const generation = snapshotGeneration();
  setPending(activityId, { clientId, body, at, sending: true });
  const result = await sendTalkMessage(activityId, clientId, body);
  // Signed out meanwhile: the text belongs to the previous account.
  if (generation !== snapshotGeneration()) return;
  if (result.ok) {
    // It stays on screen as "sending" until a load brings the delivered copy.
    await reloadTalk(activityId);
    return;
  }
  if (isRetriableFriendError(result)) {
    setPending(activityId, { clientId, body, at, sending: false });
    await enqueueFriendOp({ op: 'talk-message', activityId, clientId, body, at });
    await reloadTalk(activityId);
    return;
  }
  dropPending(activityId, clientId);
  const { drafts, setDraft } = useTalkStore.getState();
  if (!drafts[activityId]) setDraft(activityId, body);
  toast({ kind: 'error', title: result.detail, icon: 'circle-alert' });
  void reloadTalk(activityId);
}

export function askDeleteMessage(activityId: string, message: TalkMessage): void {
  dialog({
    title: t.nv.parta.talkDeleteTitle,
    body: t.nv.parta.talkDeleteBody,
    actions: [
      { label: t.nv.parta.back },
      {
        label: t.nv.parta.talkDelete,
        kind: 'danger',
        onPress: () =>
          void deleteTalkMessage(message.id).then((res) => {
            if (res.ok) dropMessage(activityId, message.id);
            else toast({ kind: 'error', title: res.detail, icon: 'circle-alert' });
          }),
      },
    ],
  });
}

export function askReportMessage(message: TalkMessage): void {
  dialog({
    title: t.nv.parta.talkReportTitle,
    body: t.nv.parta.talkReportBody,
    actions: [
      { label: t.nv.parta.back },
      {
        label: t.nv.parta.report,
        kind: 'danger',
        onPress: () =>
          void reportProfileContent({ targetAccountId: message.account.id, reason: 'other', messageId: message.id }).then((res) =>
            toast(
              res.ok
                ? { kind: 'saved', title: t.nv.parta.reported, sub: t.nv.parta.reportedSub, icon: 'flag' }
                : { kind: 'error', title: t.nv.parta.reportPersonError, icon: 'circle-alert' },
            ),
          ),
      },
    ],
  });
}

export function askMute(activityId: string, muted: boolean): void {
  dialog({
    title: t.nv.parta.talk,
    body: muted ? t.nv.parta.talkMutedBody : t.nv.parta.talkMuteBody,
    actions: [
      { label: t.nv.parta.back },
      {
        label: muted ? t.nv.parta.talkUnmute : t.nv.parta.talkMute,
        kind: 'primary',
        onPress: () => {
          const generation = snapshotGeneration();
          void updateTalk(activityId, { muted: !muted }).then((res) => {
            if (generation !== snapshotGeneration()) return;
            if (!res.ok) {
              toast({ kind: 'error', title: res.detail, icon: 'circle-alert' });
              return;
            }
            usePartaSignalStore.getState().setUnreadMessages(res.unreadMessages);
            usePartaStore.getState().patchChat(activityId, { muted: !muted });
            toast({ kind: 'saved', title: muted ? t.nv.parta.talkUnmuted : t.nv.parta.talkMuted, icon: muted ? 'bell-ring' : 'bell-off' });
            void reloadTalk(activityId);
          });
        },
      },
    ],
  });
}
