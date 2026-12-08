import React from 'react';
import { Platform, Text, type StyleProp, type TextProps, type TextStyle } from 'react-native';
import { useFonts } from 'expo-font';

const WRAPPED_FONTS = {
  'ArchivoBlack-Regular': require('../../../../assets/fonts/ArchivoBlack-Regular.ttf'),
  'SpaceMono-Bold': require('../../../../assets/fonts/SpaceMono-Bold.ttf'),
} as const;

/** Wrapped faces load with the recap, not with the app. */
export function useWrappedFonts(): boolean {
  const [loaded, error] = useFonts(WRAPPED_FONTS);
  return loaded || Boolean(error);
}

const ARCHIVO = 'ArchivoBlack-Regular';
const MONO = 'SpaceMono-Bold';

/** Archivo Black digits are all 0.667 em wide, capitals about 0.77 em. */
export const ARCHIVO_DIGIT = 0.667;
/** Capitals with a ring or accent (Ů, Á) rise above the cap height, so their lines need this much height to keep it. */
export const ARCHIVO_ACCENTED_LINE = 1.3;
export const ARCHIVO_UPPER = 0.78;

const noPad = Platform.OS === 'android' ? ({ includeFontPadding: false } as const) : null;

export function archivo(size: number, color: string, lineHeight = 1): TextStyle {
  return { fontFamily: ARCHIVO, fontSize: size, color, lineHeight: Math.round(size * lineHeight), ...noPad };
}

export function mono(size: number, color: string, letterSpacing = 1): TextStyle {
  return { fontFamily: MONO, fontSize: size, color, letterSpacing, lineHeight: Math.round(size * 1.45), ...noPad };
}

type WTextProps = TextProps & { style?: StyleProp<TextStyle> };

/** Wrapped text never grows with Dynamic Type past the point where the card breaks. */
export function WText(props: WTextProps) {
  return <Text maxFontSizeMultiplier={1} allowFontScaling={false} {...props} />;
}
