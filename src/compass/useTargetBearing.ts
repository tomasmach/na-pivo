/**
 * Derives distance to the target pub from the user's position.
 */

import { useMemo } from 'react';
import { haversineMeters } from './distance';

export interface TargetBearingResult {
  distanceMeters: number | null;
}

export function useTargetBearing(
  userPos: { lat: number; lng: number } | null,
  // Only the coordinates are read, so a Pub OR a bare geo point (the Parta
  // "Ukaž na kompasu" focus target) both satisfy this.
  targetPub: { lat: number; lng: number } | null,
): TargetBearingResult {
  const userLat = userPos?.lat;
  const userLng = userPos?.lng;
  const targetLat = targetPub?.lat;
  const targetLng = targetPub?.lng;

  return useMemo(() => {
    if (userLat == null || userLng == null || targetLat == null || targetLng == null) {
      return { distanceMeters: null };
    }

    const distanceMeters = haversineMeters(
      { lat: userLat, lng: userLng },
      { lat: targetLat, lng: targetLng },
    );

    return { distanceMeters };
  }, [targetLat, targetLng, userLat, userLng]);
}
