const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const root = path.resolve(__dirname, '..');
function open() {
  const nodes = new Map();
  const events = {};
  let interval;
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, { classList: { add() {}, remove() {}, toggle() {} } });
    return nodes.get(id);
  };
  const context = vm.createContext({ console, Intl, Date,
    document: { getElementById: node, addEventListener(name, fn) { events[name] = fn; } },
    window: { addEventListener(name, fn) { events[name] = fn; } },
    setInterval(fn, delay) { interval = { fn, delay }; }
  });
  const dates = fs.readFileSync(path.join(root, 'js/dates.js'), 'utf8').replace(/^export /gm, '');
  const app = fs.readFileSync(path.join(root, 'js/app.js'), 'utf8');
  vm.runInContext(dates + '\n' + app.slice(app.indexOf('const MODES =')).replace(/^init\(\);$/m, '') + '\nglobalThis.api = { state, renderSummary, isOngoing, isAfterNow, countdown, startClock, mskNow };', context);
  return { ...context.api, nodes, events, interval: () => interval, context };
}
const lesson = { date: '2026-12-10', start: '13:10', end: '14:40', subject: 'Информатика', room: '1-301', teacher: 'Преподаватель' };
const now = (minutes, seconds = 0) => ({ date: lesson.date, minutes, seconds, time: `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, '0')}` });
test('current lesson starts at the exact start and stops at the exact end', () => {
  const p = open();
  assert.equal(p.isOngoing(lesson, now(789, 59)), false);
  assert.equal(p.isOngoing(lesson, now(790)), true);
  assert.equal(p.isOngoing(lesson, now(879, 59)), true);
  assert.equal(p.isOngoing(lesson, now(880)), false);
  assert.equal(p.isOngoing(lesson, { ...now(800), date: '2026-12-11' }), false);
});
test('cancelled, unknown-duration and invalid-duration lessons are not marked live', () => {
  const p = open();
  for (const change of [{ status: 'Отменено' }, { end: '' }, { end: '13:10' }, { end: '12:00' }]) {
    assert.equal(p.isOngoing({ ...lesson, ...change }, now(800)), false);
  }
  assert.equal(p.isAfterNow({ ...lesson, status: 'Отменено' }, now(780)), false);
});
test('summary uses real today rather than the selected week and updates the countdown', () => {
  const p = open();
  p.state.data = { lessons: [lesson], range: {} };
  p.state.weekStart = '2027-01-04';
  p.state.today = now(800, 15);
  p.renderSummary();
  assert.match(p.nodes.get('next-label').textContent, /Сейчас идёт пара/);
  assert.equal(p.nodes.get('next-value').textContent, 'Информатика');
  assert.match(p.nodes.get('next-note').textContent, /79 мин 45 с/);
  assert.match(p.nodes.get('next-note').textContent, /1-301/);
  p.state.today = now(880);
  p.renderSummary();
  assert.equal(p.nodes.get('next-value').textContent, 'Сейчас пары нет');
});
test('clock ticks every second and refreshes when returning to the page', () => {
  const p = open();
  p.startClock();
  assert.equal(p.interval().delay, 1000);
  assert.equal(typeof p.events.visibilitychange, 'function');
  assert.equal(typeof p.events.focus, 'function');
  assert.equal(Number.isInteger(p.mskNow().seconds), true);
});
