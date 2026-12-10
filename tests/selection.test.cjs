const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.resolve(__dirname, '..');
const app = fs.readFileSync(path.join(root, 'js/app.js'), 'utf8');
const dates = fs.readFileSync(path.join(root, 'js/dates.js'), 'utf8').replace(/^export /gm, '');
const storageKey = 'rasp-schedule-selection';
const selection = { mode: 'groups', form: 'очная', entity: 'group-b', date: '2026-12-14' };

// Run the real initialization, loading, navigation and event handlers. Only visual
// rendering is stubbed so these regression checks need no browser dependencies.
async function open({ storage = new Map(), search = '', storageBlocked = false, historyBlocked = false, index, today = '2026-12-09' } = {}) {
  const nodes = new Map();
  const fetchedFiles = [];
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, {
      value: '', handlers: {},
      addEventListener(type, handler) { this.handlers[type] = handler; },
      removeAttribute(name) { delete this[name]; },
      scrollIntoView() {},
      replaceChildren() {}
    });
    return nodes.get(id);
  };
  const location = new URL(`https://example.test/?${search}#schedule`);
  const entry = (slug, studyForm) => ({ slug, name: slug, studyForm, scraped: true });
  const fixtureIndex = index || {
    entities: {
      groups: [entry('group-a', 'очная'), entry('group-b', 'очная'), entry('25-spo-oibas-02', 'очная')],
      teachers: [entry('teacher-a')], rooms: [entry('room-a')]
    }, studyForms: ['очная']
  };
  const sandbox = {
    URLSearchParams, URL, console,
    setInterval() {},
    document: { getElementById: node, querySelectorAll: () => [], addEventListener() {} },
    window: { location, history: { replaceState(_state, _title, url) {
      if (historyBlocked) throw new Error('History blocked');
      location.href = new URL(url, location).href;
    } } },
    localStorage: {
      getItem(key) {
        if (storageBlocked) throw new Error('Storage blocked');
        return storage.get(key) ?? null;
      },
      setItem(key, value) {
        if (storageBlocked) throw new Error('Storage blocked');
        storage.set(key, value);
      }
    },
    fixtureIndex, fetchedFiles
  };
  const context = vm.createContext(sandbox);
  const body = app.slice(app.indexOf('const MODES =')).replace(/^init\(\);$/m, '');
  vm.runInContext(`${dates}\n${body}\n
    setModeUI = populateForms = renderEntityList = renderEntityChrome =
    updateUpdatePill = hideState = updatePickerNote =
    showContent = renderAll = renderSummary = renderWeek = renderUpcoming = closePopup = () => {};
    showState = ({ title, text, kind }) => {
      dom['state-title'].textContent = title;
      dom['state-text'].textContent = text;
      dom['state-card'].kind = kind;
    };
    fetchJson = async (file) => {
      fetchedFiles.push(file);
      return file.startsWith('data/index.json') ? fixtureIndex : {
        range: { start: '2026-11-01', end: '2026-11-30' },
        lessons: [{ date: '2026-11-02' }]
      };
    };
    globalThis.api = { state, init, shiftWeek, goToToday, switchMode, selectEntity, defaultWeekStart, loadIndex };
  `, context);
  const api = context.api;
  api.state.today.date = today;
  await api.init();
  assert.ok(api.state.index, 'catalog loaded successfully');
  assert.notEqual(nodes.get('state-card')?.kind, 'error');
  if (api.state.entity) assert.ok(api.state.data, 'schedule loaded successfully');
  return { ...api, nodes, storage, location, fetchedFiles };
}

const stored = (value = selection) => new Map([[storageKey, JSON.stringify(value)]]);
const saved = (page) => JSON.parse(page.storage.get(storageKey));

test('first visit asks for a group without creating a saved default', async () => {
  const page = await open();
  assert.equal(page.state.entity, null);
  assert.equal(page.state.data, null);
  assert.equal(page.storage.has(storageKey), false);
  assert.equal(page.nodes.get('entity-input').value, '');
  assert.equal(page.nodes.get('state-title').textContent, 'Выберите группу');
  assert.equal(page.nodes.get('week-section').hidden, true);
  assert.deepEqual(page.fetchedFiles, ['data/index.json']);
  await page.loadIndex({ fresh: true });
  assert.equal(page.state.entity, null);
  assert.deepEqual(page.fetchedFiles, ['data/index.json', 'data/index.json']);
});

test('an explicitly selected group is loaded and saved', async () => {
  const page = await open();
  await page.selectEntity(page.state.index.entities.groups[2]);
  assert.equal(page.state.entity.slug, '25-spo-oibas-02');
  assert.equal(saved(page).entity, '25-spo-oibas-02');
  assert.equal(saved(page).date, '2026-12-07');
  const reopened = await open({ storage: page.storage });
  assert.equal(reopened.state.entity.slug, '25-spo-oibas-02');
});

test('week, group and study form survive a new visit to the base URL', async () => {
  const page = await open({ storage: stored() });
  assert.equal(page.state.weekStart, selection.date);
  assert.equal(page.state.entity.slug, selection.entity);
  assert.equal(page.state.form, selection.form);
});

