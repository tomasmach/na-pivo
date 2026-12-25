import React, { useEffect, useRef, useState } from 'react';
import { AppState, Keyboard, Linking, View } from 'react-native';
import * as Location from 'expo-location';
import MapView, { PROVIDER_GOOGLE, type Region } from 'react-native-maps';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { nvBack } from '@/newlook/navigation';

import { ensureLocationPermission } from '@/compass/permissions';
import { t } from '@/i18n';
import { enablePubReminderNotifications, type PubReminderEnableResult } from '@/notifications/pubReminderNotifications';
import { useSettingsStore, type HomePoint } from '@/stores/settingsStore';
import { geocodeHomeAddress } from '@/transit/homeGeocode';

import { BackHeader, Screen } from '../../components/chrome';
import { Input, PageTitle } from '../../components/forms';
import { Icon } from '../../components/Icon';
import { Sheet } from '../../components/overlays';
import { Button, D, Kicker, Press, Row, T, Tile } from '../../components/ui';
import { C, s } from '../../theme';
import { toast } from '../../ui/store';
import { GRAY_MAP } from '../kompas/NvMap';

type PubReminderEnableFailureReason = Extract<PubReminderEnableResult, { ok: false }>['reason'];

const CZECHIA: Region = { latitude: 49.8175, longitude: 15.473, latitudeDelta: 4.5, longitudeDelta: 4.5 };
const STREET_DELTA = 0.014;

export function DomovskyBodScreen() {
  const router = useRouter();
  const copy = t.nv.stamgast;
  const saved = useSettingsStore((st) => st.homePoint);
  const mapRef = useRef<MapView>(null);
  const [address, setAddress] = useState('');
  const [point, setPoint] = useState<HomePoint | null>(saved);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const moveTo = (next: HomePoint) => {
    setPoint(next);
    setError('');
    mapRef.current?.animateToRegion({ latitude: next.lat, longitude: next.lng, latitudeDelta: STREET_DELTA, longitudeDelta: STREET_DELTA }, 300);
  };

  const find = async () => {
    const query = address.trim();
    if (!query) {
      setError(t.homePoint.emptyQueryError);
      return;
    }
    if (busy) return;
    setBusy(true);
    Keyboard.dismiss();
    try {
      const found = await geocodeHomeAddress(query, new AbortController().signal);
      if (found) moveTo(found);
      else setError(t.homePoint.notFoundError);
    } catch {
      setError(t.homePoint.searchFailedError);
    } finally {
      setBusy(false);
    }
  };

  const locate = async () => {
    if (busy) return;
    setBusy(true);
    try {
      if ((await ensureLocationPermission()) !== 'granted') {
        setError(t.homePoint.permissionDenied);
        return;
      }
      const position = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced });
      moveTo({ lat: position.coords.latitude, lng: position.coords.longitude });
    } catch {
      setError(t.addPub.locationUnavailable);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen
      header={<BackHeader />}
      footer={
        <Button
          label={copy.homeSave}
          disabled={!point}
          onPress={() => {
            if (!point) return;
            useSettingsStore.getState().setHomePoint(point);
            nvBack(router);
            toast({ kind: 'saved', title: copy.homeSaved, sub: copy.homeSavedSub, icon: 'house' });
          }}
        />
      }
      gap={16}
    >
      <PageTitle title={copy.homeTitle} />
      <T s={16} w={500} c={C.text2} style={{ marginTop: -8 }}>
        {copy.homeQuestion}
      </T>
      <View style={[s.row, { minHeight: 58, borderRadius: 18, paddingHorizontal: 14, gap: 12, backgroundColor: C.card, borderWidth: 1, borderColor: error ? C.danger : C.tint }]}>
        <Icon name="house" size={18} color={C.muted} />
        <View style={s.fill}>
          <T s={12} c={C.muted}>
            {copy.homeAddress}
          </T>
          <Input
            value={address}
            onChangeText={(value) => {
              setAddress(value);
              setError('');
            }}
            onSubmitEditing={() => void find()}
            returnKeyType="search"
            height={24}
            focusRing={false}
            style={{ backgroundColor: 'transparent', borderWidth: 0, paddingHorizontal: 0, minHeight: 24 }}
          />
        </View>
      </View>
      {error ? (
        <T s={14} w={500} c={C.danger} style={{ marginTop: -8 }}>
          {error}
        </T>
      ) : null}
      <View style={[s.row, { gap: 10 }]}>
        <Button label={copy.homeFind} icon="search" kind="raised" flex height={48} disabled={busy} onPress={() => void find()} />
        <Button label={copy.homeMine} icon="locate-fixed" kind="raised" flex height={48} disabled={busy} onPress={() => void locate()} />
      </View>
      <View style={{ height: 300, borderRadius: 24, overflow: 'hidden', borderWidth: 1, borderColor: C.hairline }}>
        <MapView
          ref={mapRef}
          provider={PROVIDER_GOOGLE}
          style={{ flex: 1 }}
          customMapStyle={GRAY_MAP}
          initialRegion={saved ? { latitude: saved.lat, longitude: saved.lng, latitudeDelta: STREET_DELTA, longitudeDelta: STREET_DELTA } : CZECHIA}
          userInterfaceStyle="dark"
          onPress={(event) => moveTo({ lat: event.nativeEvent.coordinate.latitude, lng: event.nativeEvent.coordinate.longitude })}
          onRegionChangeComplete={(region, details) => {
            if (details?.isGesture && point) setPoint({ lat: region.latitude, lng: region.longitude });
          }}
        />
        {point ? (
          <View pointerEvents="none" style={[{ position: 'absolute', top: 0, bottom: 0, left: 0, right: 0 }, s.center]}>
            <View style={[{ width: 64, height: 64, borderRadius: 32, backgroundColor: '#FFC40033' }, s.center]}>
              <View style={[{ width: 40, height: 40, borderRadius: 20, backgroundColor: C.yellow, borderWidth: 2, borderColor: C.black }, s.center]}>
                <Icon name="house" size={18} color={C.black} />
              </View>
            </View>
          </View>
        ) : null}
      </View>
      <T s={15} w={600}>
        {copy.homeAdjust}
      </T>
      <T s={13} c={C.muted} lh={1.45}>
        {copy.homePrivacy}
      </T>
    </Screen>
  );
}

