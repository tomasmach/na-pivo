# Na pivo

Česká appka o hospodách a pivu s reálnými uživateli na iOS a Androidu. Expo/React Native v kořeni, Django backend v `backend/`.

- Vzhled a texty UI: `DESIGN.md`. Produktová rozhodnutí a jejich důvody: `docs/decisions/`.
- Kontroly: `npm run typecheck`, `npm run lint`, `npm test`; backend `cd backend && uv run pytest` a `uv run ruff check`.
- Lokální běh: `npm run dev` (macOS: lokální backend, Metro a iOS simulátor), `npm run dev -- --metro` bez nativního buildu, na pozadí `npm run dev:detached` a `npm run dev:stop`. Prázdnou DB naseje `cd backend && uv run python manage.py seed_dev_3_0`.
- Práce jde na `dev`. `main` je přesně to, co je ve storech, a mění se jen releasem nebo hotfixem.
- Nikdy sám: `eas update`, EAS build, release do storů, backend deploy (`api-*` tag) ani zápis do produkce. Před prvním zápisem při ověřování vypiš efektivní base URL; když to není `localhost`, `127.0.0.1`, `10.0.2.2` nebo dev LAN host, zastav.

## Provoz

- Hotovou změnu commitni a pushni bez ptaní a napiš, kde leží. Artefakty běhu (screenshoty, poznámky) do commitu nepatří.
- PR na `dev` rebasuj jen při konfliktu, když `dev` od posledního zeleného CI změnil stejné soubory, nebo když PR i `dev` přidaly migraci.
- Vlastní PR autora `tomasmach` mergni na Machův pokyn přes `gh pr merge --admin --match-head-commit <SHA>`, když je jedinou překážkou povinné review. Předtím musí být zelené povinné kontroly a žádný otevřený blokující nález.
- Hotfix vzniká z `main` (mobil) nebo z posledního `api-*` tagu (backend) ve větvi `fix/*` a po vydání se mergne zpět do `dev`. Že fix leží na `dev`, ověř přes `git merge-base --is-ancestor <commit> origin/dev`.
- OTA jen na výslovný pokyn a jen z `main`: `eas update --channel preview`, ověřit, pak `eas update:republish --destination-channel production`.
- U každé změny řekni jednou větou, kdy se projeví: lokálně hned, po `api-*` deployi, nebo až s novým buildem či OTA. Nový nativní modul, config plugin nebo nativní závislost potřebuje nový build.
- Mobilní E2E pouštěj jen na dotčenou složku (`npm run e2e:full -- e2e/tests/diary/`), celá sada trvá hodinu.
- Po merge PR smaž v pracovním worktree `ios/`, `android/`, `.expo/dev-client-ios-*`, `node_modules`, `backend/.venv` a jeho složku `Napivo-*` v DerivedData (shoda `WorkspacePath`). Sdílené cache a simulátory nech.
