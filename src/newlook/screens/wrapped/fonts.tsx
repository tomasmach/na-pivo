import React from 'react';
import { Platform, Text, type StyleProp, type TextProps, type TextStyle } from 'react-native';

import { display as appDisplay, font } from '../../theme';

/** Sofia Sans Extra Condensed tabular digits are 0.46 em wide, capitals about 0.42 em. */
export const DISPLAY_DIGIT = 0.46;
export const DISPLAY_UPPER = 0.42;
/** A ring over a capital (Ů) rises above the trimmed line box on iOS, so lines that can carry one need this much height to keep it. */
export const DISPLAY_ACCENTED_LINE = 1.2;

const noPad = Platform.OS === 'android' ? ({ includeFontPadding: false } as const) : null;

export function display(size: number, color: string, lineHeight = 1): TextStyle {
  return { ...appDisplay(size, color, lineHeight), ...noPad };
}

export function body(size: number, color: string, letterSpacing = 1): TextStyle {
  return { ...font(size, 700, color), letterSpacing, lineHeight: Math.round(size * 1.3), ...noPad };
}

type WTextProps = TextProps & { style?: StyleProp<TextStyle> };

/** Wrapped text never grows with Dynamic Type past the point where the card breaks. */
export function WText(props: WTextProps) {
  return <Text maxFontSizeMultiplier={1} allowFontScaling={false} {...props} />;
}