/** "Až sedneš do hospody, cinknu ti." The offer, then what the phone will ask for. */
export function PripominkySheet() {
  const router = useRouter();
  const copy = t.nv.stamgast;
  // Settings opens the sheet straight at the permissions; the user already chose to turn it on.
  const fromSettings = useLocalSearchParams<{ krok?: string }>().krok === 'povoleni';
  const [step, setStep] = useState<'offer' | 'perms'>(fromSettings ? 'perms' : 'offer');
  const [denied, setDenied] = useState<PubReminderEnableFailureReason | null>(null);
  const [busy, setBusy] = useState(false);
  // Coming back from the system settings may have fixed the permission, so offer the switch again.
  useEffect(() => {
    const sub = AppState.addEventListener('change', (state) => {
      if (state === 'active') setDenied(null);
    });
    return () => sub.remove();
  }, []);
  const failure = denied ? t.settings.pubReminders.denied[denied] : null;
  if (step === 'offer') {
    return (
      <Sheet closeIcon={false} scroll={false}>
        <View style={[{ width: 64, height: 64, borderRadius: 18, backgroundColor: C.control }, s.center]}>
          <Icon name="bell-ring" size={28} color={C.yellow} />
        </View>
        <View style={{ gap: 10 }}>
          <Kicker>{copy.remindKicker}</Kicker>
          <D s={38}>{copy.remindTitle}</D>
          <T s={15} c={C.text2} lh={1.45}>
            {copy.remindBody}
          </T>
        </View>
        <Button label={copy.remindShow} onPress={() => setStep('perms')} />
        <Press onPress={() => nvBack(router)} style={{ alignItems: 'center', paddingBottom: 6 }}>
          <T s={15} w={700} c={C.text2}>
            {copy.remindLater}
          </T>
        </Press>
      </Sheet>
    );
  }
  return (
    <Sheet closeIcon={false} scroll={false}>
      <View style={{ gap: 10 }}>
        <D s={30}>{failure ? failure.title : copy.remindPermsTitle}</D>
        <T s={15} c={C.text2} lh={1.45}>
          {failure ? failure.body : copy.remindPermsBody}
        </T>
      </View>
      <View>
        <Row leading={<Tile icon="bell" color={C.white} size={36} />} title={copy.remindNotif} titleWeight={700} sub={copy.remindNotifSub} />
        <Row leading={<Tile icon="map-pin" color={C.white} size={36} />} title={copy.remindAlways} titleWeight={700} sub={copy.remindAlwaysSub} />
        <Row last leading={<Tile icon="shield-check" color={C.white} size={36} />} title={copy.remindNoTrack} titleWeight={700} sub={copy.remindNoTrackSub} />
      </View>
      {failure ? (
        <Button label={copy.openSettings} onPress={() => void Linking.openSettings()} />
      ) : (
        <Button
          label={copy.remindEnable}
          disabled={busy}
          onPress={async () => {
            setBusy(true);
            const result = await enablePubReminderNotifications();
            setBusy(false);
            useSettingsStore.getState().setPubReminderEnabled(result.ok);
            if (!result.ok) {
              setDenied(result.reason);
              return;
            }
            nvBack(router);
            toast({ kind: 'saved', title: copy.remindOn, sub: copy.remindOnSub, icon: 'bell-ring' });
          }}
        />
      )}
      <Press
        onPress={() => {
          if (fromSettings) return nvBack(router);
          setDenied(null);
          setStep('offer');
        }}
        style={{ alignItems: 'center', paddingBottom: 6 }}>
        <T s={15} w={700} c={C.text2}>
          {copy.back}
        </T>
      </Press>
    </Sheet>
  );
}
