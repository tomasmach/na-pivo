/**
 * Test mock for expo-font (native module, untranspiled ESM source).
 * Tests run as if every font has loaded.
 */

export function useFonts(): [boolean, Error | null] {
  return [true, null];
}
