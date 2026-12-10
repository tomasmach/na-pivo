/* global output, STAGE */
var HOUR = 3600000;
function at(drink) { return Date.parse(drink.drank_at); }
function named(state, beer) { return state.drinks.filter(function (d) { return d.beer_name === beer; }); }
function visitsAt(state, pub) { return state.visits.filter(function (v) { return v.name === pub; }); }

function verify() {
  var state = output.local.state().scenario;
  var check = output.local.check;
  check(state.foreignDiaryWrites === 0, 'Diary writes must never land under another account.');
  if (STAGE === 'live') {
    check(state.drinks.length === 1 && state.visits.length === 1, 'Expected one counted beer and its visit.');
    output.backfill = { liveVisit: state.visits[0].client_id };
    return;
  }
  var live = visitsAt(state, 'E2E U Testera');
  check(live.length === 1 && live[0].client_id === output.backfill.liveVisit, 'The running evening must stay one visit with the same identity.');
  check(live[0].closed_at === null, 'A backfill from another pub must not close the running evening.');
  check(named(state, 'E2E Ležák').length === 2 && named(state, 'E2E Ležák').every(function (d) { return d.name === 'E2E U Testera'; }), 'Both counted beers belong to the pub where I sit.');
  var backfilled = named(state, 'E2E Dopsaný');
  check(backfilled.length === 1, 'The backfilled beer must be stored exactly once.');
  if (STAGE === 'tonight') {
    check(state.drinks.length === 3, 'Expected two counted beers and one backfilled beer.');
    check(backfilled[0].name === 'E2E Druhá hospoda' && backfilled[0].price_czk === 41, 'The backfill keeps the pub found by name and the price.');
    check(at(backfilled[0]) < at(named(state, 'E2E Ležák')[0]), 'The backfilled beer is earlier than the running evening.');
    check(visitsAt(state, 'E2E Druhá hospoda').length === 1, 'The other pub gets its own visit.');
    output.backfill.tonight = backfilled[0];
    return;
  }
  check(state.drinks.length === 4, 'Expected four beers without duplicates.');
  var yesterday = named(state, 'E2E Včerejší');
  check(yesterday.length === 1, 'The offline backfill is stored exactly once.');
  check(yesterday[0].name === 'E2E Třetí hospoda', 'The offline backfill keeps the pub found by name.');
  var age = Date.now() - at(yesterday[0]);
  check(age > 8 * HOUR && age < 34 * HOUR, 'The offline backfill lands on the previous drinking day.');
  check(backfilled[0].client_id === output.backfill.tonight.client_id, 'Moving keeps the drink identity.');
  check(backfilled[0].name === 'E2E Třetí hospoda', 'The moved beer belongs to the new pub.');
  check(at(backfilled[0]) === at(output.backfill.tonight) - HOUR / 2, 'The moved beer is half an hour earlier.');
  check(visitsAt(state, 'E2E Druhá hospoda').length === 0, 'The pub left without beers loses its visit.');
  if (STAGE === 'synced') output.backfill.synced = state.drinks;
  else check(JSON.stringify(state.drinks) === JSON.stringify(output.backfill.synced), 'A restart must not duplicate or change delivered beers.');
}
if (STAGE === 'persisted') verify(); else output.local.poll(verify, 20000);
