import React, { useEffect, useRef, useState } from 'react';
import { View } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';

import { TALK_MESSAGE_MAX } from '@/data/partaChatClient';
import type { ActivityResponseKind } from '@/data/friendsClient';
import { fetchPlanDetail } from '@/data/partaPlansClient';
import { t } from '@/i18n';

import { Input } from '../../components/forms';
import { Icon, type IconName } from '../../components/Icon';
import { Sheet } from '../../components/overlays';
import { Button, Press, T } from '../../components/ui';
import { nvBack } from '../../navigation';
import { C, s } from '../../theme';
import { toast } from '../../ui/store';
import { usePartaStore } from './partaStore';
import { respondToPlan } from './planActions';
import { reloadTalk, useTalkStore } from './talkStore';

/** iOS cuts off the caron of a closing "ď", which reaches past the letter's own width. */
const NBSP = '\u00A0';

const ANSWERS: { key: ActivityResponseKind; label: () => string; icon: IconName }[] = [
  { key: 'going', label: () => t.nv.parta.rsvpGoing, icon: 'check' },
  { key: 'maybe', label: () => t.nv.parta.rsvpMaybe, icon: 'circle-question-mark' },
  { key: 'cant', label: () => t.nv.parta.rsvpCant, icon: 'x' },
];

/** "Dorazíš taky?": the answer to a ping or plan with an optional message for its Domluva. */
export function AnswerSheet() {
  const router = useRouter();
  const { id = '' } = useLocalSearchParams<{ id: string }>();
  const plan = usePartaStore((st) => st.plans?.find((p) => p.id === id) ?? null);
  const draftKey = `answer:${id}`;
  const draft = useTalkStore((st) => st.drafts[draftKey] ?? '');
  const [picked, setPicked] = useState<ActivityResponseKind | null>(null);
  /** The message on its way; the field keeps showing it while the draft is already gone. */
  const [onItsWay, setOnItsWay] = useState<string | null>(null);
  const busy = onItsWay !== null;
  const sending = useRef(false);
  // Closed while a request runs, the sheet must not close the screen under it afterwards.
  const open = useRef(true);
  useEffect(() => {
    open.current = true;
    return () => {
      open.current = false;
    };
  }, []);

  // Opened from a talk before Parta loaded, the ticket is not in memory yet.
  const missing = !plan;
  useEffect(() => {
    if (!missing || !id) return;
    void fetchPlanDetail(id).then((detail) => {
      if (detail && detail !== 'gone') {
        usePartaStore.getState().upsertPlan(detail.plan);
        return;
      }
      if (!open.current) return;
      toast({ kind: 'error', title: detail === 'gone' ? t.nv.parta.planGone : t.nv.parta.failed, icon: 'circle-alert' });
      nvBack(router);
    });
  }, [id, missing, router]);

  const answer = picked ?? plan?.myResponse ?? null;
  const message = draft.trim();
  const unchanged = answer === plan?.myResponse && !message;

  async function send() {
    if (!plan || !answer || sending.current) return;
    sending.current = true;
    setOnItsWay(message);
    const { setDraft } = useTalkStore.getState();
    // Gone from the draft while it is on its way, so opening the sheet again cannot send it twice.
    setDraft(draftKey, '');
    const outcome = await respondToPlan(plan, answer, message);
    sending.current = false;
    if (outcome === 'refused') {
      setDraft(draftKey, message);
      setOnItsWay(null);
      return;
    }
    toast(
      outcome === 'queued'
        ? { kind: 'offline', title: t.nv.parta.answerQueued, icon: 'cloud-off' }
        : { kind: 'saved', title: t.nv.parta.answerSent, icon: 'check' },
    );
    void reloadTalk(id);
    if (open.current) nvBack(router);
  }

  return (
    <Sheet
      title={t.nv.parta.answerTitle}
      footer={<Button testID="answer-send" label={`${t.nv.parta.answerSend}${NBSP}`} icon="send" height={56} disabled={!plan || !answer || unchanged || busy} onPress={() => void send()} />}
    >
      <View accessibilityRole="radiogroup" style={[s.row, { gap: 6 }]}>
        {ANSWERS.map((a) => {
          const on = a.key === answer;
          return (
            <Press
              key={a.key}
              haptic
              testID={`answer-${a.key}`}
              onPress={() => setPicked(a.key)}
              accessibilityRole="radio"
              accessibilityState={{ checked: on }}
              accessibilityLabel={a.label()}
              style={[s.fill, s.row, { height: 48, borderRadius: 24, justifyContent: 'center', gap: 6, backgroundColor: on ? C.white : C.control }]}
            >
              <Icon name={a.icon} size={16} color={on ? C.black : C.white} />
              <T s={15} w={700} c={on ? C.black : C.white} numberOfLines={1}>
                {a.label()}
              </T>
            </Press>
          );
        })}
      </View>
      <View style={{ gap: 10 }}>
        <Input
          testID="answer-message"
          value={onItsWay ?? draft}
          editable={!busy}
          onChangeText={(text) => useTalkStore.getState().setDraft(draftKey, text)}
          placeholder={t.nv.parta.answerPlaceholder}
          accessibilityLabel={t.nv.parta.answerPlaceholder}
          maxLength={TALK_MESSAGE_MAX}
          icon="message-circle"
          height={52}
        />
        <T s={14} w={500} c={C.muted} style={{ paddingHorizontal: 4 }}>
          {t.nv.parta.answerAudience}
        </T>
      </View>
    </Sheet>
  );
}
