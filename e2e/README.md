# Lokální mobilní E2E

Maestro řídí iPhone 17 v simulátoru nebo Pixel 10 v emulátoru proti skutečnému Django backendu s vlastní SQLite a syntetickými daty. Sada neběží v GitHub Actions.

## Spuštění

Potřebuješ Node.js 24, Javu 17 nebo novější a aspoň 30 GiB volného místa. Pod 20 GiB runner ukončí vlastní běh kódem 75. Souběžně nespouštěj jiné mobilní buildy.

```sh
npm ci
(cd backend && uv sync --locked --extra prod)
npm run e2e:maestro:install
npm run e2e:build
npm run e2e:critical
npm run e2e:full -- e2e/tests/diary/
npm run e2e:blocked
```

Android: `npm run e2e:build:android` a `E2E_PLATFORM=android npm run e2e:full`. Runner nestahuje systémové obrazy, použije místní SDK.

Build je lokální `expo run:ios` bez EAS a bez `.env`. Po změně nativních závislostí ho zopakuj. Build odmítne existující `ios/` nebo `android/`; po kontrole ručních úprav je přesuň stranou. Ověřenou binárku a Maestro CLI lze mezi worktrees sdílet přes `E2E_APP_PATH` a `E2E_MAESTRO_PATH`. Tři průchody za sebou (`--stability`) patří k releasu nebo na výslovný pokyn.

## Tagy

`critical` a `full` vynechávají `blocked` a `legacy-ui`. `legacy-ui` mají scénáře, které ještě ovládají odstraněné obrazovky. Každý takový test má v hlavičce komentář s důvodem, hlídá to `__tests__/repoContracts.test.ts`.

## Souběh a úklid

Sloty 1–3 (`E2E_SLOT`) mají vlastní porty, simulátor a DB v `.e2e/runs/<id>/`. Runner zastaví jen vlastní procesy a simulátor. Po násilném konci nejdřív zkontroluj `owner.json`, `processes.json` a zámek slotu; `killall` nikdy nepoužívej. Na jednom stroji pouštěj jen jeden simulátor, souběžné studené starty vyčerpaly 90s timeout sdíleného agent-device daemonu. Pro nový čistý simulátor archivuj vlastní `.e2e/simulator-1.json` pod jiným jménem.

## Psaní testů

- Test patří do `e2e/tests/<oblast>/`, seed do `e2e/seeds/<scénář>.py`. `observe()` nevrací tokeny, e-maily ani GPS.
- Flow začne `../../maestro/reset.yaml`, pak `skip-onboarding.yaml` a `login.yaml`. Sdílené kroky nového vzhledu jsou v `e2e/maestro/`.
- `output.local.offline()` a `online()` skutečně zastaví a obnoví backend. Návrat do popředí ověř přes `../../maestro/foreground.yaml`, restart uprostřed výpadku přes `../../maestro/restart.yaml`.
- Asynchronní doručení ověřuj přes `output.local.poll(...)`. Opakuje jen čtení, nejvýš 30 s.
- U testu smazání nebo jiného citlivého zápisu vytvoř observer ještě před přihlášením v UI. Každý login mění deletion epoch.
- Poslední kontrola porovná skutečná data přes DB nebo API, ideálně po restartu. Úspěšný tap není ověření. Screenshot dělej jen bez přihlašovacích údajů a souřadnic.
- Na iOS platí oprávnění `all: deny`, poloha `inuse` a povolené fotky. Zamítnutí testuj overridem v `launchApp`.
- Sdílené helpery, config a produkční `testID` mění hlavní agent.