test('arrows and the mobile date picker save before a new visit', async () => {
  const page = await open({ storage: stored() });
  page.shiftWeek(1);
  assert.equal(saved(page).date, '2026-12-21');
  page.shiftWeek(-1);
  assert.equal(saved(page).date, '2026-12-14');
  page.nodes.get('date-jump').value = '2026-12-31';
  page.nodes.get('date-jump').handlers.change();
  assert.equal(saved(page).date, '2026-12-28');
  const reopened = await open({ storage: page.storage });
  assert.equal(reopened.state.weekStart, '2026-12-28');
});

test('Today saves the current week', async () => {
  const page = await open({ storage: stored() });
  page.goToToday();
  assert.equal(saved(page).date, '2026-12-07');
  const reopened = await open({ storage: page.storage });
  assert.equal(reopened.state.weekStart, '2026-12-07');
});

test('explicit shared links take precedence without inheriting a different saved group', async () => {
  const page = await open({ storage: stored(), search: 'mode=teachers&entity=teacher-a&date=2026-12-23' });
  assert.equal(page.state.mode, 'teachers');
  assert.equal(page.state.entity.slug, 'teacher-a');
  assert.equal(page.state.weekStart, '2026-12-21');
  assert.equal(saved(page).form, '');
  const partialLink = await open({ storage: stored(), search: 'date=2026-12-23' });
  assert.equal(partialLink.state.entity, null);
});

test('unrelated query parameters still allow restoring the selection', async () => {
  const page = await open({ storage: stored(), search: 'utm_source=mobile' });
  assert.equal(page.state.weekStart, selection.date);
  assert.equal(page.state.entity.slug, selection.entity);
});

test('changing group or mode also persists the selection', async () => {
  const page = await open();
  await page.selectEntity(page.state.index.entities.groups[1]);
  assert.equal(saved(page).entity, 'group-b');
  await page.switchMode('rooms');
  const reopened = await open({ storage: page.storage });
  assert.equal(reopened.state.mode, 'rooms');
  assert.equal(reopened.state.entity.slug, 'room-a');
});

test('blocked storage does not prevent loading, navigation or URL updates', async () => {
  const page = await open({ storageBlocked: true });
  assert.equal(page.state.entity, null);
  await page.selectEntity(page.state.index.entities.groups[1]);
  page.shiftWeek(1);
  assert.equal(page.state.weekStart, '2026-12-14');
  assert.equal(page.location.search.includes('date=2026-12-14'), true);
});

test('blocked history and unchanged URLs do not prevent saving', async () => {
  const page = await open({ historyBlocked: true });
  await page.selectEntity(page.state.index.entities.groups[1]);
  page.shiftWeek(1);
  assert.equal(saved(page).date, '2026-12-14');
  const unchanged = await open({ search: 'mode=groups&entity=group-a&date=2026-12-14' });
  assert.equal(saved(unchanged).date, '2026-12-14');
  assert.equal(unchanged.location.hash, '#schedule');
});

test('invalid saved data and removed groups fall back safely', async () => {
  for (const value of ['invalid json', 'null', '[]', '{"mode":"toString","date":4,"entity":{}}']) {
    const page = await open({ storage: new Map([[storageKey, value]]) });
    assert.equal(page.state.mode, 'groups');
    assert.equal(page.state.entity, null);
    assert.equal(page.state.data, null);
  }
  const page = await open({ storage: stored({ ...selection, entity: 'removed-group', date: 'bad' }) });
  assert.equal(page.state.entity, null);
  assert.equal(page.state.data, null);
});

test('saved weeks remain correct across a year boundary', async () => {
  const page = await open({ storage: stored({ ...selection, date: '2026-12-28' }) });
  page.shiftWeek(1);
  assert.equal(saved(page).date, '2027-01-04');
  const reopened = await open({ storage: page.storage, today: '2027-01-06' });
  assert.equal(reopened.state.weekStart, '2027-01-04');
});

test('the standalone page contains exactly the same application code', () => {
  const offline = fs.readFileSync(path.join(root, 'rasp-imsit-offline.html'), 'utf8');
  const body = app.slice(app.indexOf('const MODES ='));
  assert.equal(offline.split(body).length, 2);
  for (const [, script] of offline.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)) {
    assert.doesNotThrow(() => new vm.Script(script));
  }
});

