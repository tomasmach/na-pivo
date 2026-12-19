// The model is a copy of src/drinks/alcoholEstimate.ts, so the web and the app show the same numbers.
// __tests__/promileWebParity.test.ts compares the two.
(function (root) {
  'use strict';

  const ETHANOL_DENSITY = 0.789;
  const ABSORBED_SHARE = 0.9;
  const BLOOD_WATER = 0.8;
  const BLOOD_DENSITY = 1.055;
  const ABSORPTION_MIN = 45;
  const WINDOW_MS = 72 * 60 * 60 * 1000;
  const STEP_MS = 60 * 1000;
  const HALF_HOUR_MS = 30 * 60 * 1000;
  const HOUR_MS = 60 * 60 * 1000;
  const ROUNDED_UP_MS = 15 * 60 * 1000;

  const MID = { alcohol: 1, eliminationPerHour: 0.15 };
  const LOW = { alcohol: 0.9, eliminationPerHour: 0.2 };
  const HIGH = { alcohol: 1.2, eliminationPerHour: 0.1 };

  const DRINKS = {
    beer10: { abv: 4.2, ml: 500 },
    beer12: { abv: 5, ml: 500 },
    wine: { abv: 12, ml: 200 },
    shot: { abv: 40, ml: 40 },
  };

  const LIMITS = {
    age: { min: 18, max: 99 },
    heightCm: { min: 140, max: 220 },
    weightKg: { min: 40, max: 200 },
  };

  function bodyWaterLitres(profile) {
    return profile.sex === 'male'
      ? 2.447 - 0.09516 * profile.age + 0.1074 * profile.heightCm + 0.3362 * profile.weightKg
      : -2.097 + 0.1069 * profile.heightCm + 0.2466 * profile.weightKg;
  }

  function simulate(doses, scenario, untilMs) {
    const firstMs = doses[0].startMs;
    const lastAbsorbedMs = doses[doses.length - 1].startMs + ABSORPTION_MIN * STEP_MS;
    const eliminationPerStep = scenario.eliminationPerHour / 60;
    let level = 0;
    let at = 0;
    let peak = 0;
    let peakAt = untilMs;
    let lastZeroMs = -Infinity;
    let wasAbsorbing = false;
    for (let ms = firstMs; ; ms += STEP_MS) {
      let absorbed = 0;
      let starting = false;
      let carried = false;
      for (const dose of doses) {
        if (ms >= dose.startMs && ms < dose.startMs + ABSORPTION_MIN * STEP_MS) {
          absorbed += (dose.promile * scenario.alcohol) / ABSORPTION_MIN;
          if (ms - dose.startMs < STEP_MS) starting = true;
          else carried = true;
        }
      }
      if (starting && !carried && !wasAbsorbing && level <= 0) lastZeroMs = ms - STEP_MS;
      wasAbsorbing = absorbed > 0;
      level = Math.max(0, level + absorbed - (level > 0 ? eliminationPerStep : 0));
      if (ms <= untilMs) at = level;
      else if (level > peak) {
        peak = level;
        peakAt = ms;
      }
      if (ms >= lastAbsorbedMs && level <= 0) return { at, lastZeroMs, peak, peakAt, zeroAt: ms };
    }
  }

  function estimate(drinks, profile, nowMs) {
    const promilePerGram = BLOOD_WATER / (bodyWaterLitres(profile) * BLOOD_DENSITY);
    const counted = drinks
      .filter((drink) => Number.isFinite(drink.atMs) && drink.atMs <= nowMs && drink.atMs > nowMs - WINDOW_MS && drink.abv > 0)
      .sort((a, b) => a.atMs - b.atMs);
    if (counted.length === 0) return null;

    const doses = counted.map((drink) => ({
      startMs: drink.atMs,
      promile: drink.ml * (drink.abv / 100) * ETHANOL_DENSITY * ABSORBED_SHARE * promilePerGram,
    }));

    const mid = simulate(doses, MID, nowMs);
    const zeroAtMs = Math.ceil(mid.zeroAt / HALF_HOUR_MS) * HALF_HOUR_MS;
    if (zeroAtMs <= nowMs) return null;

    const bout = doses.filter((dose) => dose.startMs > mid.lastZeroMs);
    const low = simulate(bout, LOW, nowMs);
    const high = simulate(bout, HIGH, nowMs);
    const absorbing = nowMs < doses[doses.length - 1].startMs + ABSORPTION_MIN * STEP_MS;
    return {
      now: mid.at,
      low: low.at,
      high: high.at,
      zeroAtMs,
      absorbing,
      rising: absorbing && mid.peak > mid.at ? { promile: mid.peak, atMs: mid.peakAt } : null,
    };
  }

  function dayBefore(ms) {
    const date = new Date(ms);
    date.setDate(date.getDate() - 1);
    return date.getTime();
  }

  function onDayOf(clock, dayMs) {
    const [hours, minutes] = clock.split(':').map(Number);
    const date = new Date(dayMs);
    date.setHours(hours, minutes, 0, 0);
    return date.getTime();
  }

  function drinkingWindow(from, to, nowMs) {
    let endMs = onDayOf(to, nowMs);
    if (endMs > nowMs + ROUNDED_UP_MS) endMs = dayBefore(endMs);
    let startMs = onDayOf(from, endMs);
    if (startMs > endMs) startMs = dayBefore(startMs);
    return { startMs: Math.min(startMs, nowMs), endMs: Math.min(endMs, nowMs) };
  }

  function drinkTimes(counts, startMs, endMs) {
    const drinks = Object.keys(DRINKS).flatMap((kind) => Array.from({ length: counts[kind] || 0 }, () => DRINKS[kind]));
    const gaps = Math.max(1, drinks.length - 1);
    return drinks.map((drink, i) => ({
      ...drink,
      atMs: drinks.length === 1 ? endMs : startMs + (i * (endMs - startMs)) / gaps,
    }));
  }

  const model = { DRINKS, LIMITS, estimate, drinkingWindow, drinkTimes };
  root.NaPivoPromile = model;

  if (typeof document === 'undefined') return;
  const calculator = document.querySelector('[data-promile]');
  if (!calculator) return;

  const text = JSON.parse(document.getElementById('promile-text').textContent);
  const lang = document.documentElement.lang === 'en' ? 'en-GB' : 'cs';
  const result = document.querySelector('[data-promile-result]');
  const field = (name) => calculator.querySelector(`[name="${name}"]`);
  const parts = {};
  document.querySelectorAll('[data-part]').forEach((element) => {
    parts[element.dataset.part] = element;
  });
  const promileFormat = new Intl.NumberFormat(lang, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const clockFormat = new Intl.DateTimeFormat(lang, { hour: 'numeric', minute: '2-digit' });
  const dateFormat = new Intl.DateTimeFormat(lang, { day: 'numeric', month: 'numeric' });

  const fill = (template, values) => template.replace(/\{(\w+)\}/g, (_, key) => values[key]);
  const promile = (value) => promileFormat.format(value);
  const clock = (ms) => clockFormat.format(ms);
  const pad = (n) => String(n).padStart(2, '0');
  const clockValue = (ms) => {
    const date = new Date(ms);
    return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  };

  function dayWord(ms, nowMs) {
    const midnight = (value) => new Date(value).setHours(0, 0, 0, 0);
    const offset = Math.round((midnight(ms) - midnight(nowMs)) / (24 * HOUR_MS));
    const time = clock(ms);
    if (offset <= 0) return fill(text.today, { time });
    if (offset === 1) return fill(text.tomorrow, { time });
    return fill(text.onDate, { date: dateFormat.format(ms), time });
  }

  const QUARTER_MS = 15 * 60 * 1000;
  const lastMs = Math.floor((Date.now() - 30 * 60 * 1000) / QUARTER_MS) * QUARTER_MS;
  field('from').value = clockValue(lastMs - 2 * HOUR_MS);
  field('to').value = clockValue(lastMs);

  function bodyValue(name) {
    const input = field(name);
    const value = Number(input.value);
    const valid = input.value.trim() !== '' && Number.isInteger(value) && value >= LIMITS[name].min && value <= LIMITS[name].max;
    input.setAttribute('aria-invalid', String(!valid));
    document.getElementById(`f-${name}-error`).hidden = valid;
    return valid ? value : null;
  }

  function clockOf(name) {
    const input = field(name);
    const valid = /^\d{2}:\d{2}/.test(input.value);
    input.setAttribute('aria-invalid', String(!valid));
    return valid ? input.value.slice(0, 5) : null;
  }

  let evening = null;

  function readTimes() {
    const from = clockOf('from');
    const to = clockOf('to');
    document.getElementById('f-time-error').hidden = Boolean(from && to);
    evening = from && to ? drinkingWindow(from, to, Date.now()) : null;
  }

  function countOf(kind) {
    const input = field(kind);
    const count = Math.min(Number(input.max), Math.max(0, Math.floor(Number(input.value) || 0)));
    calculator.querySelector(`[data-for="${kind}"][data-step="-1"]`).disabled = count <= 0;
    calculator.querySelector(`[data-for="${kind}"][data-step="1"]`).disabled = count >= Number(input.max);
    return count;
  }

  function show(state, mini) {
    result.dataset.state = state;
    parts.mini.textContent = mini;
  }

  function render() {
    const profile = {
      sex: calculator.querySelector('[name="sex"]:checked').value,
      age: bodyValue('age'),
      heightCm: bodyValue('heightCm'),
      weightKg: bodyValue('weightKg'),
    };
    const counts = {};
    let total = 0;
    for (const kind of Object.keys(DRINKS)) {
      counts[kind] = countOf(kind);
      total += counts[kind];
    }
    if (profile.age === null || profile.heightCm === null || profile.weightKg === null || !evening) {
      show('invalid', text.invalid);
      return;
    }
    if (total === 0) {
      show('empty', text.empty);
      return;
    }

    const nowMs = Date.now();
    const found = estimate(drinkTimes(counts, evening.startMs, evening.endMs), profile, nowMs);
    if (!found) {
      show('zero', text.atZero);
      return;
    }
    const zeroWhen = dayWord(found.zeroAtMs, nowMs);
    parts.value.textContent = promile(found.now);
    const low = promile(found.low);
    const high = promile(found.high);
    const zero = promile(0);
    parts.range.textContent = high === zero ? '' : low === zero ? fill(text.upTo, { high }) : fill(text.range, { low, high });
    parts.rising.hidden = !found.rising || promile(found.rising.promile) === promile(found.now);
    if (found.rising) {
      parts.risingTitle.textContent = fill(text.rising, { promile: promile(found.rising.promile), time: clock(found.rising.atMs) });
    }
    parts.zeroTitle.textContent = fill(text.zero, { when: zeroWhen });
    show('estimate', fill(text.mini, { promile: promile(found.now), when: zeroWhen }));
  }

  calculator.addEventListener('click', (event) => {
    const button = event.target.closest('[data-step]');
    if (!button) return;
    const input = field(button.dataset.for);
    input.value = String(Math.min(Number(input.max), Math.max(0, (Number(input.value) || 0) + Number(button.dataset.step))));
    render();
  });
  calculator.addEventListener('input', (event) => {
    if (event.target.type === 'time') readTimes();
    render();
  });
  calculator.addEventListener('change', (event) => {
    const kind = event.target.name;
    if (kind in DRINKS) event.target.value = String(countOf(kind));
    if (event.target.type === 'time') readTimes();
    render();
  });
  setInterval(render, 60 * 1000);
  readTimes();
  render();

  if ('IntersectionObserver' in window) {
    new IntersectionObserver(([entry]) => {
      calculator.toggleAttribute('data-result-seen', entry.isIntersecting);
    }).observe(result);
  }
})(globalThis);
