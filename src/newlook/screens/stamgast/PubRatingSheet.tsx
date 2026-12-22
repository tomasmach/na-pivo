import React, { useState } from 'react';
import { Image, View } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';

import { generateUuidV4 } from '@/data/account';
import type { BeerCheckInVisibility } from '@/data/beerCheckinsClient';
import { pickAndPrepareBeerPhoto, type BeerPhotoSource } from '@/data/beerPhotoPicker';
import { enqueueBeerPhoto, persistBeerPhotoLocally } from '@/data/beerPhotosQueue';
import { t } from '@/i18n';
import { nvBack } from '@/newlook/navigation';
import { savePubRating } from '@/data/pubRatingsSync';
import { MAX_PUB_TAGS, PUB_NOTE_MAX_LENGTH, PUB_TAGS, selectPubRating, usePubRatingsStore, type PubTag } from '@/stores/pubRatingsStore';
import { useVycepStore } from '@/stores/vycepStore';

import { FieldLabel, Input } from '../../components/forms';
import { Icon } from '../../components/Icon';
import { Sheet } from '../../components/overlays';
import { Button, Chip, ChipWrap, Press, T } from '../../components/ui';
import { dialog, toast } from '../../ui/store';
import { photoPermissionDialog } from '../../ui/photoPermission';
import { C, s } from '../../theme';

const VISIBILITIES: BeerCheckInVisibility[] = ['private', 'friends', 'public'];