test('the published catalog contains every group starting with 25 and their teachers and rooms', () => {
  const read = (file) => JSON.parse(fs.readFileSync(path.join(root, file), 'utf8'));
  const index = read('data/index.json');
  const group = read('data/groups/25-spo-oibas-02.json');
  const expectedGroups = index.groupCatalog.sources.flatMap((source) => source.groups.map((name) => ({ name, studyForm: source.studyForm }))).sort((a, b) => a.name.localeCompare(b.name));
  assert.deepEqual(index.entities.groups.map(({ name, studyForm }) => ({ name, studyForm })).sort((a, b) => a.name.localeCompare(b.name)), expectedGroups);
  const groups = index.entities.groups.map((entry) => read(`data/${entry.file}`));
  const allLessons = groups.flatMap((data) => data.lessons);
  const groupNames = groups.map((data) => data.entity.name);
  assert.equal(groups.length, 136);
  assert.ok(groups.every((data) => data.lessons.length > 0));
  assert.deepEqual(index.studyForms, ['заочная', 'очная', 'очно-заочная']);
  const groupTeachers = [...new Set(group.lessons.map((lesson) => lesson.teacher))].filter((name) => name && name !== '—').sort();
  assert.equal(groupTeachers.length, 9);
  assert.deepEqual(index.entities.teachers.map((entry) => entry.name).sort(), [...new Set(allLessons.map((lesson) => lesson.teacher))].filter((name) => name && name !== '—').sort());
  assert.ok(groupTeachers.includes('Самсонов А.А.'));
  assert.ok(group.lessons.filter((lesson) => lesson.subject === 'Информатика').every((lesson) => lesson.teacher === 'Самсонов А.А.'));
  assert.ok(group.lessons.filter((lesson) => lesson.subject === 'История').every((lesson) => lesson.teacher === '—'));
  assert.deepEqual(index.entities.rooms.map((entry) => entry.name).sort(), [...new Set(allLessons.map((lesson) => lesson.room))].filter((name) => name && name !== '—' && name !== '-').sort());

  const offline = fs.readFileSync(path.join(root, 'rasp-imsit-offline.html'), 'utf8');
  const dataLine = offline.split('\n').find((line) => line.startsWith('const __RASP_DATA__ = '));
  const embedded = JSON.parse(dataLine.slice('const __RASP_DATA__ = '.length, -1));
  const expectedFiles = ['data/index.json'];
  assert.deepEqual(embedded['data/index.json'], index);
  for (const [mode, entries] of Object.entries(index.entities)) {
    assert.deepEqual(index.counts[mode], { total: entries.length, scraped: entries.length });
    assert.deepEqual(fs.readdirSync(path.join(root, 'data', mode)).sort(), entries.map((entry) => path.basename(entry.file)).sort());
    for (const entry of entries) {
      const file = `data/${entry.file}`;
      expectedFiles.push(file);
      const data = read(file);
      assert.deepEqual(embedded[file], data);
      assert.equal(data.entity.name, entry.name);
      assert.equal(data.entity.slug, entry.slug);
      assert.equal(entry.scraped, true);
      assert.equal(entry.lessonCount, data.lessons.length);
      assert.equal(entry.days, new Set(data.lessons.map((lesson) => lesson.date)).size);
      assert.equal(data.stats.lessons, data.lessons.length);
      assert.ok(data.lessons.every((lesson) => groupNames.includes(lesson.groups)));
      if (mode !== 'groups') {
        const field = mode === 'teachers' ? 'teacher' : 'room';
        assert.deepEqual(data.lessons, allLessons.filter((lesson) => lesson[field] === entry.name));
      }
    }
  }
  assert.deepEqual(Object.keys(embedded).sort(), expectedFiles.sort());
});

test('old saved selections recover to available schedules in the restricted catalog', async () => {
  const index = JSON.parse(fs.readFileSync(path.join(root, 'data/index.json'), 'utf8'));
  const group = await open({ index, storage: stored({ ...selection, form: 'заочная', entity: '23-ivt-01' }) });
  assert.equal(group.state.entity, null);
  const teacher = await open({ index, storage: stored({ ...selection, mode: 'teachers', entity: 'kapustin-s-a' }) });
  assert.ok(index.entities.teachers.some((entry) => entry.slug === teacher.state.entity.slug));
  const direct = await open({ index, search: 'mode=teachers&entity=samsonov-a-a' });
  assert.equal(direct.state.entity.name, 'Самсонов А.А.');
});


test('all groups can be opened directly and restored after selection', async () => {
  const index = JSON.parse(fs.readFileSync(path.join(root, 'data/index.json'), 'utf8'));
  const firstVisit = await open({ index });
  assert.equal(firstVisit.state.entity, null);
  for (const entity of ['25-spo-oibas-01', '25-spo-oibas-02', '25-spo-oibas-03']) {
    const page = await open({ index, search: `mode=groups&entity=${entity}` });
    assert.equal(page.state.entity.slug, entity);
    const reopened = await open({ index, storage: page.storage });
    assert.equal(reopened.state.entity.slug, entity);
  }
});


test('changing the study form or returning to groups waits for a group choice', async () => {
  const page = await open();
  page.nodes.get('study-form').value = 'очная';
  page.nodes.get('study-form').handlers.change();
  assert.equal(page.state.entity, null);
  assert.equal(page.storage.has(storageKey), false);
  await page.switchMode('teachers');
  assert.equal(page.state.entity.slug, 'teacher-a');
  await page.switchMode('groups');
  assert.equal(page.state.entity, null);
  assert.equal(page.nodes.get('state-title').textContent, 'Выберите группу');
});
