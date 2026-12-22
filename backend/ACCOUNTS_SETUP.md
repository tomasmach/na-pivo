# Uživatelské účty: nastavení mimo repo

Co musí člověk nastavit v cizích konzolích, aby fungovalo přihlášení přes Google a Apple a odesílání e-mailů. Bez těchto údajů appka běží anonymně, jen sociální přihlášení a e-maily nefungují. Výchozí hodnoty proměnných jsou v `backend/.env.example`.

## 1. Google Sign-In

V [Google Cloud Console](https://console.cloud.google.com/) → projekt `na-pivo`
(GCP `na-pivo-499010`) → **APIs & Services → Credentials → Create OAuth client ID**.
Vytvoř **tři** klienty:

| Typ | K čemu | Kam patří |
|---|---|---|
| **Web application** | appka jím mintuje ID token; stane se `aud` na obou platformách | `GOOGLE_WEB_CLIENT_ID` (backend) + `EXPO_PUBLIC_GOOGLE_WEB_CLIENT_ID` (mobil) |
| **iOS** (bundle `com.tomasmach.na-pivo`) | nativní iOS klient | `GOOGLE_IOS_CLIENT_ID` (backend) + `EXPO_PUBLIC_GOOGLE_IOS_CLIENT_ID` (mobil); reverz → `EXPO_PUBLIC_GOOGLE_IOS_URL_SCHEME` |
| **Android** (package `com.tomasmach.na_pivo` + SHA-1) | nativní Android klient | `GOOGLE_ANDROID_CLIENT_ID` (backend) |

- `EXPO_PUBLIC_GOOGLE_IOS_URL_SCHEME` = iOS client id **pozpátku**, např.
  `com.googleusercontent.apps.1234567890-abcdef`.
- SHA-1 pro Android vezmi z keystore, kterým appku podepisuješ (EAS / Play).
- Web: u **Web application** klienta přidej do **Authorized redirect URIs**
  `https://na-pivo.cz/prihlaseni/google/navrat` (pro jiný `PUBLIC_WEB_ORIGIN`
  jeho adresu + `/prihlaseni/google/navrat`). Bez toho Google hlásí
  `redirect_uri_mismatch`. Pro lokální vývoj je tam i
  `http://localhost:8012/prihlaseni/google/navrat`.

## 2. Sign in with Apple

V [Apple Developer](https://developer.apple.com/account) → **Certificates,
Identifiers & Profiles**:

1. U App ID `com.tomasmach.na-pivo` zapni capability **Sign In with Apple**.
2. Vytvoř **Sign in with Apple Key** (Keys → +, zaškrtni Sign In with Apple).
   Stáhni `.p8`, poznač si **Key ID** a svoje **Team ID**.
3. Vyplň na serveru (potřeba jen pro **odvolání tokenu při mazání účtu**):
   - `APPLE_TEAM_ID`, `APPLE_KEY_ID`
   - `APPLE_PRIVATE_KEY` = obsah `.p8` (řádky odděl `\n`)
   - `APPLE_BUNDLE_ID=com.tomasmach.na-pivo` (default, native iOS `aud`)
   - `APPLE_SERVICES_ID` nech prázdné, pokud nechceš Apple login na webu.
4. Web: Services ID `com.tomasmach.na-pivo.web` („Na pivo Web“) už existuje.
   Má zapnuté **Sign In with Apple** s Primary App ID `com.tomasmach.na-pivo`
   (člověk má na webu i v appce stejný účet), doménu `na-pivo.cz` a Return URL
   `https://na-pivo.cz/prihlaseni/apple/navrat`. Na serveru nastav
   `APPLE_SERVICES_ID=com.tomasmach.na-pivo.web`; tlačítko Apple se na webu
   objeví až s ním. Podepisuje se stejným klíčem z bodu 2.

> Pozn.: klíč Na pivo je `34FWF7QAGJ` („Na pivo Sign in with Apple“, Team
> `T5W2WM23A6`). `AuthKey.p8` v kořeni mobilního repa je jiný, starší klíč a Apple
> s ním výměnu kódu odmítne (`invalid_client`).

Když appka přechází pod jiný vývojářský tým, postupuj podle
[docs/apple-team-transfer.md](../docs/apple-team-transfer.md).

## 3. Resend (e-maily)

1. Na [resend.com](https://resend.com) vytvoř API klíč → `RESEND_API_KEY`.
2. Ověř odesílací doménu (DNS) a nastav `EMAIL_FROM`, např.
   `Na Pivo <noreply@napivo.cz>`.
3. Zapni odesílání: `EMAIL_ENABLED=True`. Bez toho (nebo bez klíče) se e-maily
   jen logují (dev no-op) — flows fungují, ale nic se neodešle.

## Checklist

- [ ] Google: 3 OAuth klienti, vyplněné `GOOGLE_*` (backend) + `EXPO_PUBLIC_GOOGLE_*` (mobil)
- [ ] Apple: capability zapnutá, `.p8` klíč, `APPLE_TEAM_ID/KEY_ID/PRIVATE_KEY`
- [ ] Resend: klíč + ověřená doména + `EMAIL_ENABLED=True`
- [ ] V App Store / Play doplnit odkaz na `https://na-pivo.cz/smazat-ucet`