/** Route `/nv/palec`: stars, up to three tags, a note and a photo for one pub. */
export function PubVerdictSheet() {
  const router = useRouter();
  const r = t.nv.piva.pubRating;
  const br = t.nv.piva.rating;
  const params = useLocalSearchParams<{ pubKey?: string; name?: string; sub?: string }>();
  const pubKey = params.pubKey ?? '';
  const saved = usePubRatingsStore(selectPubRating(pubKey));
  const [stars, setStars] = useState(saved?.stars ?? 0);
  const [tags, setTags] = useState<PubTag[]>(saved?.tags ?? []);
  const [note, setNote] = useState(saved?.note ?? '');
  const shareDefault = useVycepStore((st) => st.shareDefault);
  const [visibility, setVisibility] = useState<BeerCheckInVisibility>(shareDefault);
  const [photoUri, setPhotoUri] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const toggleTag = (tag: PubTag) =>
    setTags((prev) => (prev.includes(tag) ? prev.filter((x) => x !== tag) : prev.length < MAX_PUB_TAGS ? [...prev, tag] : prev));

  const pickPhoto = () => {
    const pick = (source: BeerPhotoSource) =>
      void pickAndPrepareBeerPhoto(source).then((result) => {
        if (result.status === 'picked') setPhotoUri(result.uri);
        else if (result.status === 'error') toast({ kind: 'error', title: br.photoFailed });
        else if (result.status === 'denied' || result.status === 'denied-permanent') photoPermissionDialog(result.status);
      });
    dialog({
      title: br.photo,
      actions: [
        { label: t.photoDiary.takePhoto, kind: 'primary', onPress: () => pick('camera') },
        { label: t.photoDiary.pickFromLibrary, kind: 'raised', onPress: () => pick('library') },
      ],
    });
  };

  const chooseVisibility = () =>
    dialog({
      title: br.visibilityTitle,
      actions: VISIBILITIES.map((v) => ({ label: br.visibilityOptions[v], kind: v === visibility ? 'primary' : 'raised', onPress: () => setVisibility(v) })),
    });

  const remove = () =>
    dialog({
      title: r.removeTitle,
      body: r.removeBody,
      actions: [
        { label: r.keep },
        {
          label: r.removeConfirm,
          kind: 'danger',
          onPress: () => {
            savePubRating(pubKey, { stars: undefined, tags: undefined, note: undefined });
            nvBack(router);
            toast({ kind: 'info', title: r.removed, icon: 'trash' });
          },
        },
      ],
    });

  const save = () => {
    if (!pubKey || !stars || saving) return;
    setSaving(true);
    savePubRating(pubKey, { stars, tags, note, ...(params.name ? { name: params.name } : {}) });
    if (photoUri) {
      const clientId = generateUuidV4();
      void persistBeerPhotoLocally(photoUri, clientId).then((localUri) =>
        enqueueBeerPhoto({
          clientId,
          localUri,
          caption: params.name ?? '',
          pubCacheKey: pubKey,
          pubName: params.name || undefined,
          visibility,
          takenAt: new Date().toISOString(),
        }),
      );
    }
    nvBack(router);
    toast({ kind: 'saved', title: r.saved, icon: 'star' });
  };

  return (
    <Sheet title={params.name} top={130} footer={<Button height={60} label={r.save} disabled={!pubKey || !stars || saving} onPress={save} />}>
      {params.sub ? (
        <T s={14} c={C.muted} style={{ marginTop: -16 }}>
          {params.sub}
        </T>
      ) : null}
      <View style={{ alignItems: 'center', gap: 8 }}>
        <View style={[s.row, { gap: 8 }]}>
          {[1, 2, 3, 4, 5].map((n) => (
            <Press key={n} haptic onPress={() => setStars(n)} accessibilityRole="button" accessibilityState={{ selected: n === stars }} accessibilityLabel={br.starsA11y(n)}>
              <Icon name="star" size={46} color={n <= stars ? C.yellow : C.muted} fill={n <= stars ? C.yellow : 'none'} strokeWidth={1.5} />
            </Press>
          ))}
        </View>
        <T s={16} w={700}>
          {r.verdict[stars] ?? ''}
        </T>
      </View>
      <View style={{ gap: 12 }}>
        <FieldLabel>{br.tagsLabel}</FieldLabel>
        <ChipWrap>
          {PUB_TAGS.map((tag) => (
            <Chip key={tag} label={r.tags[tag]} active={tags.includes(tag)} plain onPress={() => toggleTag(tag)} />
          ))}
        </ChipWrap>
      </View>
      <Input multiline value={note} onChangeText={setNote} placeholder={r.notePlaceholder} maxLength={PUB_NOTE_MAX_LENGTH} />
      <View style={[s.row, { gap: 10 }]}>
        {photoUri ? (
          <View style={{ width: 72, height: 72, borderRadius: 14, overflow: 'hidden' }}>
            <Image source={{ uri: photoUri }} style={{ width: '100%', height: '100%' }} />
            <Press
              onPress={() => setPhotoUri(null)}
              style={[{ position: 'absolute', right: 4, top: 4, width: 20, height: 20, borderRadius: 10, backgroundColor: C.onYellowMuted }, s.center]}
            >
              <Icon name="x" size={12} />
            </Press>
          </View>
        ) : null}
        <Press onPress={pickPhoto} style={[{ width: 72, height: 72, borderRadius: 14, borderWidth: 1.5, borderColor: C.lineStrong, gap: 4 }, s.center]}>
          <Icon name="camera" size={18} color={C.yellow} />
          <T s={12} w={600}>
            {br.photo}
          </T>
        </Press>
      </View>
      {photoUri ? (
        <Press onPress={chooseVisibility} style={[s.row, { height: 48, borderRadius: 16, paddingHorizontal: 14, gap: 10, backgroundColor: C.card }]}>
          <Icon name={visibility === 'public' ? 'globe' : visibility === 'friends' ? 'users' : 'lock'} size={18} color={C.yellow} />
          <T s={15} w={600} style={s.fill}>
            {br.visibility[visibility]}
          </T>
          <T s={14} c={C.muted}>
            {br.change}
          </T>
          <Icon name="chevron-right" size={14} color={C.muted} />
        </Press>
      ) : null}
      <View style={[s.row, { gap: 8, alignItems: 'flex-start' }]}>
        <Icon name="info" size={14} color={C.muted} />
        <T s={13} c={C.muted} style={s.fill}>
          {r.hint}
        </T>
      </View>
      {saved?.stars ? (
        <Press onPress={remove} accessibilityRole="button" style={[s.row, { height: 44, gap: 8, alignSelf: 'flex-start' }]}>
          <Icon name="trash" size={16} color={C.text2} />
          <T s={15} w={600} c={C.text2}>
            {r.remove}
          </T>
        </Press>
      ) : null}
    </Sheet>
  );
}
