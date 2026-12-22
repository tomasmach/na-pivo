# Převod přihlášení přes Apple do jiného týmu

Apple dává každému člověku jiné ID podle vývojářského týmu. Když appka v App Store přejde pod jiný tým, všem se ID změní. Bez tohoto postupu by se po převodu přihlásili do nového prázdného účtu.

Podklady Applu: [TN3159](https://developer.apple.com/documentation/technotes/tn3159-migrating-sign-in-with-apple-users-for-an-app-transfer), [návod pro předávající tým](https://developer.apple.com/documentation/signinwithapple/transferring-your-apps-and-users-to-another-team), [návod pro přebírající tým](https://developer.apple.com/documentation/signinwithapple/bringing-new-apps-and-users-into-your-team).

## Koho se to týká

- **iOS a web.** Web používá Services ID navázané na stejnou appku. Člověk má na webu i v appce stejné ID, převádí se tedy jednou a stačí jedno spuštění.
- **Android ne**, přihlášení přes Apple tam není.
- **Přihlášení v appce vydrží jen do první aktualizace od nového týmu.** Ta na iOS ztratí [přístup k uloženému přihlášení](https://developer.apple.com/library/archive/technotes/tn2311/_index.html) a každý se musí přihlásit znovu. Do té doby musí být účty převedené.

## Co mít připravené předem

- Nasazený backend, který obsahuje oba příkazy níže.
- Team ID přebírajícího týmu (10 znaků).
- Appka není v App Store Connect ve skupině s jinými appkami. Skupinu je potřeba před převodem zrušit.
- Services ID pro web zůstává navázané na App ID appky, aby se převedlo s ní.
- Domluvený čas, kdy se po převzetí hned vymění klíče na serveru.

Příkazy se pouštějí v kontejneru backendu. Oba jdou kdykoli přerušit a pustit znovu, hotové účty přeskočí. `--dry-run` ověří klíče u Applu, vypíše počty, nepošle žádného uživatele a nic nezapíše.

## 1. Předávající tým, před převodem

Na serveru jsou pořád klíče předávajícího týmu.

```bash
python manage.py generate_apple_transfer_ids --target-team TEAM_ID --dry-run
python manage.py generate_apple_transfer_ids --target-team TEAM_ID --limit 1
python manage.py generate_apple_transfer_ids --target-team TEAM_ID
```

1. Pouštěj ho znovu, dokud `Missing` klesá. Chyba `invalid_request` u jednotlivce většinou znamená, že appce odebral přístup ve svém Apple účtu, a opakování mu nepomůže.
2. Těsně před předáním ho pusť ještě jednou kvůli lidem, kteří mezitím přibyli.
3. Teprve potom převeď appku v App Store Connect.

Apple sice slibuje, že převodní ID půjdou vytvořit ještě 60 dní po převodu, ale vývojáři na jeho fóru hlásí, že [klíč předávajícího týmu přestal fungovat hned](https://developer.apple.com/forums/thread/805486). Nespoléhej na to.

## 2. Přebírající tým, hned po převzetí

Od převzetí do výměny klíčů se přes Apple nikdo z dosavadních lidí nepřihlásí. Uvidí hlášku, že se účty převádějí, a druhý účet jim nevznikne.

1. Zapiš si datum převzetí. Na všechno níže je 60 dní.
2. Vytvoř klíč pro Sign in with Apple navázaný na převedené App ID.
3. Zkontroluj, že se převedlo Services ID a má správnou doménu a návratovou adresu.
4. Zaregistruj odesílací doménu e-mailů pro Private Email Relay. Bez toho nedojdou e-maily lidem, kteří svou adresu skryli.
5. Na serveru nastav `APPLE_TEAM_ID`, `APPLE_KEY_ID` a `APPLE_PRIVATE_KEY` nového týmu. Do `APPLE_PREVIOUS_TEAM_ID` dej Team ID předchozího týmu, jinak se pozvánky přestanou otevírat v už nainstalovaných appkách. Kontejnery backendu znovu vytvoř, pouhý restart nové hodnoty nenačte.
6. Převeď účty:

```bash
python manage.py exchange_apple_transfer_ids --dry-run
python manage.py exchange_apple_transfer_ids --limit 1
python manage.py exchange_apple_transfer_ids
```

7. Pouštěj ho znovu, dokud `Waiting for exchange` klesá, a přihlas se přes Apple starým testovacím účtem v appce i na webu.

8. Teprve potom vydej první aktualizaci appky pod novým týmem. V poznámkách k verzi napiš, že se lidé musí jednou znovu přihlásit.

Kdo se přihlásí dřív, než na něj příkaz dojde, dostane se do svého účtu a převede se tím sám.

## Co znamenají zbylé účty

- `Without a transfer identifier for this team`: chybí převodní ID. Do 60 dnů ho může zkusit doplnit předávající tým příkazem z první části, spuštěným se svými klíči.
- `subject_already_used`: člověk už má pod novým ID jiný účet. Příkaz nic nepřepíše, oba účty je potřeba posoudit ručně.
- Dokud nějaký účet bez převodního ID zbývá, přihlášení člověka, kterého Apple označí za převedeného a my ho nenajdeme, skončí hláškou `apple_transfer_pending`. Může jít právě o majitele zbylého účtu. Kdo má na účtu i heslo nebo Google, přihlásí se jimi.
- Po 60 dnech už Apple převedené lidi neoznačuje a majitel zbylého účtu by přes Apple dostal nový prázdný. Dokud je v appce přihlášený, může si v nastavení účtu přidat heslo nebo Google.
- Kdo si k heslu zadal skrytou adresu od Applu, má u hesla pořád tu starou. Obnova hesla mu na ni po převodu nemusí dojít, přihlášení přes Apple funguje.

## Mazání účtů po převodu

Při smazání účtu odvoláváme u Applu uložený token. Apple neuvádí, jestli jde token od předchozího týmu odvolat klíčem nového. Backend to zkusí, a když to nejde, účet stejně smaže. Přístup pak člověk může odebrat sám v nastavení svého Apple účtu. Po prvním přihlášení pod novým týmem se uloží nový token a platí běžné pravidlo: dokud se ho nepodaří odvolat, konečné smazání se opakuje.

## Když se 60 dní nestihne

Apple přestane převodní ID vyměňovat a v přihlášení je už neposílá. Nepřevedený člověk by od té chvíle dostal nový prázdný účet. Podle Applu je jediná cesta převést appku zpátky a znovu:

1. Současný tým pustí se svými klíči `generate_apple_transfer_ids --target-team` s Team ID předchozího týmu a převede appku zpět.
2. Předchozí tým vrátí na server své klíče a pustí `exchange_apple_transfer_ids`.
3. Celý postup se zopakuje od první části.

Účty, které mezitím vznikly dvakrát, je potřeba spojit ručně.

## Když se předává i databáze

Pokud běží dál stejný server se stejnou databází, tuhle část přeskoč. Když přebírající tým dostane kopii dat, Apple zakazuje předat mu původní ID a skryté e-maily. Po dokončení první části je z kopie odstraň, převodní ID zůstanou a druhá část s nimi funguje:

```sql
UPDATE pubs_authidentity
SET subject = 'withheld-' || id,
    email = CASE WHEN email LIKE '%@privaterelay.appleid.com' THEN '' ELSE email END,
    apple_refresh_token = ''
WHERE provider = 'apple';

UPDATE pubs_emailcredential
SET email = 'withheld-' || id || '@invalid'
WHERE email LIKE '%@privaterelay.appleid.com';
```
