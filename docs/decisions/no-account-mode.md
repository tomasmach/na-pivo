# Appka bez účtu

Bez účtu je appka plná k prohlížení i k vlastnímu zápisu, ale nic nesdílí s druhými. Zápisy jdou na server i tak, pod anonymním účtem zařízení. Telemetrie taky, s účtem, pokud už existuje.

- Zamčená funkce je nabídka, ne chyba. Reakce zůstávají vidět a ťuknutí otevře přihlášení. Profil bez účtu je jedna nabídka, ne profil plný nul.
- Přezdívka bez účtu je lokální jméno pro vlastní záznamy. Nikam se neposílá a nesmí vypadat jako veřejný profil.
- Lokální záznamy se po přihlášení sloučí do účtu, i do účtu, který už data má (`src/data/accountMerge.ts`). Nesmí zmizet.
