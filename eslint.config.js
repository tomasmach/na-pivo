// https://docs.expo.dev/guides/using-eslint/
const { defineConfig } = require('eslint/config');
const expoConfig = require("eslint-config-expo/flat");

module.exports = defineConfig([
  // Global ignore: the Django backend (its .venv alone is ~7k files).
  { ignores: ["backend/**"] },
  expoConfig,
  {
    ignores: ["dist/*"],
    settings: {
      // Prefer TypeScript's resolver for typed ESM packages whose conditional
      // exports are valid for Metro/tsc but not understood by the Node resolver.
      "import/resolver": {
        typescript: true,
        node: true,
      },
    },
  },
  {
    // A modal route keeps its sheet in one half of the open iPhone Duo.
    files: ["**/*.{ts,tsx}"],
    ignores: ["src/__mocks__/**", "**/__tests__/**"],
    rules: {
      "no-restricted-imports": ["error", {
        paths: [{
          name: "react-native",
          importNames: ["Modal"],
          message: "Use Sheet from '@/newlook/components/overlays' on a modal route.",
        }],
        patterns: [{
          group: ["redux", "@reduxjs/*", "react-redux", "@tanstack/react-query", "react-query", "swr", "axios"],
          message: "Use a Zustand store in src/stores and a client in src/data built on apiFetch.",
        }],
      }],
    },
  },
  {
    // Node CLI scripts run under CommonJS, where __dirname/require exist.
    files: ["scripts/**/*.js"],
    languageOptions: {
      sourceType: "commonjs",
      globals: {
        __dirname: "readonly",
        require: "readonly",
        module: "writable",
        process: "readonly",
        console: "readonly",
      },
    },
  }
]);
