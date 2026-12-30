(() => {
'use strict';

const $app = document.getElementById('app');
const $toast = document.getElementById('toast');
const $net = document.getElementById('netbar');
let me = null;
let cfg = { title: 'Библиотека лекций', org: '', max_upload_mb: 200, allowed_extensions: [], book_extensions: ['.pdf'], max_files: 10, sync_interval: 30 };
let navToken = 0;
let loginMode = 'student';   // вкладка входа, на которой человек был в прошлый раз
let formDirty = false;       // в открытой форме есть несохранённые изменения
let currentHash = location.hash || '#/';
// Поиск, тип материала и вкладка «Все / Избранное / Недавние» у корневого экрана
// и у открытого раздела разные: поиск внутри предмета не должен превращать
// возврат к списку предметов в общий список лекций, и наоборот.
const filters = {
  lecture: {
    root: { q: '', format: '', view: 'all' },
    section: { q: '', format: '', view: 'all', name: '' },
  },
  book: {
    root: { q: '', format: '', view: 'all' },
    section: { q: '', format: '', view: 'all', name: '' },
  },
};
let pendingSubject = '';   // предмет, из которого нажали «Добавить лекцию»
let pendingCategory = '';  // раздел, из которого нажали «Добавить книгу»
const LECTURE_SORT_KEY = 'lecture-sort';
const BOOK_SORT_KEY = 'book-sort';
const LECTURE_VISIT_KEY = 'lecture-last-visit';
const validLectureSorts = ['date', 'title', 'subject'];
const validBookSorts = ['date', 'title', 'category'];
// localStorage может быть недоступно (например, в приватном режиме): сортировка не должна ломать портал
function storageGet(key) { try { return localStorage.getItem(key); } catch (e) { return null; } }
function storageSet(key, value) { try { localStorage.setItem(key, value); } catch (e) { /* без сохранения просто не запомним выбор */ } }
let lectureSort = storageGet(LECTURE_SORT_KEY) || 'date';
if (!validLectureSorts.includes(lectureSort)) lectureSort = 'date';
let bookSort = storageGet(BOOK_SORT_KEY) || 'title';
if (!validBookSorts.includes(bookSort)) bookSort = 'title';

// Настройки чтения хранятся только на этом устройстве: тема и размер текста.
const THEME_KEY = 'portal-theme';
const TEXT_SIZE_KEY = 'portal-text-size';
let readingTheme = storageGet(THEME_KEY) || 'light';
if (!['dark', 'light', 'system'].includes(readingTheme)) readingTheme = 'light';
let readingTextSize = storageGet(TEXT_SIZE_KEY) || 'normal';
if (!['normal', 'large', 'xlarge'].includes(readingTextSize)) readingTextSize = 'normal';
function applyReadingSettings() {
  const systemDark = !window.matchMedia || window.matchMedia('(prefers-color-scheme: dark)').matches;
  const effective = readingTheme === 'system' ? (systemDark ? 'dark' : 'light') : readingTheme;
  document.documentElement.dataset.theme = effective;
  document.documentElement.dataset.themeChoice = readingTheme;
  document.documentElement.dataset.textSize = readingTextSize;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', effective === 'light' ? '#faf9f4' : '#101e2c');
  for (const toggle of $app.querySelectorAll('.theme-key')) labelThemeToggle(toggle);
}
function chooseTheme(value) {
  readingTheme = value;
  storageSet(THEME_KEY, value);
  applyReadingSettings();
  // Быстрый переключатель доступен и в самом профиле. Сохраняем фокус и прокрутку.
  for (const button of $app.querySelectorAll('[data-theme-value]')) {
    const chosen = button.dataset.themeValue === value;
    button.classList.toggle('active', chosen);
    button.setAttribute('aria-pressed', String(chosen));
  }
}
function labelThemeToggle(button) {
  const dark = document.documentElement.dataset.theme === 'dark';
  button.title = dark ? 'Включить светлую тему' : 'Включить тёмную тему';
  button.setAttribute('aria-label', button.title);
}
function themeToggle() {
  const toggle = h('button', { type: 'button', class: 'theme-key',
    onclick: () => chooseTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light')
  }, icon('moon'), icon('sun'));
  labelThemeToggle(toggle);
  return toggle;
}
function brandLogo() {
  return h('img', { class: 'brand-logo', src: '/icon.svg?v=2', alt: '' });
}
applyReadingSettings();
if (window.matchMedia) {
  const colorScheme = window.matchMedia('(prefers-color-scheme: dark)');
  const onColorSchemeChange = () => { if (readingTheme === 'system') applyReadingSettings(); };
  if (colorScheme.addEventListener) colorScheme.addEventListener('change', onColorSchemeChange);
  else if (colorScheme.addListener) colorScheme.addListener(onColorSchemeChange);
}

// Избранное и «недавно смотрели» тоже живут только на устройстве. Отдельный список у каждой
// группы и каждого преподавателя: на общем компьютере чужие материалы не смешиваются.
const FAVORITES_KEY = 'portal-favorites-v1';
const RECENT_KEY = 'portal-recent-v1';
function localLibraryScope() {
  if (!me) return 'guest';
  return me.role === 'student' ? 'student:' + me.group.id : me.role + ':' + me.user.id;
}
function readLocalLibrary(key) {
  try {
    const raw = JSON.parse(storageGet(key + ':' + localLibraryScope()) || '[]');
    if (!Array.isArray(raw)) return [];
    return raw
      .filter(x => x && (x.type === 'lecture' || x.type === 'book') &&
        Number.isInteger(Number(x.id)) && Number(x.id) > 0)
      .map(x => ({ type: x.type, id: Number(x.id), title: String(x.title || ''),
        subtitle: String(x.subtitle || ''), at: Number(x.at) || 0 }));
  } catch (e) { return []; }
}
function writeLocalLibrary(key, items) {
  storageSet(key + ':' + localLibraryScope(), JSON.stringify(items.slice(0, 200)));
}
function favoriteItems() { return readLocalLibrary(FAVORITES_KEY); }
function recentItems() { return readLocalLibrary(RECENT_KEY); }
function localItemMap(items, type) {
  return new Map(items.filter(x => x.type === type).map(x => [x.id, x]));
}
function isFavorite(type, id) {
  return favoriteItems().some(x => x.type === type && x.id === Number(id));
}
function makeLocalItem(type, item, subtitle) {
  return { type, id: Number(item.id), title: String(item.title || ''),
    subtitle: String(subtitle || ''), at: Date.now() };
}
function toggleFavorite(type, item, subtitle) {
  const items = favoriteItems();
  const index = items.findIndex(x => x.type === type && x.id === Number(item.id));
  if (index >= 0) {
    items.splice(index, 1);
    writeLocalLibrary(FAVORITES_KEY, items);
    return false;
  }
  items.unshift(makeLocalItem(type, item, subtitle));
  writeLocalLibrary(FAVORITES_KEY, items);
  return true;
}
function rememberRecent(type, item, subtitle) {
  const items = recentItems().filter(x => !(x.type === type && x.id === Number(item.id)));
  items.unshift(makeLocalItem(type, item, subtitle));
  writeLocalLibrary(RECENT_KEY, items.slice(0, 20));
}
function clearFavorites() { writeLocalLibrary(FAVORITES_KEY, []); }
function clearRecent() { writeLocalLibrary(RECENT_KEY, []); }
const [storedVisitTs, storedVisitId] = String(storageGet(LECTURE_VISIT_KEY) || '').split(':').map(Number);
// null — первый визит: тогда все лекции не помечаем новыми, а только запоминаем границу для следующего раза
let lectureVisitCutoff = Number.isFinite(storedVisitTs) && storedVisitTs > 0 ? storedVisitTs : null;
let lectureVisitCutoffId = Number.isFinite(storedVisitId) && storedVisitId > 0 ? storedVisitId : 0;
let lectureVisitStoredCutoff = lectureVisitCutoff || 0;
let lectureVisitStoredCutoffId = lectureVisitCutoffId;
// Границу берём по времени сервера из самих лекций, а не по часам телефона:
// иначе телефон с ушедшими вперёд часами мог бы спрятать пометку у следующих лекций.
// Одной секунды мало — лекция может появиться в ту же секунду, что и предыдущая, — поэтому храним ещё и id.
// Сама граница на время визита не двигается: пометки «Новая» не должны исчезать при возврате в список.
function isNewLecture(l) {
  return lectureVisitCutoff !== null && (l.created_at > lectureVisitCutoff ||
    (l.created_at === lectureVisitCutoff && l.id > lectureVisitCutoffId));
}
function rememberSeenLectures(list) {
  let latestTs = lectureVisitStoredCutoff;
  let latestId = lectureVisitStoredCutoffId;
  for (const l of list) {
    if (l.created_at > latestTs || (l.created_at === latestTs && l.id > latestId)) {
      latestTs = l.created_at;
      latestId = l.id;
    }
  }
  if (latestTs > lectureVisitStoredCutoff ||
      (latestTs === lectureVisitStoredCutoff && latestId > lectureVisitStoredCutoffId)) {
    lectureVisitStoredCutoff = latestTs;
    lectureVisitStoredCutoffId = latestId;
    storageSet(LECTURE_VISIT_KEY, latestTs + ':' + latestId);
  }
}

function resetFilters() {
  for (const kind of ['lecture', 'book']) {
    Object.assign(filters[kind].root, { q: '', format: '', view: 'all' });
    Object.assign(filters[kind].section, { q: '', format: '', view: 'all', name: '' });
  }
}
// «Ёлка» должна находиться по запросу «елка»: в русских названиях ё пишут через е и наоборот
function normSearch(s) { return String(s).toLowerCase().replace(/ё/g, 'е'); }

// Приложение для Android открывает эту же страницу и добавляет в User-Agent «LecturePortalApp/<номер версии>»
const appMatch = /LecturePortalApp\/(\d+)/.exec(navigator.userAgent);
const inApp = !!appMatch;
const appVersion = appMatch ? Number(appMatch[1]) : 0;
let appCfg = { android: { available: false } };
let installPrompt = null;   // отложенное «Установить» от Chrome на Android
let listReload = null;      // обновляет открытый список лекций на месте (без сброса поиска)
let syncToken = null;       // отпечаток списка, который сейчас на экране
let offlineScreen = false;
window.addEventListener('beforeinstallprompt', e => { e.preventDefault(); installPrompt = e; });

// ------------------------------------------------------------------ утилиты
const ICONS = {
  search: '<circle cx="10.5" cy="10.5" r="7"/><path d="M16 16l5 5"/>',
  filter: '<path d="M3 7h3m5 0h10M3 17h10m5 0h3"/><circle cx="8.5" cy="7" r="2.5"/><circle cx="15.5" cy="17" r="2.5"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 4-6 8-6s8 2 8 6"/>',
  shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>',
  play: '<path d="M7 4l13 8-13 8z"/>',
  file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
  check: '<path d="M5 12l5 5L20 7"/>',
  back: '<path d="M15 18l-6-6 6-6"/>',
  next: '<path d="M9 18l6-6-6-6"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
  download: '<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>',
  external: '<path d="M14 4h6v6M20 4l-9 9M18 14v5H5V6h5"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M16 7l3 3"/>',
  logout: '<path d="M9 4H5v16h4M16 8l4 4-4 4M20 12H9"/>',
  eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  refresh: '<path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7"/>',
  users: '<circle cx="9" cy="8" r="3.5"/><path d="M2 20c0-3.5 3-5.5 7-5.5s7 2 7 5.5M17 5a3.5 3.5 0 0 1 0 7M22 20c0-2.5-1.5-4.2-4-5"/>',
  school: '<path d="M3 21h18M5 21V8l7-4 7 4v13M9 21v-6h6v6M9 11h.01M15 11h.01"/>',
  cap: '<path d="M2 9l10-5 10 5-10 5z"/><path d="M6 11v5c3 2.5 9 2.5 12 0v-5"/>',
  phone: '<rect x="7" y="2" width="10" height="20" rx="2.5"/><path d="M11 18h2"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  arrow: '<path d="M4 12h16m-6 -6 6 6-6 6"/>',
  book: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20V3H6.5A2.5 2.5 0 0 0 4 5.5z"/><path d="M4 19.5A2.5 2.5 0 0 0 6.5 22H20v-5"/>',
  chart: '<path d="M3 21h18"/><path d="M6 21V11M11 21V5M16 21v-8M21 21V8"/>',
  sort: '<path d="M7 4v16M7 20l-3-3M7 20l3-3M17 20V4M17 4l-3 3M17 4l3 3"/>',
  pin: '<path fill="currentColor" stroke="none" d="M5 4a2 2 0 012-2h10a2 2 0 012 2v18l-7-4.5L5 22z"/>',
  star: '<path d="M12 3l2.7 5.5 6 .9-4.3 4.2 1 6-5.4-2.8L6.6 19.6l1-6L3.3 9.4l6-.9z"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  moon: '<path d="M20 14.5A8.5 8.5 0 1 1 9.5 4a7 7 0 1 0 10.5 10.5z"/>',
  restore: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
};

function icon(name) {
  const s = document.createElement('span');
  s.className = 'ico';
  s.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || '') + '</svg>';
  return s;
}

// Только названия из этого списка попадают в адрес символа. Код дисциплины
// и регистр букв не влияют на выбор рисунка или на группировку каталога.
const SUBJECT_SIGNS = [
  [/баз[аы]? данных|базами данных|субд|sql/, 'database'],
  [/алгоритм/, 'algorithm'],
  [/веб|сайт|html/, 'web'],
  [/информационн.*безопасн|^безопасность$|защит.*информац|основы иб|криптограф/, 'security'],
  [/сетев|сети|телекоммуникац|администрир/, 'network'],
  [/операционн.*систем|linux|архитектур.*компьют/, 'system'],
  [/проектирован.*систем|информационн.*систем|моделирован/, 'design'],
  [/програм|информатик|python|java/, 'code'],
  [/механик|детали машин|сопротивление материалов/, 'mechanics'],
  [/геодези|топограф|землеустр/, 'geodesy'],
  [/метролог|график|черчени|стандартизац/, 'ruler'],
  [/электр|радиотех/, 'electricity'],
  [/мост|искусственн.*сооружен|тоннел/, 'viaduct'],
  [/материал|конструкци/, 'materials'],
  [/строительн.*машин|сельскохозяйств|трактор/, 'tractor'],
  [/перевозк|транспорт|логистик/, 'truck'],
  [/изыскани|географ|кадастр/, 'compass'],
  [/ремонт.*дорог|эксплуатаци.*дорог|охрана труда|безопасность жизн/, 'repairs'],
  [/дорог|дорожн/, 'road'],
  [/автомобил|двигател/, 'car'],
  [/экономик|финанс|управлен|менеджмент|бухгалтер/, 'chart'],
  [/математик|геометри|алгебр|статистик/, 'math'],
  [/биологи|экологи|природ/, 'leaf'],
  [/физик|хими|естествознан/, 'atom'],
  [/истори|право|обществозн|философ/, 'history'],
  [/язык|литератур|речь/, 'pen'],
];
function drawing(file, id, box, className) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', box);
  svg.setAttribute('class', className);
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  const use = document.createElementNS(ns, 'use');
  use.setAttribute('href', '/' + file + '.svg#' + id);
  svg.append(use);
  return svg;
}
function plate(id) {
  return drawing('subjects', id, '0 0 62 62', 'plate');
}
function subjectPlate(title) {
  const name = sectionName(title || '').name.toLowerCase().replace(/ё/g, 'е');
  const sign = SUBJECT_SIGNS.find(([pattern]) => pattern.test(name));
  return plate(sign ? sign[1] : 'textbook');
}
function scene(id) {
  return h('div', { class: 'engraving ' + id, 'aria-hidden': 'true' },
    drawing('scenes', id, '0 0 900 194', 'panorama'));
}
function pageTitle(text, sign, className = 'h1') {
  return h('div', { class: 'page-title' },
    h('h1', { class: className }, text), plate(sign));
}

// Закладка обозначает закрепление преподавателем, звезда — личное избранное.
function pinnedPill(label) {
  return h('span', { class: 'pill pinned-pill' }, icon('pin'), label || 'Важно');
}

function pinToggle(input, title, hint) {
  return h('label', { class: 'pin-toggle' }, input,
    h('span', { class: 'pin-toggle-ico' }, icon('pin')),
    h('span', { class: 'pin-toggle-text' },
      h('span', { class: 'pin-toggle-title' }, title),
      h('span', { class: 'pin-toggle-hint' }, hint)),
    h('span', { class: 'pin-toggle-switch', 'aria-hidden': 'true' }));
}

function favoriteButton(type, item, subtitle, onChange, withText) {
  const label = withText ? h('span') : null;
  const btn = h('button', {
    type: 'button', class: 'favorite-btn' + (withText ? ' with-text' : ''), 'aria-pressed': 'false',
  }, icon('star'), label);
  function paint() {
    const active = isFavorite(type, item.id);
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-pressed', String(active));
    const text = (active ? 'Убрать из избранного: ' : 'Добавить в избранное: ') + item.title;
    btn.setAttribute('aria-label', text);
    btn.title = text;
    if (label) label.textContent = active ? 'В избранном' : 'В избранное';
  }
  btn.addEventListener('click', ev => {
    ev.preventDefault();
    ev.stopPropagation();
    const active = toggleFavorite(type, item, subtitle);
    paint();
    toast(active ? 'Добавлено в избранное' : 'Удалено из избранного');
    if (onChange) onChange(active);
  });
  paint();
  return btn;
}

function quickViewSwitch(label, current, counts, onChange, allLabel) {
  const buttons = new Map();
  const options = [['all', 'list', allLabel], ['favorites', 'star', 'Избранное'], ['recent', 'clock', 'Недавние']];
  const node = h('div', { class: 'seg quick-seg', role: 'group', 'aria-label': label },
    options.map(([value, ic, text]) => {
      const btn = h('button', {
        type: 'button', 'aria-pressed': String(current === value), onclick: () => onChange(value),
      }, icon(ic), h('span', { class: 'quick-label' }, text), h('span', { class: 'quick-count' }, ''));
      buttons.set(value, btn);
      return btn;
    }));
  function update(nextCurrent, nextCounts, searching = false) {
    buttons.forEach((btn, value) => {
      const active = value === nextCurrent;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-pressed', String(active));
      const count = btn.querySelector('.quick-count');
      const n = Number(nextCounts[value]) || 0;
      count.textContent = String(n);
      count.hidden = value === 'all' || !n || searching;
      if (value === 'all') btn.querySelector('.quick-label').textContent = searching ? 'Все' : allLabel;
    });
  }
  update(current, counts);
  return { node, update };
}

const PROPS = new Set(['value', 'checked', 'selected']);
function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else if (PROPS.has(k)) el[k] = v;
      else el.setAttribute(k, v === true ? '' : v);
    }
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c.nodeType ? c : document.createTextNode(String(c)));
  }
  return el;
}

// replaceChildren сам не раскрывает массивы и не пропускает null — делаем это тут
function fill(el, ...children) {
  el.replaceChildren(...children.flat(Infinity)
    .filter(c => c !== null && c !== undefined && c !== false)
    .map(c => (c.nodeType ? c : document.createTextNode(String(c)))));
}

let toastTimer = 0;
function toast(msg, isErr) {
  $toast.textContent = msg;
  $toast.className = 'show' + (isErr ? ' err' : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $toast.className = ''; }, 3200);
}

class ApiError extends Error {
  constructor(status, message, code) { super(message); this.status = status; this.code = code; }
}

async function api(method, url, body) {
  const opts = { method, credentials: 'same-origin', headers: { 'X-Requested-With': 'portal' } };
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  let res;
  try { res = await fetch(url, opts); } catch (e) { throw new ApiError(0, 'Нет связи с сервером. Проверьте интернет.'); }
  let data = null;
  try { data = await res.json(); } catch (e) { /* пустой ответ */ }
  if (!res.ok) throw new ApiError(res.status, (data && data.error) || ('Ошибка ' + res.status), data && data.code);
  return data;
}

function handleErr(e) {
  if (e && e.status === 401) { me = null; showLogin('Сессия закончилась — войдите снова'); return; }
  if (e && e.code === 'password_change_required' && me) { me.must_change = true; render(); return; }
  toast((e && e.message) || 'Что-то пошло не так', true);
}

const shortDate = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short' });
function catalogDate(ts) {
  const date = new Date(ts * 1000);
  return date.getFullYear() === new Date().getFullYear()
    ? shortDate.format(date).replace(/\.$/, '') : date.toLocaleDateString('ru-RU');
}
function fmtDate(ts) {
  return new Date(ts * 1000).toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' });
}
function fmtDateTime(ts) {
  return new Date(ts * 1000).toLocaleString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}
function fmtSize(n) {
  if (n < 1024) return n + ' Б';
  if (n < 1048576) return Math.round(n / 1024) + ' КБ';
  return (n / 1048576).toFixed(n < 10485760 ? 1 : 0) + ' МБ';
}
function plural(n, one, few, many) {
  const m10 = n % 10, m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return one;
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return few;
  return many;
}
function fmtCode(c) { return c.slice(0, 3) + ' ' + c.slice(3); }

function roleName(r) { return r === 'admin' ? 'Администратор' : r === 'teacher' ? 'Преподаватель' : 'Студент'; }
function initials(name) {
  const parts = String(name || '').trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return '?';
  if (/^\d/.test(parts[0])) return parts[0].slice(0, 3);   // группа: «383 ИБ» → «383»
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[1][0]).toUpperCase();
}
const isStaff = () => me && (me.role === 'teacher' || me.role === 'admin');

// ------------------------------------------------------------------ вход
function codeInputs(onComplete) {
  const boxes = Array.from({ length: 6 }, (_, i) => h('input', {
    class: 'digit', type: 'text', inputmode: 'numeric', pattern: '[0-9]*', maxlength: i === 0 ? '7' : '1',
    autocomplete: i === 0 ? 'one-time-code' : 'off', 'aria-label': 'Цифра ' + (i + 1),
  }));
  const value = () => boxes.map(b => b.value).join('');
  boxes.forEach((b, i) => {
    // Тап по уже заполненной клетке выделяет цифру: новая введённая заменит её, без Backspace.
    b.addEventListener('focus', () => b.select());
    b.addEventListener('input', () => {
      // Мобильная клавиатура может подставить код целиком без события paste.
      const digits = b.value.replace(/\D/g, '');
      if (digits.length > 1) {
        const part = digits.slice(0, 6);
        boxes.forEach((box, j) => { box.value = part[j] || ''; });
        boxes[Math.min(part.length, 5)].focus();
        if (part.length === 6) onComplete(part);
        return;
      }
      b.value = b.value.replace(/\D/g, '').slice(-1);
      if (b.value && i < 5) boxes[i + 1].focus();
      if (value().length === 6) onComplete(value());
    });
    b.addEventListener('keydown', e => {
      if (e.key === 'Backspace' && !b.value && i > 0) { boxes[i - 1].value = ''; boxes[i - 1].focus(); e.preventDefault(); }
    });
    b.addEventListener('paste', e => {
      const t = ((e.clipboardData && e.clipboardData.getData('text')) || '').replace(/\D/g, '').slice(0, 6);
      if (!t) return;
      e.preventDefault();
      boxes.forEach((box, k) => { box.value = t[k] || ''; });
      boxes[Math.min(t.length, 5)].focus();
      if (t.length === 6) onComplete(t);
    });
  });
  return {
    row: h('div', { class: 'code-row' }, boxes),
    value,
    clear() { boxes.forEach(b => { b.value = ''; }); boxes[0].focus(); },
  };
}

function installHint() {
  const ios = /iPad|iPhone|iPod/.test(navigator.userAgent);
  let dismissed = false;
  try { dismissed = localStorage.getItem('installHint') === '1'; } catch (e) { /* ignore */ }
  if (!ios || navigator.standalone || dismissed) return null;
  const box = h('div', { class: 'card install' },
    icon('phone'),
    h('div', null,
      h('b', null, 'Установите на iPhone'),
      'Нажмите «Поделиться» → «На экран „Домой“» — портал откроется как приложение.'),
    h('button', { class: 'btn btn-ghost btn-icon', 'aria-label': 'Закрыть', onclick: () => {
      try { localStorage.setItem('installHint', '1'); } catch (e) { /* ignore */ }
      box.remove();
    } }, icon('x')));
  return box;
}

// Приложение открыто внутри Android-оболочки, а на сервере лежит версия новее
function updateNotice() {
  const a = appCfg.android;
  if (!inApp || !a.available || !(a.version_code > appVersion)) return null;
  return h('div', { class: 'card install' },
    icon('download'),
    h('div', null,
      h('b', null, 'Доступна новая версия приложения'),
      'Скачайте файл и установите поверх текущей версии — вход сохранится.',
      h('div', { class: 'install-actions' },
        h('a', { class: 'btn btn-sm btn-primary', href: a.url }, icon('download'), 'Скачать' + (a.version_name ? ' ' + a.version_name : '')))));
}

// Обычный браузер на Android: предложить установить страницу как приложение или скачать APK
function appPromo() {
  const a = appCfg.android;
  const standalone = (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) || navigator.standalone;
  if (inApp || standalone || !/Android/i.test(navigator.userAgent)) return null;
  let dismissed = false;
  try { dismissed = localStorage.getItem('appPromo') === '1'; } catch (e) { /* ignore */ }
  if (dismissed || (!installPrompt && !a.available)) return null;
  const box = h('div', { class: 'card install' },
    icon('phone'),
    h('div', null,
      h('b', null, 'Приложение для Android'),
      'Откроется с экрана телефона, как обычное приложение.',
      h('div', { class: 'install-actions' },
        installPrompt ? h('button', { class: 'btn btn-sm btn-primary', onclick: async () => {
          const p = installPrompt;
          installPrompt = null;
          try { p.prompt(); await p.userChoice; } catch (e) { /* закрыли окно */ }
          box.remove();
        } }, 'Установить') : null,
        a.available ? h('a', { class: 'btn btn-sm' + (installPrompt ? '' : ' btn-primary'), href: a.url }, icon('download'), 'Скачать APK') : null)),
    h('button', { class: 'btn btn-ghost btn-icon', 'aria-label': 'Закрыть', onclick: () => {
      try { localStorage.setItem('appPromo', '1'); } catch (e) { /* ignore */ }
      box.remove();
    } }, icon('x')));
  return box;
}

function showOffline() {
  offlineScreen = true;
  listReload = null;
  document.title = cfg.title;
  $app.replaceChildren(h('div', { class: 'login-wrap' },
    h('div', { class: 'card login-card' },
      brandLogo(),
      h('div', { class: 'brand-kicker' }, 'РАДОСТ'),
      h('h1', { class: 'h1' }, cfg.title),
      h('p', { class: 'sub' }, 'Нет подключения к интернету. Лекции откроются, как только связь появится.'),
      h('button', { class: 'btn btn-primary btn-block', onclick: () => location.reload() }, icon('refresh'), 'Повторить'))));
  // navigator.onLine может быть true, а запрос всё равно не проходить: сеть ещё поднимается, сервер
  // запускается. Пробуем сами, с нарастающей паузой, а не ждём только события online.
  let wait = 3000;
  const retry = async () => {
    if (!offlineScreen) return;
    try {
      const m = await api('GET', '/api/me');
      offlineScreen = false;
      me = m;
      render();
      return;
    } catch (e) {
      if (e && e.status && e.status !== 0) {   // сервер ответил — значит связь есть, показываем обычный экран
        offlineScreen = false;
        render();
        return;
      }
    }
    setTimeout(retry, wait);
    wait = Math.min(30000, wait * 2);
  };
  setTimeout(retry, wait);
}

function showLogin(message) {
  let mode = loginMode;
  listReload = null;
  formDirty = false;
  const card = h('div', { class: 'card login-card' });
  const welcome = h('div', { class: 'welcome' },
    h('div', { class: 'wordmark' }, brandLogo(), 'РАДОСТ', themeToggle()),
    h('h1', null, cfg.title), cfg.org ? h('p', null, cfg.org) : null,
    scene('bridge'));
  $app.replaceChildren(h('main', { class: 'login-wrap portal-login' },
    h('div', { class: 'entrance' }, welcome, card), installHint(), appPromo(), updateNotice()));
  document.title = cfg.title;

  function paint(msg) {
    loginMode = mode;
    const err = h('div', { class: 'error', role: 'alert', hidden: !msg }, msg || '');
    const showErr = t => { err.textContent = t; err.hidden = false; };
    const seg = h('div', { class: 'seg', role: 'tablist', 'aria-label': 'Способ входа' },
      [['student', 'cap', 'Студент'], ['teacher', 'school', 'Преподаватель']].map(([value, ic, label]) =>
        h('button', { type: 'button', role: 'tab', class: mode === value ? 'active' : '',
          'aria-selected': String(mode === value), onclick: () => {
            if (mode === value) return;
            mode = value;
            paint();
            card.querySelector('input').focus();
          } }, icon(ic), label)));
    const adminLink = h('button', { type: 'button', class: 'admin-link', onclick: () => {
      mode = 'admin'; paint(); card.querySelector('input').focus();
    } }, icon('shield'), 'Вход для администратора');
    const head = [h('h2', null, mode === 'admin' ? 'Администратор' : 'Вход на портал')];
    if (mode !== 'admin') head.push(seg);
    if (mode === 'student') {
      let busy = false;
      const status = h('p', { class: 'entry-status', role: 'status' }, 'Введите 6 цифр для автоматического входа');
      const ui = codeInputs(async code => {
        if (busy) return;
        busy = true;
        status.textContent = 'Проверяем код…';
        try {
          me = await api('POST', '/api/login/student', { code });
          afterLogin();
        } catch (e) {
          showErr(e.message);
          status.textContent = 'Введите код ещё раз';
          ui.clear();
        }
        busy = false;
      });
      card.replaceChildren(...head,
        h('div', { class: 'label code-hint' }, 'Код группы'), ui.row, status, err,
        h('details', { class: 'help-code' }, h('summary', null, 'Где взять код?'),
          h('p', { class: 'hint' }, 'Спросите у куратора или администратора техникума. Полученный код можно вставить целиком.')),
        adminLink);
      if (matchMedia('(pointer: fine)').matches) ui.row.querySelector('input').focus();
    } else if (mode === 'teacher') {
      let busy = false;
      let layoutWarned = false;
      const key = h('input', { class: 'input key-input', id: 'login-key', type: 'text', autocomplete: 'off', autocapitalize: 'characters', autocorrect: 'off', spellcheck: 'false', placeholder: 'XXXX-XXXX', 'aria-label': 'Личный ключ' });
      const btn = h('button', { class: 'btn btn-primary btn-block', type: 'submit' }, 'Войти');
      key.addEventListener('input', () => {
        const raw = key.value;
        if (/[А-Яа-яЁё]/.test(raw)) { showErr('Переключите клавиатуру на английскую раскладку: ключ состоит из латинских букв и цифр'); layoutWarned = true; }
        else if (layoutWarned) { err.hidden = true; layoutWarned = false; }
        const caret = key.selectionStart == null ? raw.length : key.selectionStart;
        const digitsBefore = raw.slice(0, caret).replace(/[^A-Za-z0-9]/g, '').length;
        const clean = raw.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 8);
        const formatted = clean.length > 4 ? clean.slice(0, 4) + '-' + clean.slice(4) : clean;
        if (formatted === raw) return;   // ничего не поменяли — каретку не трогаем
        key.value = formatted;
        // Ставим каретку после того же числа введённых символов, иначе она прыгает в конец при правке середины.
        let seen = 0, pos = 0;
        for (let i = 0; i < formatted.length && seen < digitsBefore; i++) {
          if (/[A-Z0-9]/.test(formatted[i])) seen++;
          pos = i + 1;
        }
        if (seen < digitsBefore) pos = formatted.length;
        try { key.setSelectionRange(pos, pos); } catch (e) { /* старые браузеры */ }
      });
      const form = h('form', { class: 'stack', onsubmit: async ev => {
        ev.preventDefault();
        if (busy) return;
        busy = true;
        btn.disabled = true;
        try {
          me = await api('POST', '/api/login/teacher', { key: key.value });
          afterLogin();
        } catch (e) { showErr(e.message); }
        busy = false;
        btn.disabled = false;
      } },
        h('div', { class: 'field' },
          h('label', { class: 'label', for: 'login-key' }, 'Личный ключ'),
          h('div', { class: 'key-wrap' }, icon('key'), key),
          h('div', { class: 'hint' }, 'Введите 8 букв и цифр из ключа, который выдал администратор.')),
        err, btn,
        adminLink);
      card.replaceChildren(...head, form);
    } else {
      const login = h('input', { class: 'input', type: 'text', autocomplete: 'username', autocapitalize: 'none', autocorrect: 'off', spellcheck: 'false', placeholder: 'admin', 'aria-label': 'Логин администратора' });
      const pass = h('input', { class: 'input', type: 'password', autocomplete: 'current-password', placeholder: '••••••••', 'aria-label': 'Пароль' });
      const btn = h('button', { class: 'btn btn-primary btn-block', type: 'submit' }, 'Войти');
      const form = h('form', { class: 'stack', onsubmit: async ev => {
        ev.preventDefault();
        btn.disabled = true;
        try {
          me = await api('POST', '/api/login/admin', { login: login.value, password: pass.value });
          afterLogin();
        } catch (e) { showErr(e.message); pass.value = ''; }
        btn.disabled = false;
      } },
        h('div', { class: 'field' }, h('label', { class: 'label' }, 'Логин администратора'), login),
        h('div', { class: 'field' }, h('label', { class: 'label' }, 'Пароль'), pass),
        err, btn,
        h('button', { type: 'button', class: 'btn btn-ghost btn-sm', onclick: () => { mode = 'student'; paint(); } }, 'Другие способы входа'));
      card.replaceChildren(...head, form);
    }
  }
  paint(message);
}

function afterLogin() {
  resetFilters();
  // Если человеку прислали ссылку на лекцию или книгу, после входа он попадает туда, а не в общий список.
  render();
}

function showForcedPassword() {
  const err = h('div', { class: 'error', hidden: true, role: 'alert' });
  const oldPw = h('input', { class: 'input', type: 'password', autocomplete: 'current-password' });
  const n1 = h('input', { class: 'input', type: 'password', autocomplete: 'new-password' });
  const n2 = h('input', { class: 'input', type: 'password', autocomplete: 'new-password' });
  const btn = h('button', { class: 'btn btn-primary btn-block', type: 'submit' }, 'Сохранить пароль');
  const form = h('form', { class: 'stack', onsubmit: async ev => {
    ev.preventDefault();
    err.hidden = true;
    if (n1.value !== n2.value) { err.textContent = 'Новые пароли не совпадают'; err.hidden = false; return; }
    btn.disabled = true;
    try {
      await api('POST', '/api/password', { old: oldPw.value, new: n1.value });
      me.must_change = false;
      toast('Пароль изменён');
      render();
    } catch (e) { err.textContent = e.message; err.hidden = false; }
    btn.disabled = false;
  } },
    h('div', { class: 'field' }, h('label', { class: 'label' }, 'Временный пароль'), oldPw),
    h('div', { class: 'field' }, h('label', { class: 'label' }, 'Новый пароль (от 8 символов)'), n1),
    h('div', { class: 'field' }, h('label', { class: 'label' }, 'Повторите новый пароль'), n2),
    err, btn);
  $app.replaceChildren(h('div', { class: 'login-wrap' },
    h('div', { class: 'card login-card' },
      brandLogo(),
      h('div', { class: 'brand-kicker' }, 'РАДОСТ'),
      h('h1', { class: 'h1' }, 'Смена пароля'),
      h('p', { class: 'sub' }, 'Вы вошли с временным паролем. Придумайте свой — без этого портал недоступен.'),
      form,
      h('button', { class: 'btn btn-ghost btn-block', onclick: doLogout }, 'Выйти'))));
}

async function doLogout() {
  try { await api('POST', '/api/logout'); } catch (e) { /* уже вышли */ }
  me = null;
  resetFilters();
  loginMode = 'student';
  location.hash = '#/';
  render();
}

// ------------------------------------------------------------------ каркас
const ROUTES = [
  [/^\/$/, viewLectures, 'list'],
  [/^\/lecture\/(\d+)$/, viewLecture, 'list'],
  [/^\/subject\/(.+)$/, viewLectures, 'list'],
  [/^\/new$/, viewForm, 'new'],
  [/^\/edit\/(\d+)$/, viewForm, 'new'],
  [/^\/library$/, viewLibrary, 'library'],
  [/^\/library\/section\/(.+)$/, viewLibrary, 'library'],
  [/^\/book\/new$/, viewBookForm, 'library'],
  [/^\/book\/import$/, viewBookImport, 'library'],
  [/^\/book\/edit\/(\d+)$/, viewBookForm, 'library'],
  [/^\/book\/(\d+)$/, viewBook, 'library'],
  [/^\/saved$/, viewSaved, 'profile'],
  [/^\/my-stats$/, viewMyStats, 'profile'],
  [/^\/trash$/, viewTrash, 'profile'],
  [/^\/admin$/, viewAdmin, 'admin'],
  [/^\/profile$/, viewProfile, 'profile'],
];

function parseRoute() {
  const path = (location.hash.replace(/^#/, '') || '/');
  for (const [rx, view, tab] of ROUTES) {
    const m = rx.exec(path);
    if (m) return { view, tab, params: m.slice(1), path };
  }
  return { view: viewLectures, tab: 'list', params: [], path: '/' };
}

function header(r) {
  const deep = r.path !== '/' && !['/profile', '/admin', '/new', '/library'].includes(r.path);
  const sub = me.role === 'student' ? ('Группа ' + me.group.name) : me.user.full_name;
  return h('header', { class: 'portal-head' },
    h('div', { class: 'top' },
      deep ? h('button', { class: 'btn btn-icon', 'aria-label': 'Назад', onclick: () => {
        if (history.state?.portalBack) history.back();
        else location.hash = r.tab === 'library' ? '#/library' : r.tab === 'profile' ? '#/profile' : '#/';
      } }, icon('back')) : brandLogo(),
      h('div', { class: 'grow' },
        h('div', { class: 'brand-title' }, cfg.title),
        h('div', { class: 'brand-sub' }, sub))), tabbar(r), themeToggle());
}

function tabbar(r) {
  const items = [['list', '#/', 'list', me.role === 'teacher' ? 'Мои лекции' : 'Лекции']];
  items.push(['library', '#/library', 'book', 'Книги']); // короткая подпись: у администратора пять вкладок
  if (isStaff()) items.push(['new', '#/new', 'plus', 'Добавить']);
  if (me.role === 'admin') items.push(['admin', '#/admin', 'shield', 'Админка']);
  items.push(['profile', '#/profile', 'user', 'Профиль']);
  return h('nav', { class: 'tabbar' }, items.map(([key, href, ic, label]) =>
    h('a', { class: 'tab' + (r.tab === key ? ' active' : ''), href, 'aria-current': r.tab === key ? 'page' : null }, icon(ic), label)));
}

async function render() {
  const token = ++navToken;
  listReload = null;
  if (!me) return showLogin();
  if (me.must_change) return showForcedPassword();
  let r = parseRoute();
  if ((r.tab === 'new' && !isStaff()) || (r.tab === 'admin' && me.role !== 'admin') ||
      (['/my-stats', '/trash'].includes(r.path) && !isStaff())) {
    location.hash = '#/';
    return;
  }
  document.title = cfg.title;
  const isDetail = r.view === viewLecture || r.view === viewBook;
  const main = h('main', { class: 'content' + (isDetail ? ' detail-page' : '') }, h('div', { class: 'loading' }, 'Загрузка…'));
  $app.replaceChildren(h('div', { class: 'screen' }, header(r), main));
  window.scrollTo(0, 0);
  try {
    const node = await r.view(r.params);
    if (token !== navToken) return;
    listReload = (node && node.reload) || null;
    main.replaceChildren(...[].concat(node).filter(Boolean));
    const heading = main.querySelector('h1');
    if (heading) document.title = heading.textContent + ' — ' + cfg.title;
    if (r.view === viewLibrary || r.view === viewLectures) {
      // Возврат из материала или раздела: восстанавливаем место в списке.
      const pos = history.state?.catalog;
      if (pos) window.scrollTo(0, pos.top);
    }
  } catch (e) {
    if (token !== navToken) return;
    if (e.status === 401) { me = null; return showLogin('Сессия закончилась — войдите снова'); }
    if (e.code === 'password_change_required') { me.must_change = true; return render(); }
    main.replaceChildren(h('div', { class: 'card stack' },
      h('div', { class: 'error' }, e.message || 'Не удалось загрузить'),
      h('button', { class: 'btn', onclick: render }, icon('refresh'), 'Повторить')));
  }
}

// ------------------------------------------------------------------ список лекций
// Слова запроса могут встречаться в любом порядке и в разных полях.
function matchesWords(query, fields) {
  if (!query) return true;
  const text = normSearch(fields.join(' '));
  return query.split(/\s+/).every(word => text.includes(word));
}

function matchesFormat(item, format) {
  if (!format) return true;
  if (format === 'pinned') return item.pinned;
  if (format === 'video') return item.video || item.files.some(f => f.kind === 'video');
  if (format === 'files') return item.files.length > 0;
  if (format === 'link') return !!item.link;
  if (item.files) return item.files.some(f => f.name.toLowerCase().endsWith('.' + format));
  return item.file && item.file.ext.toLowerCase() === format;
}

// Код дисциплины остаётся частью адреса, поиска и ключа группировки.
function sectionName(section) {
  const match = section.match(/^([А-ЯЁ]{2,6}\.\d{1,3}(?:\.\d{1,3})*)\s+(.+)$/u);
  return match ? { code: match[1], name: match[2] } : { code: '', name: section };
}

// Поиск меняет список и его подпись, но не контекст и высоту шапки.
function catalogHeading(kind, catalog, section) {
  const lecture = kind === 'lecture';
  const { code, name } = sectionName(section || catalog);
  const back = section ? h('a', { class: 'subjects-link', href: lecture ? '#/' : '#/library',
    onclick: () => Object.assign(filters[kind].root, { q: '', format: '', view: 'all' })
  }, icon('back'), lecture ? 'Все предметы' : 'Все разделы') : null;
  const stat = h('span', { class: 'hero-stat' });
  const node = h('div', { class: section ? 'subject-heading' : 'hero catalog-title' },
    back, h('div', { class: 'catalog-copy' },
      h('h1', { class: 'hero-title' }, name), h('div', { class: 'hero-sub' }, stat)),
    section ? subjectPlate(section) : scene(lecture ? 'bridge' : 'desk'));
  function update(overview) {
    stat.textContent = code ? code + ' · ' + overview : overview;
  }
  return { node, update };
}

function catalogTools(kind, heading, quick, search, sort, state, paint) {
  const lecture = kind === 'lecture';
  const forms = lecture ? ['лекция', 'лекции', 'лекций'] : ['книга', 'книги', 'книг'];
  const formats = lecture
    ? [['video', 'Видео'], ['pdf', 'PDF'], ['files', 'С файлами']]
    : [['pdf', 'PDF'], ['epub', 'EPUB'], ['djvu', 'DjVu'], ['link', 'По ссылке']];
  const type = h('select', {
    class: 'select', 'aria-label': 'Тип материала',
    onchange: e => { state.format = e.target.value; paint(); }
  });
  fill(type, [['', 'Все материалы'], ['pinned', 'Только важные'], ...formats]
    .map(([value, name]) => h('option', { value }, name)));
  const expanded = !!history.state?.catalog?.expanded;
  const toggle = h('button', { type: 'button', class: 'btn filters-toggle', 'aria-label': 'Фильтры',
    'aria-controls': 'catalog-options', 'aria-expanded': String(expanded), onclick: () => {
      panel.hidden = !panel.hidden;
      toggle.setAttribute('aria-expanded', String(!panel.hidden));
    } }, icon('filter'), h('span', null, 'Фильтры'));
  const panel = h('div', { class: 'filter-panel', id: 'catalog-options', hidden: !expanded },
    h('label', { class: 'field' }, 'Тип материала', type));
  const result = h('span', { class: 'result-count', role: 'status', 'aria-atomic': 'true' });
  const reset = h('button', { class: 'clear-all', type: 'button', onclick: () => {
    state.q = state.format = search.value = '';
    state.view = 'all';
    paint();
    search.focus({ preventScroll: true });
  } }, icon('x'), 'Сбросить');
  const order = h('label', { class: 'sort-wrap' }, icon('sort'), sort);
  const row = h('div', { class: 'search-row' },
    h('label', { class: 'search-box' }, icon('search'), search), toggle);
  const header = h('div', { class: 'catalog-header' }, heading);
  const summary = h('div', { class: 'filter-summary' }, result, reset, order);
  const node = h('div', { class: 'catalog-tools' }, row, quick, panel, summary);

  function update(found, browsingSections) {
    const filtered = !!(state.q.trim() || state.format);
    type.value = state.format;
    toggle.classList.toggle('selected', !!state.format);
    // В избранном и недавних сохраняем порядок добавления или просмотра.
    order.hidden = browsingSections || state.view !== 'all';
    reset.hidden = !filtered;
    summary.hidden = !filtered && order.hidden;
    result.hidden = !filtered;
    result.textContent = filtered ? [found + ' ' + plural(found, ...forms),
      state.format && type.selectedOptions[0].textContent].filter(Boolean).join(' · ') : '';
  }
  return { header, node, update };
}

// Предмет и раздел живут прямо в адресе: работают «Назад», обновление страницы
// и прямая ссылка. Название может содержать пробелы, слэш и другие знаки.
function decodeSection(value) {
  if (!value) return '';
  try { return decodeURIComponent(value); } catch (e) { return value; }
}
function sectionHref(kind, name) {
  return (kind === 'lecture' ? '#/subject/' : '#/library/section/') + encodeURIComponent(name);
}
// Раздел поднимается, пока в нём есть хотя бы один видимый закреплённый материал.
function catalogSections(items, field) {
  const names = new Set();
  const pinned = new Set();
  for (const item of items) {
    names.add(item[field]);
    if (item.pinned) pinned.add(item[field]);
  }
  return [...names].sort((a, b) =>
    Number(pinned.has(b)) - Number(pinned.has(a)) || a.localeCompare(b, 'ru'));
}

function sectionCard(kind, name, detail, badges) {
  const { code, name: title } = sectionName(name);
  return h('a', { class: 'section-card', href: sectionHref(kind, name),
    // Вход в раздел с корневого экрана — с чистого листа; возврат кнопкой
    // «Назад» из материала поиск внутри раздела, наоборот, сохраняет.
    onclick: () => Object.assign(filters[kind].section,
      { q: '', format: '', view: 'all', name }) },
    subjectPlate(name),
    h('div', { class: 'grow' },
      h('h2', { class: 'section-title' }, title),
      h('div', { class: 'section-details' },
        code ? h('span', { class: 'section-code' }, code) : null,
        h('div', { class: 'section-meta' }, detail),
        badges && badges.some(Boolean) ? h('div', { class: 'badges section-badges' }, badges) : null)),
    h('span', { class: 'section-arrow', 'aria-hidden': 'true' }, icon('arrow')));
}

function lectureCard(l, isNew, onFavoriteChange, showSubject = true) {
  const videoCount = (l.video ? 1 : 0) + l.files.filter(f => f.kind === 'video').length;
  const documents = l.files.filter(f => f.kind !== 'video');
  const other = documents.length;
  const fileLabel = other === 1 ? documents[0].name.match(/\.([a-z0-9]{2,5})$/i)?.[1].toUpperCase() : '';
  return h('div', { class: 'material-card' },
    h('a', { class: 'card lecture' + (isNew ? ' is-new' : '') + (l.pinned ? ' is-pinned' : ''), href: '#/lecture/' + l.id },
      showSubject ? h('div', { class: 'row between' }, h('span', { class: 'tag' }, l.subject)) : null,
      h('h3', null, l.title),
      h('div', { class: 'meta' }, l.teacher.name + ' · ' + fmtDate(l.created_at)),
      h('div', { class: 'badges' },
        l.pinned ? pinnedPill() : null,
        isNew ? h('span', { class: 'pill new-pill' }, 'Новая') : null,
        !videoCount && !other && l.description ? h('span', { class: 'badge' }, icon('file'), 'Текст') : null,
        videoCount ? h('span', { class: 'badge' }, icon('play'), 'Видео') : null,
        other ? h('span', { class: 'badge' }, icon('file'), fileLabel || other + ' ' + plural(other, 'файл', 'файла', 'файлов')) : null,
        isStaff() && l.groups ? l.groups.map(g => h('span', { class: 'badge' }, icon('users'), g.name)) : null,
        isStaff() ? h('span', { class: 'badge' }, icon('eye'), String(l.views)) : null,
        isStaff() && !l.groups.length ? h('span', { class: 'badge off' }, 'нет групп') : null)),
    favoriteButton('lecture', l, l.subject, onFavoriteChange));
}

async function viewLectures(params) {
  const selected = decodeSection(params && params[0]);
  if (selected && filters.lecture.section.name !== selected) {
    Object.assign(filters.lecture.section, { q: '', format: '', view: 'all', name: selected });
  }
  const state = selected ? filters.lecture.section : filters.lecture.root;
  const first = await api('GET', '/api/lectures');
  let lectures = first.lectures;
  const newLectureIds = new Set(lectures.filter(isNewLecture).map(l => l.id));
  rememberSeenLectures(lectures);
  if (lectureVisitCutoff === null) {
    // Первый визит: уже существующие лекции не новые, а появившиеся позже в этом же сеансе — новые
    lectureVisitCutoff = lectureVisitStoredCutoff;
    lectureVisitCutoffId = lectureVisitStoredCutoffId;
  }
  syncToken = first.token;
  let subjects = [];
  const calcSubjects = () => {
    subjects = catalogSections(lectures, 'subject');
  };
  calcSubjects();

  const list = h('div', { class: 'stack section-grid' });
  const hero = catalogHeading('lecture', me.role === 'teacher' ? 'Мои лекции' : 'Лекции', selected);
  const quickSwitch = quickViewSwitch('Показывать лекции', state.view,
    { favorites: 0, recent: 0 },
    value => { state.view = value; paint(); }, selected ? 'Все' : 'Предметы');
  const adders = selected && isStaff() ? h('div', { class: 'row wrap' },
    h('a', { class: 'btn btn-sm btn-primary', href: '#/new',
      onclick: () => { pendingSubject = selected; } }, icon('plus'), 'Добавить лекцию в этот предмет')) : null;

  function paint() {
    const sectionItems = selected ? lectures.filter(l => l.subject === selected) : lectures;
    const q = normSearch(state.q.trim());
    const favorites = localItemMap(favoriteItems(), 'lecture');
    const recent = localItemMap(recentItems(), 'lecture');
    const counts = {
      favorites: sectionItems.filter(l => favorites.has(l.id)).length,
      recent: sectionItems.filter(l => recent.has(l.id)).length,
    };
    quickSwitch.update(state.view, counts, !!(q || state.format));
    // Корневой экран — только предметы. Лекции всех предметов показываем,
    // когда человек сам ищет, открыл избранное/недавние или выбрал тип материала.
    const browsingSections = !selected && state.view === 'all' && !q && !state.format;
    const shown = sectionItems.filter(l =>
      (state.view === 'all' ||
        (state.view === 'favorites' ? favorites.has(l.id) : recent.has(l.id))) &&
      matchesFormat(l, state.format) &&
      matchesWords(q, [l.title, l.subject, l.teacher.name, l.description,
        ...l.files.map(f => f.name), ...(l.groups || []).map(g => g.name)]));
    const localMap = state.view === 'favorites' ? favorites
      : state.view === 'recent' ? recent : null;
    if (localMap) {
      // В избранном и недавних важнее, что человек сам отметил или открывал последним.
      shown.sort((a, b) => ((localMap.get(b.id) || {}).at || 0) - ((localMap.get(a.id) || {}).at || 0));
    } else {
      // Закреплённые лекции всегда сверху, выбранная сортировка работает внутри каждой группы.
      shown.sort((a, b) => Number(!!b.pinned) - Number(!!a.pinned) || (lectureSort === 'title'
        ? a.title.localeCompare(b.title, 'ru')
        : !selected && lectureSort === 'subject'
          ? a.subject.localeCompare(b.subject, 'ru') || b.created_at - a.created_at
          : b.created_at - a.created_at));
    }
    const newCount = sectionItems.filter(l => newLectureIds.has(l.id)).length;
    hero.update(selected
      ? (sectionItems.length
        ? sectionItems.length + ' ' + plural(sectionItems.length, 'лекция', 'лекции', 'лекций') + (newCount ? ' · новых: ' + newCount : '')
        : 'В этом предмете пока нет лекций')
      : lectures.length
        ? lectures.length + ' ' + plural(lectures.length, 'лекция', 'лекции', 'лекций') +
          ' · ' + subjects.length + ' ' + plural(subjects.length, 'предмет', 'предмета', 'предметов') +
          (newCount ? ' · новых: ' + newCount : '')
        : 'Нет лекций');
    tools.update(shown.length, browsingSections);
    if (browsingSections) {
      list.className = 'stack section-grid';
      if (!lectures.length) {
        list.replaceChildren(h('div', { class: 'empty' },
          h('div', { class: 'ico' }, icon('list')),
          h('div', { class: 'big' }, isStaff() ? 'Лекций пока нет' : 'Пока нет лекций для вашей группы'),
          isStaff() ? h('a', { class: 'btn btn-primary', href: '#/new' }, icon('plus'), 'Добавить лекцию')
            : 'Загляните позже — преподаватели добавят материалы.'));
        return;
      }
      const grouped = new Map(subjects.map(subject => [subject, []]));
      lectures.forEach(l => grouped.get(l.subject).push(l));
      fill(list, subjects.map(subject => {
        const items = grouped.get(subject);
        const fresh = items.filter(l => newLectureIds.has(l.id)).length;
        const pinned = items.filter(l => l.pinned).length;
        const latest = Math.max(...items.map(l => l.created_at));
        return sectionCard('lecture', subject,
          [items.length + ' ' + plural(items.length, 'лекция', 'лекции', 'лекций') + ' · ',
           h('time', { datetime: new Date(latest * 1000).toISOString(), title: 'Последняя лекция — ' + fmtDate(latest) },
             catalogDate(latest))],
          [pinned ? pinnedPill('Важно: ' + pinned) : null,
           fresh ? h('span', { class: 'pill new-pill' }, 'Новых: ' + fresh) : null]);
      }));
      return;
    }
    list.className = 'stack card-grid';
    if (!shown.length) {
      const localEmpty = !state.format && state.view !== 'all' && !state.q;
      const sectionMissing = !!selected && !sectionItems.length;
      list.replaceChildren(h('div', { class: 'empty' },
        h('div', { class: 'ico' }, icon(state.view === 'favorites' ? 'star'
          : state.view === 'recent' ? 'clock' : 'list')),
        h('div', { class: 'big' }, sectionMissing ? 'Такого предмета нет'
          : localEmpty
            ? (state.view === 'favorites' ? 'В избранном пока пусто' : 'Недавно смотрели — пока пусто')
            : sectionItems.length ? 'Ничего не найдено'
              : (isStaff() ? 'Лекций пока нет' : 'Пока нет лекций для вашей группы')),
        sectionMissing ? h('div', { class: 'stack' },
          'Возможно, предмет переименовали или все лекции из него удалили.')
          : localEmpty ? h('div', { class: 'stack' },
            state.view === 'favorites'
              ? 'Нажмите звёздочку на карточке лекции, и она появится здесь.'
              : 'Откройте лекцию, и она появится здесь для быстрого возврата.',
            h('button', { class: 'btn', onclick: () => { state.view = 'all'; paint(); } },
              icon('list'), selected ? 'Показать лекции предмета' : 'Показать предметы'))
            : sectionItems.length ? 'Попробуйте другой запрос или сбросьте фильтры.'
              : (isStaff() ? h('a', { class: 'btn btn-primary', href: '#/new' }, icon('plus'), 'Добавить лекцию')
                : 'Загляните позже — преподаватели добавят материалы.')));
      return;
    }
    const onFavoriteChange = () => {
      if (state.view === 'favorites') { paint(); return; }
      const fav = localItemMap(favoriteItems(), 'lecture');
      const rec = localItemMap(recentItems(), 'lecture');
      quickSwitch.update(state.view, {
        favorites: sectionItems.filter(l => fav.has(l.id)).length,
        recent: sectionItems.filter(l => rec.has(l.id)).length,
      }, !!(q || state.format));
    };
    fill(list, shown.map(l => lectureCard(l, newLectureIds.has(l.id), onFavoriteChange, !selected)));
  }

  const search = h('input', {
    class: 'input search', type: 'search',
    placeholder: selected ? 'Поиск в предмете' : 'Поиск по лекциям', value: state.q,
    'aria-label': 'Поиск', oninput: e => { state.q = e.target.value; paint(); },
  });
  const sortSelect = h('select', {
    class: 'select', 'aria-label': 'Сортировка лекций',
    onchange: e => { lectureSort = e.target.value; storageSet(LECTURE_SORT_KEY, lectureSort); paint(); },
  },
    h('option', { value: 'date', selected: lectureSort === 'date' }, 'По дате'),
    h('option', { value: 'title', selected: lectureSort === 'title' }, 'По названию'),
    selected ? null : h('option', { value: 'subject', selected: lectureSort === 'subject' }, 'По предмету'));
  const tools = catalogTools('lecture', hero.node, quickSwitch.node, search, sortSelect, state, paint);
  paint();

  // Вызывается, когда сервер сообщил, что список изменился: обновляем на месте, поиск и фильтр остаются
  const reload = async () => {
    const data = await api('GET', '/api/lectures');
    const known = new Set(lectures.map(l => l.id));
    const fresh = data.lectures.filter(l => !known.has(l.id));
    fresh.forEach(l => newLectureIds.add(l.id));
    lectures = data.lectures;
    rememberSeenLectures(lectures);
    syncToken = data.token;
    calcSubjects();
    paint();
    if (fresh.length) toast(fresh.length === 1 ? 'Новая лекция: ' + fresh[0].title : 'Новых лекций: ' + fresh.length);
  };
  // Место под баннер «новая версия приложения»: заполняется сразу и позже, если версия появилась, пока приложение открыто
  const noticeSlot = h('div', { class: 'notice-slot' });
  fill(noticeSlot, updateNotice());
  reload.refreshNotice = () => fill(noticeSlot, updateNotice());
  return Object.assign([tools.header, noticeSlot, adders, tools.node, list], { reload });
}

// ------------------------------------------------------------------ лекция
function fileRow(f, onDelete) {
  const ico = f.kind === 'video' ? 'play' : 'file';
  return h('div', { class: onDelete ? 'file-row' : 'file-row attachment' },
    h('div', { class: 'file-ico' }, icon(ico)),
    h('div', { class: 'file-info' },
      h('div', { class: 'file-name' }, f.name),
      h('div', { class: 'file-size' }, fmtSize(f.size))),
    h('div', { class: 'file-actions' },
      onDelete ? h('button', { type: 'button', class: 'btn btn-sm btn-icon btn-danger', 'aria-label': 'Удалить файл', onclick: onDelete }, icon('trash')) : [
        f.inline ? h('a', { class: 'btn btn-sm btn-primary', href: '/files/' + f.id, target: '_blank', rel: 'noopener' },
          icon('external'), 'Открыть') : null,
        h('a', { class: 'btn btn-sm' + (f.inline ? '' : ' btn-primary'), href: '/files/' + f.id + '?download=1' },
          icon('download'), 'Скачать')]));
}

async function viewLecture([id]) {
  const { lecture: l } = await api('GET', '/api/lectures/' + id);
  rememberRecent('lecture', l, l.subject);
  const videos = l.files.filter(f => f.kind === 'video');
  const nodes = [];
  nodes.push(h('div', { class: 'stack lecture-detail' },
    h('div', { class: 'row wrap' }, subjectPlate(l.subject), h('span', { class: 'tag' }, l.subject),
      l.pinned ? pinnedPill('Важно · закреплено сверху') : null),
    h('h1', { class: 'h1' }, l.title),
    h('div', { class: 'meta' }, l.teacher.name + ' · ' + fmtDate(l.created_at)),
    favoriteButton('lecture', l, l.subject, null, true)));

  if (l.video) {
    nodes.push(h('div', { class: 'player' }, h('iframe', {
      src: l.video.embed_url, title: l.title, loading: 'lazy', allowfullscreen: true,
      allow: 'fullscreen; picture-in-picture; encrypted-media', referrerpolicy: 'strict-origin-when-cross-origin',
      sandbox: 'allow-scripts allow-same-origin allow-presentation allow-popups allow-popups-to-escape-sandbox',
    })));
    nodes.push(h('a', { class: 'btn btn-sm btn-ghost', href: l.video.source_url, target: '_blank', rel: 'noopener noreferrer' }, icon('external'), 'Открыть на сайте видеохостинга'));
  }
  videos.forEach(v => nodes.push(h('div', { class: 'player' }, h('video', {
    controls: true, playsinline: true, preload: 'metadata', src: '/files/' + v.id, 'aria-label': v.name,
  }))));

  if (l.description) nodes.push(h('div', { class: 'card desc' }, l.description));

  if (l.files.length) {
    nodes.push(h('div', { class: 'stack' },
      h('h2', { class: 'h2' }, 'Материалы'),
      h('div', { class: 'files' }, l.files.map(f => fileRow(f)))));
  }
  if (!l.video && !l.files.length && !l.description) {
    nodes.push(h('div', { class: 'empty' }, 'К этой лекции пока ничего не прикреплено.'));
  }

  if (me.role !== 'student') {
    nodes.push(h('div', { class: 'card stack' },
      h('div', { class: 'row wrap' },
        (l.groups || []).map(g => h('span', { class: 'badge' }, icon('users'), g.name)),
        h('span', { class: 'badge' }, icon('eye'), l.views + ' ' + plural(l.views, 'просмотр', 'просмотра', 'просмотров'))),
      l.can_edit ? h('div', { class: 'row' },
        h('a', { class: 'btn btn-block', href: '#/edit/' + l.id }, icon('edit'), 'Изменить'),
        h('button', { class: 'btn btn-danger', 'aria-label': 'Удалить лекцию', onclick: async () => {
          if (!confirm('Переместить лекцию «' + l.title + '» в корзину? Восстановить её можно будет в течение 30 дней.')) return;
          try { await api('DELETE', '/api/lectures/' + l.id); toast('Лекция перемещена в корзину'); location.hash = '#/'; } catch (e) { handleErr(e); }
        } }, icon('trash')),
      ) : null));
  }
  return nodes;
}

// У формы одна активная ошибка. Перемещаем только сообщение, чтобы не терять
// выделение групп, заполненные значения и файлы из локальной очереди.
function formFeedback() {
  const message = h('div', { class: 'error', id: 'form-error', role: 'alert', hidden: true });
  const slot = h('div', { hidden: true }, message);
  let invalid = null;
  function clear() {
    if (invalid) {
      invalid.removeAttribute('aria-invalid');
      invalid.removeAttribute('aria-describedby');
      invalid.removeEventListener('input', clear);
      invalid = null;
    }
    message.hidden = slot.hidden = true;
    slot.append(message);
  }
  function show(text, field) {
    clear();
    message.textContent = text;
    if (field) {
      invalid = field;
      field.setAttribute('aria-invalid', 'true');
      field.setAttribute('aria-describedby', message.id);
      field.addEventListener('input', clear);
      const container = field.closest('.field, .import-row');
      container.append(message);
      message.hidden = false;
      field.focus({ preventScroll: true });
      container.scrollIntoView({ block: 'center' });
    } else {
      message.hidden = slot.hidden = false;
      message.scrollIntoView({ block: 'center' });
    }
  }
  return { slot, show, clear };
}

// ------------------------------------------------------------------ форма лекции
function uploadFile(lid, file, onProgress) { return uploadTo('/api/lectures/' + lid + '/files', file, onProgress); }

function uploadTo(url, file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', url);
    xhr.setRequestHeader('X-Requested-With', 'portal');
    xhr.setRequestHeader('Content-Type', 'application/octet-stream');
    xhr.setRequestHeader('X-Filename', encodeURIComponent(file.name));
    xhr.upload.onprogress = e => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    xhr.onload = () => {
      let d = null;
      try { d = JSON.parse(xhr.responseText); } catch (e) { /* ignore */ }
      if (xhr.status < 300) resolve(d);
      else reject(new ApiError(xhr.status, (d && d.error) || ('Ошибка ' + xhr.status)));
    };
    xhr.onerror = () => reject(new ApiError(0, 'Обрыв соединения'));
    xhr.send(file);
  });
}

async function viewForm(params) {
  const editId = params[0] ? Number(params[0]) : null;
  const [groupsRes, listRes, detail] = await Promise.all([
    api('GET', '/api/groups'),
    api('GET', '/api/lectures'),
    editId ? api('GET', '/api/lectures/' + editId) : Promise.resolve(null),
  ]);
  const lec = detail ? detail.lecture : null;
  if (lec && !lec.can_edit) throw new ApiError(403, 'Нет прав на изменение этой лекции');
  const subjects = [...new Set(listRes.lectures.map(l => l.subject))];
  const selected = new Set(lec ? lec.groups.map(g => g.id) : []);
  const pending = [];
  const { slot, show: showErr, clear: clearError } = formFeedback();

  const title = h('input', { required: true, class: 'input', type: 'text', maxlength: '150', value: lec ? lec.title : '', placeholder: 'Например, введение в SQL' });
  const subject = h('input', { required: true, class: 'input', type: 'text', maxlength: '100', list: 'subjects', value: lec ? lec.subject : pendingSubject, placeholder: 'Например, базы данных' });
  pendingSubject = '';
  const desc = h('textarea', { class: 'textarea', maxlength: '5000', placeholder: 'О чём лекция, что повторить к следующему занятию…' });
  desc.value = lec ? lec.description : '';
  const video = h('input', { class: 'input', type: 'url', inputmode: 'url', autocapitalize: 'none', value: lec && lec.video ? lec.video.source_url : '', placeholder: 'https://rutube.ru/video/…' });
  const pinned = h('input', { type: 'checkbox', checked: !!(lec && lec.pinned) });

  const groupBox = h('div', { class: 'wrapchips', tabindex: '-1', role: 'group', 'aria-labelledby': 'lecture-groups' });
  const groupSummary = h('p', { class: 'hint', role: 'status' });
  const groupQuery = h('input', { class: 'input', type: 'search', placeholder: 'Найти группу',
    'aria-label': 'Найти группу', oninput: e => { e.stopPropagation(); paintGroups(); },
    onchange: e => e.stopPropagation(), onkeydown: e => { if (e.key === 'Enter') e.preventDefault(); } });
  function updateSelection() {
    const names = groupsRes.groups.filter(g => selected.has(g.id)).map(g => g.name);
    groupSummary.textContent = !groupsRes.groups.length ? 'Попросите администратора создать группу'
      : names.length ? 'Выбрано групп: ' + names.length + ' · ' + names.join(', ')
      : 'Выберите хотя бы одну группу';
  }
  function paintGroups() {
    updateSelection();
    const q = normSearch(groupQuery.value.trim());
    const matches = groupsRes.groups.filter(g => normSearch(g.name).includes(q));
    fill(groupBox, !groupsRes.groups.length ? null : matches.length ? matches.map(g => {
      const on = selected.has(g.id);
      const cb = h('input', { type: 'checkbox', checked: on });
      const mark = icon('check');
      mark.hidden = !on;
      const lab = h('label', { class: 'chip check' + (on ? ' on' : '') }, cb, mark, g.name);
      cb.addEventListener('change', () => {
        if (cb.checked) selected.add(g.id); else selected.delete(g.id);
        lab.classList.toggle('on', cb.checked);
        mark.hidden = !cb.checked;
        updateSelection();
      });
      return lab;
    }) : h('span', { class: 'hint' }, 'Такой группы нет. Проверьте номер.'));
  }
  paintGroups();

  const existing = h('div', { class: 'files' });
  function paintExisting() {
    fill(existing, (lec ? lec.files : []).map(f => fileRow(f, async () => {
      if (!confirm('Удалить файл «' + f.name + '»?')) return;
      try {
        await api('DELETE', '/api/files/' + f.id);
        lec.files = lec.files.filter(x => x.id !== f.id);
        paintExisting();
      } catch (e) { handleErr(e); }
    })));
  }
  paintExisting();

  const pendingBox = h('div', { class: 'files' });
  function paintPending() {
    fill(pendingBox, pending.map((p, i) => {
      const bar = h('div', { class: 'bar' });
      p.bar = bar;
      return h('div', { class: 'file-row' },
        h('div', { class: 'file-ico' }, icon('file')),
        h('div', { class: 'file-info' },
          h('div', { class: 'file-name' }, p.file.name),
          h('div', { class: 'file-size' }, fmtSize(p.file.size)),
          h('div', { class: 'progress' }, bar)),
        h('button', { type: 'button', class: 'btn btn-sm btn-icon', 'aria-label': 'Убрать', onclick: () => { pending.splice(i, 1); paintPending(); } }, icon('x')));
    }));
  }

  const picker = h('input', { type: 'file', multiple: true, hidden: true,
    accept: cfg.allowed_extensions.join(',') });
  const pickFiles = h('button', { type: 'button', class: 'btn', onclick: () => picker.click() }, icon('plus'), 'Добавить файлы');
  picker.addEventListener('change', () => {
    const room = cfg.max_files - (lec ? lec.files.length : 0);
    const reasons = [];
    for (const f of picker.files) {
      const ext = '.' + (f.name.split('.').pop() || '').toLowerCase();
      if (!cfg.allowed_extensions.includes(ext)) { reasons.push(f.name + ' — тип не поддерживается'); continue; }
      if (f.size > cfg.max_upload_mb * 1048576) { reasons.push(f.name + ' — больше ' + cfg.max_upload_mb + ' МБ'); continue; }
      if (pending.length >= room) { reasons.push('остальные — сверх лимита ' + cfg.max_files + ' файлов'); break; }
      pending.push({ file: f });
    }
    picker.value = '';
    if (reasons.length) showErr('Не добавлены: ' + reasons.join('; '), pickFiles); else clearError();
    paintPending();
  });

  const submit = h('button', { class: 'btn btn-primary btn-block', type: 'submit' }, lec ? 'Сохранить' : 'Опубликовать');
  const form = h('form', { class: 'stack', novalidate: true, onsubmit: async ev => {
    ev.preventDefault();
    clearError();
    if (!title.value.trim()) return showErr('Введите название лекции', title);
    if (!subject.value.trim()) return showErr('Укажите предмет', subject);
    if (!selected.size) return showErr(groupsRes.groups.length
      ? 'Выберите хотя бы одну группу' : 'Попросите администратора создать группу', groupBox);
    submit.disabled = true;
    const payload = { title: title.value, subject: subject.value, description: desc.value, group_ids: [...selected], video_url: video.value, pinned: pinned.checked };
    let lid = editId;
    try {
      if (editId) await api('PUT', '/api/lectures/' + editId, payload);
      else lid = (await api('POST', '/api/lectures', payload)).lecture.id;
    } catch (e) {
      submit.disabled = false;
      return showErr(e.message, e.code === 'invalid_groups' ? groupBox : e.code === 'invalid_video' ? video : null);
    }
    let failed = 0;
    // Идём по копии списка и убираем удачные файлы: иначе при повторной отправке они загрузятся дважды.
    for (const p of pending.slice()) {
      try {
        await uploadFile(lid, p.file, r => { if (p.bar) p.bar.style.width = Math.round(r * 100) + '%'; });
        if (p.bar) p.bar.className = 'bar done';
        const i = pending.indexOf(p);
        if (i >= 0) pending.splice(i, 1);
      } catch (e) { failed++; if (p.bar) p.bar.className = 'bar fail'; showErr('«' + p.file.name + '»: ' + e.message); }
    }
    submit.disabled = false;
    formDirty = false;   // данные уже на сервере: уход со страницы не должен спрашивать подтверждение
    if (failed) { toast('Лекция сохранена, но не все файлы загрузились', true); if (!editId) location.hash = '#/edit/' + lid; return; }
    toast(editId ? 'Изменения сохранены' : 'Лекция опубликована');
    location.hash = '#/lecture/' + lid;
  } },
    pageTitle(lec ? 'Изменить лекцию' : 'Новая лекция', 'pen'),
    h('div', { class: 'field required' }, h('label', { class: 'label', for: 'lecture-title' }, 'Название'), title),
    h('div', { class: 'field required' }, h('label', { class: 'label', for: 'lecture-subject' }, 'Предмет'), subject, h('datalist', { id: 'subjects' }, subjects.map(s => h('option', { value: s })))),
    h('div', { class: 'field required group-field' },
      h('span', { class: 'label', id: 'lecture-groups' }, 'Группы, которым доступна лекция'),
      groupsRes.groups.length > 6 ? groupQuery : null, groupBox, groupSummary),
    h('div', { class: 'field' },
      pinToggle(pinned, 'Закрепить сверху списка', 'Лекция с пометкой «Важно» и её предмет будут первыми в списках.')),
    h('h2', { class: 'h2' }, 'Материалы лекции'),
    h('div', { class: 'field' }, h('label', { class: 'label', for: 'lecture-description' }, 'Описание'), desc),
    h('div', { class: 'field' }, h('label', { class: 'label', for: 'lecture-video' }, 'Ссылка на видео'), video,
      h('div', { class: 'hint' }, 'RuTube, VK Видео или YouTube. Видео не хранится на портале — оно встраивается.')),
    h('div', { class: 'field' }, h('label', { class: 'label' }, 'Файлы'),
      existing, pendingBox, picker,
      pickFiles,
      h('div', { class: 'hint' }, 'PDF, презентации, документы, видео MP4/WebM. До ' + cfg.max_upload_mb + ' МБ каждый.')),
    slot, submit);
  title.id = 'lecture-title';
  subject.id = 'lecture-subject';
  desc.id = 'lecture-description';
  video.id = 'lecture-video';
  return h('div', { class: 'card form-card' }, guardForm(form));
}

// ------------------------------------------------------------------ библиотека
const COVER_COLORS = 8;
function coverClass(text) {
  let n = 0;
  for (const ch of text) n = (n * 31 + ch.codePointAt(0)) % 9973;
  return 'cover c' + (n % COVER_COLORS);
}
function bookLabel(b) { return b.file ? b.file.ext.toUpperCase() : (b.link ? 'WWW' : '—'); }

function cover(b, big) {
  return h('div', { class: coverClass(b.category) + (big ? ' big' : '') }, subjectPlate(b.category), h('span', null, bookLabel(b)));
}

function bookMeta(b) {
  const parts = [b.year, b.publisher].filter(Boolean);
  return parts.length ? parts.join(' · ') : '';
}

function bookCard(b, onFavoriteChange, showCategory = true) {
  const noSource = isStaff() && !b.file && !b.link;
  return h('div', { class: 'material-card' },
    h('a', { class: 'card book-card' + (b.pinned ? ' is-pinned' : ''), href: '#/book/' + b.id },
      cover(b),
      h('div', { class: 'grow' },
        showCategory ? h('div', null, h('span', { class: 'tag' }, b.category)) : null,
        h('h3', null, b.title),
        b.authors ? h('div', { class: 'meta' }, b.authors) : null,
        bookMeta(b) ? h('div', { class: 'meta' }, bookMeta(b)) : null,
        h('div', { class: 'badges' },
          b.pinned ? h('span', { class: 'badge pinned-badge' }, icon('pin'), 'Важно') : null,
          b.file ? h('span', { class: 'badge' }, icon('file'), b.file.ext.toUpperCase() + ', ' + fmtSize(b.file.size)) : null,
          b.link ? h('span', { class: 'badge' }, icon('external'), 'по ссылке') : null,
          noSource ? h('span', { class: 'badge off' }, 'нет файла') : null))),
    favoriteButton('book', b, b.category, onFavoriteChange));
}

async function viewLibrary(params) {
  const selected = decodeSection(params && params[0]);
  if (selected && filters.book.section.name !== selected) {
    Object.assign(filters.book.section, { q: '', format: '', view: 'all', name: selected });
  }
  const state = selected ? filters.book.section : filters.book.root;
  const first = await api('GET', '/api/books');
  let books = first.books;
  syncToken = first.token;
  let categories = [];
  // Разделы считаем по видимым книгам: счётчик на карточке должен совпадать
  // с тем, что человек увидит внутри, а пустых разделов быть не должно.
  const calcCategories = () => {
    categories = catalogSections(books, 'category');
  };
  calcCategories();

  const list = h('div', { class: 'stack section-grid' });
  const hero = catalogHeading('book', 'Книги', selected);
  const quickSwitch = quickViewSwitch('Показывать книги', state.view,
    { favorites: 0, recent: 0 },
    value => { state.view = value; paint(); }, selected ? 'Все' : 'Разделы');

  function paint() {
    const sectionItems = selected ? books.filter(b => b.category === selected) : books;
    const q = normSearch(state.q.trim());
    const favorites = localItemMap(favoriteItems(), 'book');
    const recent = localItemMap(recentItems(), 'book');
    quickSwitch.update(state.view, {
      favorites: sectionItems.filter(b => favorites.has(b.id)).length,
      recent: sectionItems.filter(b => recent.has(b.id)).length,
    }, !!(q || state.format));
    // Как и в лекциях: сначала разделы, а общий список — только для поиска,
    // избранного, недавних и фильтра по типу материала.
    const browsingSections = !selected && state.view === 'all' && !q && !state.format;
    const shown = sectionItems.filter(b =>
      (state.view === 'all' ||
        (state.view === 'favorites' ? favorites.has(b.id) : recent.has(b.id))) &&
      matchesFormat(b, state.format) &&
      matchesWords(q, [b.title, b.authors, b.category, b.publisher, b.year, b.description, b.file?.name]));
    const localMap = state.view === 'favorites' ? favorites
      : state.view === 'recent' ? recent : null;
    if (localMap) {
      shown.sort((a, b) => ((localMap.get(b.id) || {}).at || 0) - ((localMap.get(a.id) || {}).at || 0));
    } else {
      // Закреплённые книги всегда сверху, выбранная сортировка работает внутри каждой группы.
      shown.sort((a, b) => Number(!!b.pinned) - Number(!!a.pinned) || (bookSort === 'date'
        ? b.created_at - a.created_at || a.title.localeCompare(b.title, 'ru')
        : bookSort === 'category'
          ? a.category.localeCompare(b.category, 'ru') || a.title.localeCompare(b.title, 'ru')
          : a.title.localeCompare(b.title, 'ru')));
    }
    hero.update(selected
      ? (sectionItems.length
        ? sectionItems.length + ' ' + plural(sectionItems.length, 'книга', 'книги', 'книг')
        : 'В этом разделе пока нет книг')
      : books.length
        ? books.length + ' ' + plural(books.length, 'книга', 'книги', 'книг') +
          ' · ' + categories.length + ' ' + plural(categories.length, 'раздел', 'раздела', 'разделов')
        : 'Нет книг');
    tools.update(shown.length, browsingSections);
    if (browsingSections) {
      list.className = 'stack section-grid';
      if (!books.length) {
        list.replaceChildren(h('div', { class: 'empty' },
          h('div', { class: 'ico' }, icon('book')),
          h('div', { class: 'big' }, 'В библиотеке пока нет книг'),
          isStaff() ? 'Добавьте первый учебник кнопками выше.'
            : 'Загляните позже — преподаватели добавят учебники.'));
        return;
      }
      const grouped = new Map(categories.map(category => [category, []]));
      books.forEach(b => grouped.get(b.category).push(b));
      fill(list, categories.map(category => {
        const items = grouped.get(category);
        const pinned = items.filter(b => b.pinned).length;
        const detail = items.length + ' ' + plural(items.length, 'книга', 'книги', 'книг');
        return sectionCard('book', category, detail,
          [pinned ? pinnedPill('Важно: ' + pinned) : null]);
      }));
      return;
    }
    list.className = 'stack card-grid';
    if (!shown.length) {
      const localEmpty = !state.format && state.view !== 'all' && !state.q;
      const sectionMissing = !!selected && !sectionItems.length;
      list.replaceChildren(h('div', { class: 'empty' },
        h('div', { class: 'ico' }, icon(state.view === 'favorites' ? 'star'
          : state.view === 'recent' ? 'clock' : 'book')),
        h('div', { class: 'big' }, sectionMissing ? 'Такого раздела нет'
          : localEmpty
            ? (state.view === 'favorites' ? 'В избранном пока пусто' : 'Недавно смотрели — пока пусто')
            : sectionItems.length ? 'Ничего не найдено' : 'В библиотеке пока нет книг'),
        sectionMissing ? h('div', { class: 'stack' },
          'Возможно, раздел переименовали или все книги из него удалили.')
          : localEmpty ? h('div', { class: 'stack' },
            state.view === 'favorites'
              ? 'Нажмите звёздочку на карточке книги, и она появится здесь.'
              : 'Откройте книгу, и она появится здесь для быстрого возврата.',
            h('button', { class: 'btn', onclick: () => { state.view = 'all'; paint(); } },
              icon('book'), selected ? 'Показать книги раздела' : 'Показать разделы'))
            : sectionItems.length ? 'Попробуйте другой запрос или сбросьте фильтры.'
              : (isStaff() ? 'Добавьте первый учебник кнопками выше.'
                : 'Загляните позже — преподаватели добавят учебники.')));
      return;
    }
    const onFavoriteChange = () => {
      if (state.view === 'favorites') { paint(); return; }
      const fav = localItemMap(favoriteItems(), 'book');
      const rec = localItemMap(recentItems(), 'book');
      quickSwitch.update(state.view, {
        favorites: sectionItems.filter(b => fav.has(b.id)).length,
        recent: sectionItems.filter(b => rec.has(b.id)).length,
      }, !!(q || state.format));
    };
    fill(list, shown.map(b => bookCard(b, onFavoriteChange, !selected)));
  }

  const search = h('input', {
    class: 'input search', type: 'search',
    placeholder: selected ? 'Поиск в разделе' : 'Поиск по книгам', value: state.q,
    'aria-label': 'Поиск по библиотеке', oninput: e => { state.q = e.target.value; paint(); },
  });
  const sortSelect = h('select', {
    class: 'select', 'aria-label': 'Сортировка книг',
    onchange: e => { bookSort = e.target.value; storageSet(BOOK_SORT_KEY, bookSort); paint(); },
  },
    h('option', { value: 'date', selected: bookSort === 'date' }, 'По дате'),
    h('option', { value: 'title', selected: bookSort === 'title' }, 'По названию'),
    h('option', { value: 'category', selected: bookSort === 'category' }, 'По разделу'));
  const tools = catalogTools('book', hero.node, quickSwitch.node, search, sortSelect, state, paint);
  paint();

  // Каталог изменился (книгу добавили с другого устройства) — обновляем на месте, поиск и фильтр остаются
  const reload = async () => {
    const data = await api('GET', '/api/books');
    const known = new Set(books.map(b => b.id));
    const fresh = data.books.filter(b => !known.has(b.id));
    books = data.books;
    syncToken = data.token;
    calcCategories();
    paint();
    if (fresh.length) toast(fresh.length === 1 ? 'Новая книга: ' + fresh[0].title : 'Новых книг: ' + fresh.length);
  };
  reload.stateUrl = '/api/books/state';

  const adders = isStaff() ? h('div', { class: 'row wrap book-adders' },
    h('a', { class: 'btn btn-sm btn-primary', href: '#/book/new',
      onclick: () => { pendingCategory = selected; } }, icon('plus'),
      selected ? 'Добавить книгу в этот раздел' : 'Добавить книгу'),
    h('a', { class: 'btn btn-sm', href: '#/book/import',
      onclick: () => { pendingCategory = selected; } }, icon('file'), 'Загрузить несколько')) : null;
  return Object.assign([tools.header, adders, tools.node, list,
    h('p', { class: 'hint' }, 'Книги размещены для обучения в техникуме. Не распространяйте файлы за его пределами.')], { reload });
}

async function viewBook([id]) {
  const { book: b } = await api('GET', '/api/books/' + id);
  rememberRecent('book', b, b.category);
  const nodes = [];
  nodes.push(h('div', { class: 'card book-head book-hero' },
    cover(b, true),
    h('div', { class: 'stack' },
      h('div', { class: 'row wrap' }, h('span', { class: 'tag' }, b.category),
        b.pinned ? pinnedPill('Важно · закреплено сверху') : null),
      h('h1', { class: 'h1' }, b.title),
      b.authors ? h('div', { class: 'meta' }, b.authors) : null,
      bookMeta(b) ? h('div', { class: 'meta' }, bookMeta(b)) : null,
      favoriteButton('book', b, b.category, null, true))));

  const actions = [];
  if (b.file) {
    if (b.file.inline) actions.push(h('a', { class: 'btn btn-primary btn-block', href: '/files/book/' + b.id, target: '_blank', rel: 'noopener' }, icon('eye'), 'Читать'));
    actions.push(h('a', { class: 'btn btn-block' + (b.file.inline ? '' : ' btn-primary'), href: '/files/book/' + b.id + '?download=1' },
      icon('download'), 'Скачать · ' + b.file.ext.toUpperCase() + ', ' + fmtSize(b.file.size)));
  }
  if (b.link && /^https?:\/\//i.test(b.link)) {
    let host = '';
    try { host = new URL(b.link).hostname; } catch (e) { /* адрес проверен сервером */ }
    actions.push(h('a', { class: 'btn btn-block' + (b.file ? '' : ' btn-primary'), href: b.link, target: '_blank', rel: 'noopener noreferrer' },
      icon('external'), host ? 'Открыть на ' + host : 'Открыть по ссылке'));
  }
  if (actions.length) nodes.push(h('div', { class: 'card stack book-actions' },
    h('h2', { class: 'h2' }, 'Доступ к книге'), actions));
  else nodes.push(h('div', { class: 'card empty' },
    h('div', { class: 'ico' }, icon('book')),
    'У книги пока нет ни файла, ни ссылки. Студенты её не видят — добавьте файл через «Изменить».'));

  if (b.file && !b.file.inline) nodes.push(h('p', { class: 'hint' }, 'Файл ' + b.file.ext.toUpperCase() + ' откроется в программе для чтения на вашем устройстве.'));
  if (b.description) nodes.push(h('div', { class: 'card stack' },
    h('h2', { class: 'h2' }, 'Описание'), h('div', { class: 'desc' }, b.description)));
  if (b.source) nodes.push(h('div', { class: 'card stack' },
    h('h2', { class: 'h2' }, 'Источник'), kv('shield', 'Основание размещения', b.source)));
  nodes.push(h('div', { class: 'meta' }, 'Добавил(а): ' + b.added_by.name + ' · ' + fmtDate(b.created_at)));

  if (b.can_edit) {
    nodes.push(h('div', { class: 'row' },
      h('a', { class: 'btn btn-block', href: '#/book/edit/' + b.id }, icon('edit'), 'Изменить'),
      h('button', { class: 'btn btn-danger', 'aria-label': 'Удалить книгу', onclick: async () => {
        if (!confirm('Переместить книгу «' + b.title + '» в корзину? Восстановить её можно будет в течение 30 дней.')) return;
        try { await api('DELETE', '/api/books/' + b.id); toast('Книга перемещена в корзину'); location.hash = '#/library'; } catch (e) { handleErr(e); }
      } }, icon('trash'))));
  }
  return nodes;
}

async function viewBookForm(params) {
  const editId = params[0] ? Number(params[0]) : null;
  const [list, detail] = await Promise.all([
    api('GET', '/api/books'),
    editId ? api('GET', '/api/books/' + editId) : Promise.resolve(null),
  ]);
  const book = detail ? detail.book : null;
  if (book && !book.can_edit) throw new ApiError(403, 'Править можно только свои книги');
  let pending = null;
  let hadFile = !!(book && book.file);
  const { slot, show: showErr, clear: clearError } = formFeedback();
  const text = (value, ph, max) => h('input', { class: 'input', type: 'text', maxlength: String(max), value: value || '', placeholder: ph });

  const title = text(book && book.title, 'Например: Основы информационной безопасности', 200);
  const authors = text(book && book.authors, 'Например: Шаньгин В.Ф.', 200);
  const category = text(book ? book.category : pendingCategory, 'Например: ОП.01 Основы информационной безопасности', 100);
  pendingCategory = '';
  const year = h('input', { class: 'input', type: 'text', inputmode: 'numeric', maxlength: '4', value: book && book.year ? String(book.year) : '', placeholder: '2024' });
  const publisher = text(book && book.publisher, 'Например: Академия', 100);
  const desc = h('textarea', { class: 'textarea', maxlength: '3000', placeholder: 'О чём книга, какие разделы, для какого курса…' });
  desc.value = book ? book.description : '';
  const link = h('input', { class: 'input', type: 'url', inputmode: 'url', autocapitalize: 'none', value: book && book.link ? book.link : '', placeholder: 'https://…' });
  const source = text(book && book.source, 'Например: издательство «Академия», по договору; свободная лицензия', 300);
  const pinned = h('input', { type: 'checkbox', checked: !!(book && book.pinned) });

  const fileBox = h('div', { class: 'files' });
  function paintFile() {
    const rows = [];
    if (pending) {
      rows.push(h('div', { class: 'file-row' },
        h('div', { class: 'file-ico' }, icon('file')),
        h('div', { class: 'file-info' },
          h('div', { class: 'file-name' }, pending.file.name),
          h('div', { class: 'file-size' }, fmtSize(pending.file.size)),
          h('div', { class: 'progress' }, (pending.bar = h('div', { class: 'bar' })))),
        h('button', { type: 'button', class: 'btn btn-sm btn-icon', 'aria-label': 'Убрать', onclick: () => { pending = null; paintFile(); } }, icon('x'))));
    } else if (hadFile && book.file) {
      rows.push(h('div', { class: 'file-row' },
        h('div', { class: 'file-ico' }, icon('file')),
        h('div', { class: 'file-info' },
          h('div', { class: 'file-name' }, book.file.name),
          h('div', { class: 'file-size' }, fmtSize(book.file.size))),
        h('button', { type: 'button', class: 'btn btn-sm btn-icon btn-danger', 'aria-label': 'Удалить файл', onclick: async () => {
          if (!confirm('Удалить файл книги «' + book.file.name + '»?')) return;
          try { await api('DELETE', '/api/books/' + book.id + '/file'); book.file = null; hadFile = false; paintFile(); } catch (e) { handleErr(e); }
        } }, icon('trash'))));
    }
    fill(fileBox, rows);
  }
  paintFile();

  const picker = h('input', { type: 'file', hidden: true, accept: cfg.book_extensions.join(',') });
  const pickFiles = h('button', { type: 'button', class: 'btn', onclick: () => picker.click() }, icon('plus'), hadFile || pending ? 'Заменить файл' : 'Выбрать файл');
  picker.addEventListener('change', () => {
    const f = picker.files[0];
    picker.value = '';
    if (!f) return;
    const ext = '.' + (f.name.split('.').pop() || '').toLowerCase();
    if (!cfg.book_extensions.includes(ext)) return showErr('Тип файла «' + f.name + '» не поддерживается. Подойдут: ' + cfg.book_extensions.join(', '), pickFiles);
    if (f.size > cfg.max_upload_mb * 1048576) return showErr('Файл «' + f.name + '» больше ' + cfg.max_upload_mb + ' МБ', pickFiles);
    clearError();
    pending = { file: f };
    paintFile();
  });

  const submit = h('button', { class: 'btn btn-primary btn-block', type: 'submit' }, book ? 'Сохранить' : 'Добавить в библиотеку');
  const form = h('form', { class: 'stack', novalidate: true, onsubmit: async ev => {
    ev.preventDefault();
    clearError();
    if (!title.value.trim()) return showErr('Введите название книги', title);
    if (!category.value.trim()) return showErr('Укажите дисциплину или раздел', category);
    if (year.value.trim() && (!/^\d{4}$/.test(year.value.trim()) || year.value < 1800 || year.value > 2100)) {
      return showErr('Укажите год издания от 1800 до 2100', year);
    }
    submit.disabled = true;
    const payload = {
      title: title.value, authors: authors.value, category: category.value, year: year.value.trim() || null,
      publisher: publisher.value, description: desc.value, link: link.value, source: source.value, pinned: pinned.checked,
    };
    let bid = editId;
    try {
      if (editId) await api('PUT', '/api/books/' + editId, payload);
      else bid = (await api('POST', '/api/books', payload)).book.id;
    } catch (e) {
      submit.disabled = false;
      return showErr(e.message, e.code === 'invalid_link' ? link : e.code === 'invalid_year' ? year : null);
    }
    if (pending) {
      try {
        await uploadTo('/api/books/' + bid + '/file', pending.file, r => { if (pending && pending.bar) pending.bar.style.width = Math.round(r * 100) + '%'; });
      } catch (e) {
        submit.disabled = false;
        formDirty = false;
        toast('Книга сохранена, но файл не загрузился', true);
        if (!editId) location.hash = '#/book/edit/' + bid;
        return showErr('Файл: ' + e.message);
      }
    }
    submit.disabled = false;
    formDirty = false;
    toast(editId ? 'Изменения сохранены' : 'Книга добавлена');
    location.hash = '#/book/' + bid;
  } },
    pageTitle(book ? 'Изменить книгу' : 'Новая книга', 'textbook'),
    h('div', { class: 'field required' }, h('label', { class: 'label', for: 'book-title' }, 'Название'), title),
    h('div', { class: 'field' }, h('label', { class: 'label', for: 'book-authors' }, 'Авторы'), authors),
    h('div', { class: 'field required' }, h('label', { class: 'label', for: 'book-category' }, 'Дисциплина или раздел'), category,
      h('datalist', { id: 'book-cats' }, list.categories.map(c => h('option', { value: c }))),
      h('div', { class: 'hint' }, 'По этому полю книги собираются в разделы библиотеки.')),
    h('div', { class: 'row' },
      h('div', { class: 'field grow' }, h('label', { class: 'label', for: 'book-year' }, 'Год издания'), year),
      h('div', { class: 'field grow2' }, h('label', { class: 'label', for: 'book-publisher' }, 'Издательство'), publisher)),
    h('div', { class: 'field' }, h('label', { class: 'label', for: 'book-desc' }, 'Описание'), desc),
    h('div', { class: 'field' },
      pinToggle(pinned, 'Закрепить сверху каталога', 'Книга с пометкой «Важно» и её раздел будут первыми в списках.')),
    h('div', { class: 'field' }, h('label', { class: 'label' }, 'Файл книги'),
      fileBox, picker,
      pickFiles,
      h('div', { class: 'hint' }, 'PDF, EPUB или DjVu, до ' + cfg.max_upload_mb + ' МБ. Студенты увидят книгу, когда у неё появится файл или ссылка.')),
    h('div', { class: 'field' }, h('label', { class: 'label', for: 'book-link' }, 'Ссылка на книгу'), link,
      h('div', { class: 'hint' }, 'Если книга лежит во внешней электронной библиотеке (ЭБС) — можно дать ссылку вместо файла или вместе с ним.')),
    h('div', { class: 'field' }, h('label', { class: 'label', for: 'book-source' }, 'Источник и основание размещения'), source,
      h('div', { class: 'hint' }, 'Откуда книга и почему её можно разместить: правообладатель, договор, свободная лицензия, общественное достояние.')),
    slot, submit);
  for (const [name, field] of Object.entries({ title, authors, category, year, publisher, desc, link, source })) {
    field.id = 'book-' + name;
  }
  title.required = category.required = true;
  category.setAttribute('list', 'book-cats');
  return h('div', { class: 'card form-card' }, guardForm(form));
}

function titleFromFileName(name) {
  const base = name.replace(/\.[^.]+$/, '').replace(/[_]+/g, ' ').replace(/\s+/g, ' ').trim();
  return base.slice(0, 200);
}

async function viewBookImport() {
  const list = await api('GET', '/api/books');
  const items = [];
  let running = false;
  const { slot, show: showErr, clear: clearError } = formFeedback();
  const category = h('input', { class: 'input', type: 'text', id: 'import-category', required: true, maxlength: '100', list: 'import-cats', value: pendingCategory, placeholder: 'Например: ОП.01 Основы информационной безопасности' });
  pendingCategory = '';
  const source = h('input', { class: 'input', type: 'text', maxlength: '300', placeholder: 'Например: издательство «Академия», по договору; свободная лицензия' });
  const rows = h('div', { class: 'stack' });
  const summary = h('div', { class: 'hint' });
  const picker = h('input', { type: 'file', hidden: true, multiple: true, accept: cfg.book_extensions.join(',') });
  const pickFiles = h('button', { type: 'button', class: 'btn', onclick: () => picker.click() }, icon('plus'), 'Выбрать файлы');
  const start = h('button', { class: 'btn btn-primary btn-block', type: 'button' }, 'Загрузить');

  function paint() {
    const todo = items.filter(it => !it.done).length;
    fill(rows, items.map(it => {
      it.status = h('div', { class: 'file-size' }, it.done ? 'Готово ✓' : (it.error ? 'Ошибка: ' + it.error : 'Ждёт загрузки'));
      it.bar = h('div', { class: 'bar' });
      if (it.done) it.bar.style.width = '100%';
      return h('div', { class: 'card import-row' },
        h('div', { class: 'row' },
          h('input', { class: 'input grow', type: 'text', maxlength: '200', value: it.title, 'aria-label': 'Название книги', disabled: running || it.done,
            oninput: e => { it.title = e.target.value; } }),
          running || it.done ? null : h('button', { type: 'button', class: 'btn btn-sm btn-icon', 'aria-label': 'Убрать из списка',
            onclick: () => { items.splice(items.indexOf(it), 1); paint(); } }, icon('x'))),
        h('div', { class: 'file-size' }, it.file.name + ' · ' + fmtSize(it.file.size)),
        h('div', { class: 'progress' }, it.bar),
        it.status);
    }));
    start.disabled = running || !todo;
    start.textContent = running ? 'Загружаю…' : (todo ? 'Загрузить: ' + todo : 'Загрузить');
    fill(summary, items.length ? '' : 'Выберите файлы: PDF, EPUB или DjVu. Название каждой книги берётся из имени файла — его можно исправить до загрузки. Остальные сведения (авторов, год, описание) можно добавить позже, открыв книгу и нажав «Изменить».');
  }

  picker.addEventListener('change', () => {
    const skipped = [];
    for (const f of picker.files) {
      const ext = '.' + (f.name.split('.').pop() || '').toLowerCase();
      if (!cfg.book_extensions.includes(ext)) { skipped.push(f.name + ' — тип не поддерживается'); continue; }
      if (f.size > cfg.max_upload_mb * 1048576) { skipped.push(f.name + ' — больше ' + cfg.max_upload_mb + ' МБ'); continue; }
      if (items.some(it => it.file.name === f.name && it.file.size === f.size)) continue;
      items.push({ file: f, title: titleFromFileName(f.name) || f.name, done: false, error: '', bookId: null });
    }
    picker.value = '';
    if (skipped.length) showErr('Не добавлены: ' + skipped.join('; '), pickFiles); else clearError();
    paint();
  });

  start.addEventListener('click', async () => {
    clearError();
    if (!category.value.trim()) return showErr('Укажите дисциплину или раздел', category);
    const missing = items.findIndex(it => !it.done && !it.title.trim());
    if (missing !== -1) return showErr('Введите название книги', rows.children[missing].querySelector('input'));
    running = true;
    paint();
    let ok = 0, failed = 0;
    for (const it of items.filter(x => !x.done)) {
      it.error = '';
      try {
        if (!it.bookId) {
          it.status.textContent = 'Создаю запись…';
          it.bookId = (await api('POST', '/api/books', { title: it.title, category: category.value, source: source.value })).book.id;
        }
        it.status.textContent = 'Загружаю файл…';
        await uploadTo('/api/books/' + it.bookId + '/file', it.file, r => { it.bar.style.width = Math.round(r * 100) + '%'; });
        it.done = true; ok++;
        it.status.textContent = 'Готово ✓';
      } catch (e) {
        if (e && e.status === 401) { running = false; return handleErr(e); }
        it.error = e.message; failed++;
        it.status.textContent = 'Ошибка: ' + e.message;
      }
    }
    running = false;
    paint();
    if (failed) {
      showErr('Загружено: ' + ok + ', не удалось: ' + failed + '. Нажмите «Загрузить», чтобы повторить неудачные. Записи без файла студентам не видны.');
    } else {
      toast('Загружено книг: ' + ok);
      location.hash = '#/library';
    }
  });

  paint();
  return h('div', { class: 'card form-card' }, h('div', { class: 'stack' },
    pageTitle('Загрузить несколько книг', 'folder'),
    h('div', { class: 'field required' }, h('label', { class: 'label', for: 'import-category' }, 'Дисциплина или раздел (одна для всех)'), category,
      h('datalist', { id: 'import-cats' }, list.categories.map(c => h('option', { value: c })))),
    h('div', { class: 'field' }, h('label', { class: 'label' }, 'Источник и основание размещения (одно для всех)'), source,
      h('div', { class: 'hint' }, 'Правообладатель, договор, свободная лицензия. Можно оставить пустым и указать позже.')),
    h('div', { class: 'field' }, picker, pickFiles),
    summary, rows, slot, start));
}

// ------------------------------------------------------------------ избранное, статистика, корзина
async function viewSaved() {
  const [lectureData, bookData] = await Promise.all([
    api('GET', '/api/lectures'), api('GET', '/api/books'),
  ]);
  const lecturesById = new Map(lectureData.lectures.map(l => [l.id, l]));
  const booksById = new Map(bookData.books.map(b => [b.id, b]));
  const resolve = items => items.map(entry => {
    const item = entry.type === 'lecture' ? lecturesById.get(entry.id) : booksById.get(entry.id);
    return item ? { entry, item } : null;
  }).filter(Boolean);
  const favorites = resolve(favoriteItems());
  const recent = resolve(recentItems());

  function section(title, ic, entries, emptyText, clearText, onClear, refreshOnFavorite) {
    return h('section', { class: 'stack saved-section' },
      h('div', { class: 'row between' },
        h('h2', { class: 'h2' }, title),
        entries.length ? h('button', { type: 'button', class: 'btn btn-sm btn-ghost', onclick: () => {
          if (!confirm(clearText)) return;
          onClear();
          render();
        } }, icon('trash'), 'Очистить') : null),
      entries.length
        ? h('div', { class: 'stack card-grid' }, entries.map(({ entry, item }) => entry.type === 'lecture'
          ? lectureCard(item, false, refreshOnFavorite ? () => render() : null)
          : bookCard(item, refreshOnFavorite ? () => render() : null)))
        : h('div', { class: 'card empty' }, h('div', { class: 'ico' }, icon(ic)), emptyText));
  }

  return [
    h('div', { class: 'hero' },
      h('div', { class: 'hero-kicker' }, 'На этом устройстве'),
      pageTitle('Избранное и недавние', 'textbook', 'hero-title'),
      h('div', { class: 'hero-sub' }, 'Список хранится только на этом телефоне или компьютере и не отправляется на сервер.'),
      h('div', { class: 'hero-stat' }, 'В избранном: ' + favorites.length + ' · недавних: ' + recent.length)),
    section('Избранное', 'star', favorites,
      'Нажмите звёздочку на карточке лекции или книги, и материал появится здесь.',
      'Убрать все материалы из избранного на этом устройстве?', clearFavorites, true),
    section('Недавно смотрели', 'clock', recent,
      'Откройте лекцию или книгу, и она появится здесь для быстрого возврата.',
      'Очистить список «Недавно смотрели» на этом устройстве?', clearRecent, false),
  ];
}

async function viewMyStats() {
  const s = await api('GET', '/api/my/stats');
  const stat = (label, value, sub, ic) => h('div', { class: 'stat' },
    h('div', { class: 'k' }, icon(ic), label),
    h('div', { class: 'v' }, String(value)),
    h('div', { class: 's' }, sub));
  const lectureItems = s.lectures.items || [];
  const bookItems = s.books.items || [];
  return [
    h('div', { class: 'hero' },
      h('div', { class: 'hero-kicker' }, 'Мои материалы'),
      pageTitle('Моя статистика', 'chart', 'hero-title'),
      h('div', { class: 'hero-sub' }, 'Только ваши лекции и книги. Скачивания считаются по кнопке «Скачать», а не при обычном открытии файла.')),
    h('div', { class: 'stats-grid' },
      stat('Лекции', s.lectures.total, 'просмотров: ' + s.lectures.views, 'play'),
      stat('Скачивания лекций', s.lectures.downloads, 'файлы ваших лекций', 'download'),
      stat('Книги', s.books.total, 'скачиваний: ' + s.books.downloads, 'book'),
      stat('В корзине', s.trash.total, 'хранятся ' + s.trash.retention_days + ' дней', 'trash')),
    h('section', { class: 'stack' },
      h('h2', { class: 'h2' }, 'Лекции по просмотрам'),
      lectureItems.length ? lectureItems.map(l => h('a', { class: 'card stat-item', href: '#/lecture/' + l.id },
        h('div', { class: 'grow' },
          h('div', { class: 'stat-item-title' }, l.title),
          h('div', { class: 'meta' }, l.subject + ' · ' + fmtDate(l.created_at))),
        h('div', { class: 'badges stat-badges' },
          l.pinned ? h('span', { class: 'badge pinned-badge' }, icon('pin'), 'Важно') : null,
          h('span', { class: 'badge' }, icon('eye'), l.views + ' ' + plural(l.views, 'просмотр', 'просмотра', 'просмотров')),
          h('span', { class: 'badge' }, icon('download'), String(l.downloads)),
          h('span', { class: 'badge' }, icon('file'), String(l.files_count)),
          h('span', { class: 'badge' }, icon('users'), String(l.groups_count)))))
        : h('div', { class: 'card empty' }, h('div', { class: 'ico' }, icon('play')), 'У вас пока нет лекций.')),
    h('section', { class: 'stack' },
      h('h2', { class: 'h2' }, 'Книги по скачиваниям'),
      bookItems.length ? bookItems.map(b => h('a', { class: 'card stat-item', href: '#/book/' + b.id },
        h('div', { class: 'grow' },
          h('div', { class: 'stat-item-title' }, b.title),
          h('div', { class: 'meta' }, b.category + ' · ' + fmtDate(b.created_at))),
        h('div', { class: 'badges stat-badges' },
          b.pinned ? h('span', { class: 'badge pinned-badge' }, icon('pin'), 'Важно') : null,
          h('span', { class: 'badge' }, icon('download'), b.downloads + ' ' + plural(b.downloads, 'скачивание', 'скачивания', 'скачиваний')),
          b.has_file ? h('span', { class: 'badge' }, icon('file'), 'файл') : null,
          b.has_link ? h('span', { class: 'badge' }, icon('external'), 'ссылка') : null,
          !b.has_file && !b.has_link ? h('span', { class: 'badge off' }, 'нет файла') : null)))
        : h('div', { class: 'card empty' }, h('div', { class: 'ico' }, icon('book')), 'У вас пока нет книг.')),
    h('a', { class: 'card link-card', href: '#/trash' },
      h('div', { class: 'link-card-ico' }, icon('trash')),
      h('div', { class: 'grow' },
        h('div', { class: 'link-card-title' }, 'Корзина'),
        h('div', { class: 'meta' }, s.trash.total
          ? 'Материалов в корзине: ' + s.trash.total + '. Их можно восстановить в течение ' + s.trash.retention_days + ' дней.'
          : 'Удалённые лекции и книги будут храниться здесь ' + s.trash.retention_days + ' дней.')),
      icon('next')),
  ];
}

async function viewTrash() {
  const data = await api('GET', '/api/trash');
  const items = data.items || [];
  const retention = data.retention_days || 30;
  return [
    h('div', { class: 'hero' },
      h('div', { class: 'hero-kicker' }, 'Восстановление'),
      pageTitle('Корзина', 'folder', 'hero-title'),
      h('div', { class: 'hero-sub' }, me.role === 'admin'
        ? 'Здесь удалённые лекции и книги всех преподавателей. Восстановить можно в течение ' + retention + ' дней.'
        : 'Здесь только ваши удалённые лекции и книги. Восстановить можно в течение ' + retention + ' дней.'),
      h('div', { class: 'hero-stat' }, items.length
        ? items.length + ' ' + plural(items.length, 'материал', 'материала', 'материалов')
        : 'Пока пусто')),
    items.length ? h('div', { class: 'stack' }, items.map(item => {
      const isLecture = item.type === 'lecture';
      const restoreBtn = h('button', { type: 'button', class: 'btn btn-sm btn-primary' },
        icon('restore'), 'Восстановить');
      const deleteBtn = h('button', { type: 'button', class: 'btn btn-sm btn-danger' },
        icon('trash'), 'Удалить навсегда');
      restoreBtn.addEventListener('click', async () => {
        restoreBtn.disabled = true; deleteBtn.disabled = true;
        try {
          await api('POST', '/api/trash/' + (isLecture ? 'lectures' : 'books') + '/' + item.id + '/restore');
          toast(isLecture ? 'Лекция восстановлена' : 'Книга восстановлена');
          render();
        } catch (e) {
          restoreBtn.disabled = false; deleteBtn.disabled = false;
          handleErr(e);
        }
      });
      deleteBtn.addEventListener('click', async () => {
        if (!confirm('Удалить «' + item.title + '» навсегда вместе с файлами? Восстановить после этого будет нельзя.')) return;
        restoreBtn.disabled = true; deleteBtn.disabled = true;
        try {
          await api('DELETE', '/api/trash/' + (isLecture ? 'lectures' : 'books') + '/' + item.id);
          toast(isLecture ? 'Лекция удалена навсегда' : 'Книга удалена навсегда');
          render();
        } catch (e) {
          restoreBtn.disabled = false; deleteBtn.disabled = false;
          handleErr(e);
        }
      });
      const fileLine = isLecture
        ? (item.files_count ? 'Файлов: ' + item.files_count + ' · ' + fmtSize(item.files_size) : 'Без файлов')
        : (item.file_name ? item.file_name + ' · ' + fmtSize(item.file_size || 0) : 'Без файла');
      return h('div', { class: 'card trash-item' },
        h('div', { class: 'item-ico' }, icon(isLecture ? 'play' : 'book')),
        h('div', { class: 'grow' },
          h('div', { class: 'row wrap' },
            h('span', { class: 'tag' }, isLecture ? 'Лекция' : 'Книга'),
            h('span', { class: 'pill warn' }, 'осталось ' + item.days_left + ' ' +
              plural(item.days_left, 'день', 'дня', 'дней'))),
          h('h3', { class: 'trash-title' }, item.title),
          h('div', { class: 'meta' }, item.subtitle),
          h('div', { class: 'meta' }, fileLine),
          me.role === 'admin' && item.owner_name
            ? h('div', { class: 'meta' }, 'Владелец: ' + item.owner_name) : null,
          h('div', { class: 'meta' }, 'Удалено ' + fmtDateTime(item.deleted_at) +
            (item.deleted_by_name ? ' · ' + item.deleted_by_name : '') +
            ' · восстановить можно до ' + fmtDate(item.restore_until))),
        h('div', { class: 'trash-actions' }, restoreBtn, deleteBtn));
    })) : h('div', { class: 'card empty' },
      h('div', { class: 'ico' }, icon('trash')),
      h('div', { class: 'big' }, 'Корзина пуста'),
      'Удалённые лекции и книги появятся здесь и будут храниться ' + retention + ' дней.'),
  ];
}

function readingSettingsCard() {
  const sizeButtons = new Map();
  function paint() {
    sizeButtons.forEach((btn, value) => {
      const active = readingTextSize === value;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-pressed', String(active));
    });
  }
  const themeSeg = h('div', { class: 'seg settings-seg', role: 'group', 'aria-label': 'Тема оформления' },
    [['dark', 'moon', 'Тёмная'], ['light', 'sun', 'Светлая'], ['system', 'phone', 'Как в системе']]
      .map(([value, ic, label]) => {
        const active = readingTheme === value;
        return h('button', { type: 'button', 'data-theme-value': value, 'aria-pressed': String(active),
          class: active ? 'active' : '', onclick: () => chooseTheme(value) }, icon(ic), label);
      }));
  const sizeSeg = h('div', { class: 'seg settings-seg', role: 'group', 'aria-label': 'Размер текста' },
    [['normal', 'Обычный'], ['large', 'Крупный'], ['xlarge', 'Очень крупный']]
      .map(([value, label]) => {
        const btn = h('button', { type: 'button', 'aria-pressed': 'false', onclick: () => {
          readingTextSize = value;
          storageSet(TEXT_SIZE_KEY, value);
          applyReadingSettings();
          paint();
        } }, label);
        sizeButtons.set(value, btn);
        return btn;
      }));
  const card = h('div', { class: 'card stack reading-settings' },
    h('h2', { class: 'h2' }, 'Настройки чтения'),
    h('div', { class: 'field' }, h('label', { class: 'label' }, 'Тема'), themeSeg),
    h('div', { class: 'field' }, h('label', { class: 'label' }, 'Размер текста'), sizeSeg),
    h('p', { class: 'reading-preview desc' }, 'Так будет выглядеть описание лекции или книги. Выберите размер, с которым удобно читать с телефона.'),
    h('div', { class: 'hint' }, 'Настройки хранятся только на этом устройстве и применяются сразу.'));
  paint();
  return card;
}

// ------------------------------------------------------------------ профиль
function kv(ic, k, v) {
  return h('div', { class: 'kv' }, h('div', { class: 'ico' }, icon(ic)), h('div', null, h('div', { class: 'k' }, k), h('div', { class: 'v' }, v)));
}

async function viewProfile() {
  const nodes = [];
  let staffStats = null;
  if (isStaff()) {
    try { staffStats = await api('GET', '/api/my/stats'); }
    catch (e) { if (e && e.status === 401) throw e; }
  }
  const student = me.role === 'student';
  const identity = h('div', { class: 'profile-hero' },
    h('div', { class: 'avatar', 'aria-hidden': 'true' }, student ? plate('compass') : initials(me.user.full_name)),
    h('div', { class: 'grow' },
      h('h1', { class: 'h1' }, student ? 'Студент' : me.user.full_name),
      h('div', { class: 'meta' }, student ? 'Вход по коду группы'
        : me.role === 'admin' ? 'Администратор · ' + me.user.login : 'Преподаватель · вход по личному ключу')));
  nodes.push(h('section', { class: 'card profile-overview' }, identity,
    student && cfg.org ? h('div', { class: 'profile-org' }, icon('school'), cfg.org) : null));

  const savedCard = h('a', { class: 'card link-card', href: '#/saved' },
    h('div', { class: 'link-card-ico' }, icon('star')),
    h('div', { class: 'grow' },
      h('div', { class: 'link-card-title' }, 'Избранное и недавние'),
      h('div', { class: 'meta' }, 'В избранном: ' + favoriteItems().length +
        ' · недавних: ' + recentItems().length + '. Хранится только на этом устройстве.')),
    icon('next'));
  const staffCard = isStaff() ? h('div', { class: 'card stack' },
    h('h2', { class: 'h2' }, 'Мои материалы'),
    staffStats ? h('div', { class: 'profile-stats' },
      [['Лекций', staffStats.lectures.total], ['Просмотров', staffStats.lectures.views],
       ['Скачиваний', staffStats.lectures.downloads + staffStats.books.downloads],
       ['Книг', staffStats.books.total]].map(([label, value]) => h('div', { class: 'profile-stat' },
        h('div', { class: 'v' }, String(value)), h('div', { class: 'k' }, label))))
      : h('div', { class: 'hint' }, 'Статистика ваших лекций и книг, а также корзина удалённых материалов.'),
    h('div', { class: 'row wrap' },
      h('a', { class: 'btn btn-sm btn-primary', href: '#/my-stats' }, icon('chart'), 'Моя статистика'),
      h('a', { class: 'btn btn-sm', href: '#/trash' }, icon('trash'),
        'Корзина' + (staffStats && staffStats.trash.total ? ' · ' + staffStats.trash.total : '')))) : null;
  nodes.push(savedCard, staffCard, readingSettingsCard());

  if (me.role === 'admin') {
    const err = h('div', { class: 'error', hidden: true });
    const oldPw = h('input', { class: 'input', type: 'password', autocomplete: 'current-password' });
    const n1 = h('input', { class: 'input', type: 'password', autocomplete: 'new-password' });
    const n2 = h('input', { class: 'input', type: 'password', autocomplete: 'new-password' });
    const btn = h('button', { class: 'btn btn-block', type: 'submit' }, 'Сменить пароль');
    nodes.push(h('form', { class: 'card stack form-card', onsubmit: async ev => {
      ev.preventDefault();
      err.hidden = true;
      if (n1.value !== n2.value) { err.textContent = 'Новые пароли не совпадают'; err.hidden = false; return; }
      btn.disabled = true;
      try {
        await api('POST', '/api/password', { old: oldPw.value, new: n1.value });
        oldPw.value = ''; n1.value = ''; n2.value = '';
        toast('Пароль изменён');
      } catch (e) { err.textContent = e.message; err.hidden = false; }
      btn.disabled = false;
    } },
      h('h2', { class: 'h2' }, 'Смена пароля'),
      h('div', { class: 'field' }, h('label', { class: 'label' }, 'Текущий пароль'), oldPw),
      h('div', { class: 'field' }, h('label', { class: 'label' }, 'Новый пароль (от 8 символов)'), n1),
      h('div', { class: 'field' }, h('label', { class: 'label' }, 'Повторите новый пароль'), n2),
      err, btn));
  }
  if (inApp) nodes.push(h('div', { class: 'card' }, kv('phone', 'Приложение', 'версия ' + appVersion)));
  nodes.push(appPromo(), updateNotice());
  nodes.push(h('button', { class: 'btn btn-block btn-ghost logout-btn', onclick: doLogout }, icon('logout'), 'Выйти'));
  return nodes.filter(Boolean);
}

// ------------------------------------------------------------------ админка
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast('Скопировано'); } catch (e) { toast(text); }
}

async function viewAdmin() {
  let tab = 'groups';
  let showInactive = false;   // в списке преподавателей по умолчанию только активные
  let auditAction = '';       // фильтры журнала сохраняем при перерисовке админки
  let auditActor = '';
  const validStatsDays = [7, 14, 30];
  const statsLoginDaysKey = 'stats-login-days';
  const statsAddedDaysKey = 'stats-added-days';
  let statsLoginDays = Number(storageGet(statsLoginDaysKey));
  if (!validStatsDays.includes(statsLoginDays)) statsLoginDays = 7;
  let statsAddedDays = Number(storageGet(statsAddedDaysKey));
  if (!validStatsDays.includes(statsAddedDays)) statsAddedDays = 7;
  const body = h('div', { class: 'stack' });
  const seg = h('div', { class: 'seg admin-seg' });
  const head = h('div', { class: 'hero admin-hero' },
    pageTitle('Управление порталом', 'group', 'hero-title'));

  function paintSeg() {
    const sign = { groups: 'group', users: 'pen', audit: 'folder', stats: 'chart' }[tab];
    head.querySelector('.plate').replaceWith(plate(sign));
    seg.replaceChildren(
      h('button', { class: tab === 'groups' ? 'active' : '', 'aria-pressed': String(tab === 'groups'), onclick: () => { tab = 'groups'; paint(); } }, icon('users'), 'Группы'),
      h('button', { class: tab === 'users' ? 'active' : '', 'aria-pressed': String(tab === 'users'), onclick: () => { tab = 'users'; paint(); } }, icon('school'), 'Преподаватели'),
      h('button', { class: tab === 'audit' ? 'active' : '', 'aria-pressed': String(tab === 'audit'), onclick: () => { tab = 'audit'; paint(); } }, icon('list'), 'Журнал'),
      h('button', { class: tab === 'stats' ? 'active' : '', 'aria-pressed': String(tab === 'stats'), onclick: () => { tab = 'stats'; paint(); } }, icon('chart'), 'Статистика'));
  }

  let paintSeq = 0;   // ответ устаревшей вкладки не должен перерисовать текущую
  async function paint() {
    paintSeg();
    const seq = ++paintSeq;
    body.replaceChildren(h('div', { class: 'loading' }, 'Загрузка…'));
    try {
      const nodes = tab === 'groups' ? await groupsPanel()
        : tab === 'users' ? await usersPanel()
        : tab === 'audit' ? await auditPanel()
        : await statsPanel();
      if (seq === paintSeq) body.replaceChildren(...nodes);
    } catch (e) {
      if (seq !== paintSeq) return;
      if (e && e.status === 401) return handleErr(e);
      body.replaceChildren(h('div', { class: 'card stack' },
        h('div', { class: 'error' }, (e && e.message) || 'Не удалось загрузить данные'),
        h('button', { class: 'btn', onclick: paint }, icon('refresh'), 'Повторить')));
    }
  }

  async function groupsPanel() {
    const { groups } = await api('GET', '/api/groups');
    const name = h('input', { class: 'input', type: 'text', maxlength: '30', placeholder: 'Название, например 383 ИБ', 'aria-label': 'Название группы' });
    const add = h('form', { class: 'row', onsubmit: async ev => {
      ev.preventDefault();
      if (!name.value.trim()) return;
      if (ev.submitter) ev.submitter.disabled = true;
      try { await api('POST', '/api/admin/groups', { name: name.value }); toast('Группа создана'); paint(); }
      catch (e) { if (ev.submitter) ev.submitter.disabled = false; handleErr(e); }
    } }, name, h('button', { class: 'btn btn-primary', type: 'submit', 'aria-label': 'Создать группу' }, icon('plus')));
    const list = h('div', { class: 'card' }, groups.length ? groups.map(g => h('div', { class: 'item admin-group' },
      h('div', { class: 'item-ico' }, icon('users')),
      h('div', { class: 'grow' },
        h('div', { class: 't' }, g.name),
        h('div', { class: 'meta' }, g.lectures + ' ' + plural(g.lectures, 'лекция', 'лекции', 'лекций'))),
      h('button', { class: 'code-chip', title: 'Нажмите, чтобы скопировать', onclick: () => copyText(g.code) }, fmtCode(g.code)),
      h('div', { class: 'actions' },
        h('button', { class: 'btn btn-sm btn-icon', 'aria-label': 'Новый код', title: 'Новый код', onclick: async () => {
          if (!confirm('Выдать новый код группе ' + g.name + '? Студенты с прежним кодом будут выведены из системы.')) return;
          try { await api('POST', '/api/admin/groups/' + g.id + '/code'); toast('Код обновлён'); paint(); } catch (e) { handleErr(e); }
        } }, icon('refresh')),
        h('button', { class: 'btn btn-sm btn-icon btn-danger', 'aria-label': 'Удалить группу', onclick: async () => {
          if (!confirm('Удалить группу ' + g.name + '? Лекции останутся, но перестанут быть доступны этой группе.')) return;
          try { await api('DELETE', '/api/admin/groups/' + g.id); toast('Группа удалена'); paint(); } catch (e) { handleErr(e); }
        } }, icon('trash')))))
      : h('div', { class: 'empty' },
          h('div', { class: 'ico' }, icon('users')),
          h('div', { class: 'big' }, 'Групп пока нет'),
          'Создайте первую выше.'));
    return [seg, h('div', { class: 'card stack' }, h('h2', { class: 'h2' }, 'Новая группа'), add,
      h('div', { class: 'hint' }, 'Код группы (6 цифр) выдаётся автоматически — его студенты вводят для входа.')), list];
  }

  async function usersPanel() {
    const { users } = await api('GET', '/api/admin/users');
    const fio = h('input', { class: 'input', type: 'text', maxlength: '100', placeholder: 'Например: Иванова А.П.', 'aria-label': 'ФИО преподавателя' });
    const form = h('form', { class: 'card stack', onsubmit: async ev => {
      ev.preventDefault();
      if (!fio.value.trim()) return;
      if (ev.submitter) ev.submitter.disabled = true;
      try {
        const r = await api('POST', '/api/admin/users', { full_name: fio.value });
        toast('Добавлен. Личный ключ: ' + r.user.key);
        paint();
      } catch (e) { if (ev.submitter) ev.submitter.disabled = false; handleErr(e); }
    } },
      h('h2', { class: 'h2' }, 'Новый преподаватель'),
      h('div', { class: 'row' }, fio, h('button', { class: 'btn btn-primary', type: 'submit', 'aria-label': 'Добавить преподавателя' }, icon('plus'))),
      h('div', { class: 'hint' }, 'Личный ключ создаётся автоматически и всегда виден здесь. ФИО пишите так же, как в расписании (например, Гайко Ю.М.) — тогда лекции потом привяжутся к парам.'));
    const visible = users.filter(u => showInactive || u.active);
    const hidden = users.length - visible.length;
    const filter = h('div', { class: 'card row between wrap' },
      h('div', { class: 'hint' }, showInactive
        ? 'Показаны все преподаватели, включая отключённых.'
        : 'Отключённые скрыты. Их можно показать и включить обратно.'),
      h('button', { class: 'btn btn-sm', onclick: () => { showInactive = !showInactive; paint(); } },
        showInactive ? 'Скрыть отключённых' : 'Показать отключённых' + (hidden ? ' (' + hidden + ')' : '')));
    const list = h('div', { class: 'card' }, visible.length ? visible.map(u => h('div', { class: 'item admin-user' },
      h('div', { class: 'avatar sm' }, initials(u.full_name)),
      h('div', { class: 'grow' },
        h('div', { class: 't' }, u.full_name),
        h('div', { class: 'row wrap' },
          h('button', { class: 'code-chip', title: 'Нажмите, чтобы скопировать', onclick: () => copyText(u.key) }, u.key),
          !u.active ? h('span', { class: 'pill warn' }, 'отключён') : null),
        h('div', { class: 'meta' }, u.lectures + ' ' + plural(u.lectures, 'лекция', 'лекции', 'лекций')
          + ' · ' + (u.books || 0) + ' ' + plural(u.books || 0, 'книга', 'книги', 'книг')
          + (u.trash ? ' · в корзине: ' + u.trash : ''))),
      h('div', { class: 'actions' },
        h('button', { class: 'btn btn-sm btn-icon', 'aria-label': 'Новый ключ', title: 'Новый ключ', onclick: async () => {
          if (!confirm('Выдать новый ключ для ' + u.full_name + '? Старый перестанет работать, преподаватель будет выведен из системы.')) return;
          try { await api('POST', '/api/admin/users/' + u.id + '/key'); toast('Ключ обновлён'); paint(); } catch (e) { handleErr(e); }
        } }, icon('refresh')),
        h('button', { class: 'btn btn-sm btn-icon btn-danger', 'aria-label': 'Удалить преподавателя', title: 'Удалить', onclick: async () => {
          if (!confirm('Удалить преподавателя ' + u.full_name + '? Это необратимо. Если у него есть лекции или книги, удаление не пройдёт.')) return;
          try { await api('DELETE', '/api/admin/users/' + u.id); toast('Преподаватель удалён'); paint(); } catch (e) { handleErr(e); }
        } }, icon('trash')),
        h('button', { class: 'btn btn-sm' + (u.active ? ' btn-danger' : ''), onclick: async ev => {
          if (u.active && !confirm('Отключить ' + u.full_name + '? Преподаватель сразу выйдет из системы. Его лекции и книги останутся.')) return;
          const btn = ev.currentTarget;
          btn.disabled = true;
          try { await api('PUT', '/api/admin/users/' + u.id, { active: !u.active }); paint(); }
          catch (e) { btn.disabled = false; handleErr(e); }
        } }, u.active ? 'Отключить' : 'Включить'))))
      : h('div', { class: 'empty' },
          h('div', { class: 'ico' }, icon('school')),
          h('div', { class: 'big' }, showInactive ? 'Преподавателей пока нет' : 'Активных преподавателей нет'),
          showInactive ? 'Добавьте первого выше.' : 'Отключённые скрыты — нажмите «Показать отключённых».'));
    return [seg, form, filter, list];
  }

  async function auditPanel() {
    const labels = {
      'student.login': 'Вход студента', 'teacher.login': 'Вход преподавателя',
      'teacher.login_failed': 'Неудачный вход по ключу', 'admin.login': 'Вход администратора',
      'admin.login_failed': 'Неудачный вход в админку', 'admin.password_changed': 'Смена пароля администратора',
      'admin.password_reset': 'Сброс пароля администратора', 'group.created': 'Создана группа',
      'group.code_regenerated': 'Новый код группы', 'group.deleted': 'Удалена группа',
      'teacher.created': 'Добавлен преподаватель', 'teacher.key_regenerated': 'Новый ключ преподавателя',
      'teacher.enabled': 'Преподаватель включён', 'teacher.disabled': 'Преподаватель отключён',
      'teacher.deleted': 'Удалён преподаватель', 'lecture.created': 'Создана лекция',
      'lecture.updated': 'Изменена лекция', 'lecture.deleted': 'Лекция удалена в корзину',
      'lecture.restored': 'Лекция восстановлена из корзины', 'lecture.purged': 'Лекция окончательно удалена',
      'lecture.file_added': 'Добавлен файл лекции', 'lecture.file_deleted': 'Удалён файл лекции',
      'book.created': 'Добавлена книга', 'book.updated': 'Изменена книга', 'book.deleted': 'Книга удалена в корзину',
      'book.restored': 'Книга восстановлена из корзины', 'book.purged': 'Книга окончательно удалена',
      'book.file_added': 'Добавлен файл книги', 'book.file_replaced': 'Заменён файл книги',
      'book.file_deleted': 'Удалён файл книги', 'import.completed': 'Импорт данных', 'books.imported': 'Импорт книг',
    };
    const params = new URLSearchParams({ limit: '200' });
    if (auditAction) params.set('action', auditAction);
    if (auditActor) params.set('actor', auditActor);
    const data = await api('GET', '/api/admin/audit?' + params.toString());
    const entries = data.entries || [];
    const total = typeof data.total === 'number' ? data.total : entries.length;
    const actorRole = r => r === 'admin' ? 'администратор' : r === 'teacher' ? 'преподаватель' : r === 'student' ? 'студент' : 'система';
    const actionSelect = h('select', {
      class: 'select', 'aria-label': 'Фильтр по действию',
      onchange: e => { auditAction = e.target.value; paint(); },
    }, h('option', { value: '', selected: !auditAction }, 'Все действия'),
      (data.actions || []).map(action => h('option', { value: action, selected: action === auditAction }, labels[action] || action)));
    const actorInput = h('input', {
      class: 'input', type: 'search', value: auditActor, placeholder: 'Имя, логин или группа',
      'aria-label': 'Фильтр по пользователю',
      onkeydown: e => { if (e.key === 'Enter') { e.preventDefault(); auditActor = actorInput.value.trim(); paint(); } },
    });
    const exportParams = new URLSearchParams({ limit: '10000' });
    if (auditAction) exportParams.set('action', auditAction);
    if (auditActor) exportParams.set('actor', auditActor);
    const hasFilters = !!(auditAction || auditActor);
    const list = h('div', { class: 'card' }, entries.length ? entries.map(e => h('div', { class: 'item' },
      h('div', { class: 'grow' },
        h('div', { class: 't' }, e.details),
        h('div', { class: 'meta' }, (labels[e.action] || e.action) + ' · ' + (e.actor.name || '—') + ' · ' + actorRole(e.actor.role) + ' · ' + fmtDateTime(e.created_at)))))
      : h('div', { class: 'empty' }, hasFilters
        ? 'По этим фильтрам записей нет. Попробуйте другое действие или пользователя.'
        : 'Записей пока нет. Здесь появятся входы в админку и по ключам, выпуск ключей и кодов, удаление лекций и книг и другие действия.'));
    return [seg, h('div', { class: 'card stack' }, h('h2', { class: 'h2' }, 'Журнал действий'),
      h('div', { class: 'hint' }, 'Показано записей: ' + entries.length + ' из ' + total + ', новые сверху. Сами ключи, коды групп и пароли в журнал не записываются — только факт действия.'),
      h('div', { class: 'audit-filters' },
        h('div', { class: 'field' }, h('label', { class: 'label' }, 'Действие'), actionSelect),
        h('div', { class: 'field' }, h('label', { class: 'label' }, 'Пользователь'), actorInput)),
      h('div', { class: 'row wrap' },
        h('button', { class: 'btn btn-sm btn-primary', type: 'button', onclick: () => { auditActor = actorInput.value.trim(); paint(); } }, 'Применить фильтр'),
        hasFilters ? h('button', { class: 'btn btn-sm', type: 'button', onclick: () => { auditAction = ''; auditActor = ''; paint(); } }, 'Сбросить') : null,
        h('a', { class: 'btn btn-sm', href: '/api/admin/audit.csv?' + exportParams.toString() }, icon('download'), 'Экспорт CSV'))), list];
  }

  async function statsPanel() {
    const s = await api('GET', '/api/admin/stats');
    const loginData = s.logins || {};
    const loginPeriods = loginData.periods || { '7': loginData.week || {} };
    const addedPeriods = (s.added && s.added.periods) || {
      '7': {
        lectures: s.lectures.new_7d,
        books: s.books.new_7d,
        groups: s.new_7d.groups,
        teachers: s.new_7d.teachers,
      },
    };
    const totalCounts = loginData.total || {};
    const allTotal = ['admin', 'teacher', 'student']
      .reduce((sum, r) => sum + (Number(totalCounts[r]) || 0), 0);
    let loginDays = loginPeriods[String(statsLoginDays)] ? statsLoginDays : 7;
    let addedDays = addedPeriods[String(statsAddedDays)] ? statsAddedDays : 7;
    const roleName = r => r === 'admin' ? 'Администраторы' : r === 'teacher' ? 'Преподаватели' : 'Студенты';
    const roleOne = r => r === 'admin' ? 'администратор' : r === 'teacher' ? 'преподаватель' : r === 'student' ? 'студент' : 'система';

    const stat = (label, value, sub, ico) => h('div', { class: 'stat' },
      h('div', { class: 'k' }, icon(ico), label),
      h('div', { class: 'v' }, String(value)),
      h('div', { class: 's' }, sub));
    const row = (label, value) => h('div', { class: 'stat-row' }, h('span', {}, label), h('b', {}, String(value)));

    const loginTitle = h('h2', { class: 'h2' }, '');
    const loginTotalValue = h('b', {}, '');
    const loginRoleValues = {};
    const loginRoleBars = {};
    function periodSwitch(className, label, available, selected, onSelect) {
      const buttons = validStatsDays.map(days => h('button', {
        type: 'button',
        class: days === selected ? 'active' : '',
        'aria-pressed': String(days === selected),
        disabled: !available[String(days)],
        onclick: () => onSelect(days),
      }, days + ' дней'));
      const node = h('div', { class: 'seg stats-period ' + className, role: 'group', 'aria-label': label }, buttons);
      function update(selectedDays) {
        buttons.forEach((button, i) => {
          const active = validStatsDays[i] === selectedDays;
          button.classList.toggle('active', active);
          button.setAttribute('aria-pressed', String(active));
        });
      }
      return { node, update };
    }

    const loginPeriodSwitch = periodSwitch('login-period', 'Период входов', loginPeriods, loginDays, days => {
      loginDays = days;
      statsLoginDays = days;
      storageSet(statsLoginDaysKey, String(days));
      paintLoginPeriod();
    });

    function paintLoginPeriod() {
      const counts = loginPeriods[String(loginDays)] || {};
      const values = ['admin', 'teacher', 'student'].map(r => Number(counts[r]) || 0);
      const total = values.reduce((sum, value) => sum + value, 0);
      const title = 'Входы за ' + loginDays + ' дней';
      loginTitle.textContent = title;
      loginTotalValue.textContent = String(total);
      ['admin', 'teacher', 'student'].forEach((r, i) => {
        loginRoleValues[r].textContent = String(values[i]);
        loginRoleBars[r].style.width = (total ? Math.round(values[i] * 100 / total) : 0) + '%';
      });
      loginPeriodSwitch.update(loginDays);
    }

    const cards = h('div', { class: 'stats-grid admin-stats' },
      stat('Группы', s.groups, 'всего', 'users'),
      stat('Преподаватели', s.teachers.active, 'из ' + s.teachers.total + ' активны', 'school'),
      stat('Лекции', s.lectures.total, 'просмотров: ' + s.lectures.views, 'play'),
      stat('Книги', s.books.total, 'в каталоге', 'book'),
      stat('Файлы', s.files.total, fmtSize(s.files.bytes), 'file'),
      stat('Скачивания', s.downloads ? s.downloads.total : 0,
        'файлы лекций: ' + (s.downloads ? s.downloads.lecture_files : 0) + ' · книги: ' + (s.downloads ? s.downloads.books : 0), 'download'));

    const loginCard = h('div', { class: 'card stack stats-login-card' },
      h('div', { class: 'row between login-total' }, loginTitle, loginTotalValue),
      loginPeriodSwitch.node,
      ...['admin', 'teacher', 'student'].map(r => {
        const value = h('b', {}, '');
        const bar = h('i', { class: 'stats-period-bar-fill', 'aria-hidden': 'true' });
        loginRoleValues[r] = value;
        loginRoleBars[r] = bar;
        return h('div', { class: 'stats-period-row' },
          h('span', {}, roleName(r)), value,
          h('div', { class: 'stats-period-bar', 'aria-hidden': 'true' }, bar));
      }),
      row('Входов за всё время', allTotal),
      h('div', { class: 'hint' }, 'Всего записей в журнале: ' + s.audit + '. Ключи, коды и пароли не записываются.'));
    paintLoginPeriod();

    const addedCategories = [
      ['lectures', 'Лекции'],
      ['books', 'Книги'],
      ['groups', 'Группы'],
      ['teachers', 'Преподаватели'],
    ];
    const addedTitle = h('h2', { class: 'h2' }, '');
    const addedTotalValue = h('b', {}, '');
    const addedValues = {};
    const addedBars = {};
    const addedPeriodSwitch = periodSwitch('added-period', 'Период добавленного', addedPeriods, addedDays, days => {
      addedDays = days;
      statsAddedDays = days;
      storageSet(statsAddedDaysKey, String(days));
      paintAddedPeriod();
    });

    function paintAddedPeriod() {
      const counts = addedPeriods[String(addedDays)] || {};
      const values = addedCategories.map(([key]) => Number(counts[key]) || 0);
      const total = values.reduce((sum, value) => sum + value, 0);
      addedTitle.textContent = 'Добавлено за ' + addedDays + ' дней';
      addedTotalValue.textContent = String(total);
      addedCategories.forEach(([key], i) => {
        addedValues[key].textContent = String(values[i]);
        addedBars[key].style.width = (total ? Math.round(values[i] * 100 / total) : 0) + '%';
      });
      addedPeriodSwitch.update(addedDays);
    }

    const newCard = h('div', { class: 'card stack stats-added-card' },
      addedTitle,
      addedPeriodSwitch.node,
      ...addedCategories.map(([key, label]) => {
        const value = h('b', {}, '');
        const bar = h('i', { class: 'stats-period-bar-fill', 'aria-hidden': 'true' });
        addedValues[key] = value;
        addedBars[key] = bar;
        return h('div', { class: 'stats-period-row' },
          h('span', {}, label), value,
          h('div', { class: 'stats-period-bar', 'aria-hidden': 'true' }, bar));
      }),
      h('div', { class: 'stat-row stats-period-total' }, h('span', {}, 'Всего'), addedTotalValue),
      h('div', { class: 'hint' }, 'Считаются записи, созданные за выбранный период.'));
    paintAddedPeriod();

    const topCard = h('div', { class: 'card stack stats-popular' },
      h('h2', { class: 'h2' }, 'Популярные лекции'),
      s.top_lectures.length ? s.top_lectures.map(l => h('div', { class: 'item' },
        h('div', { class: 'grow' },
          h('div', { class: 't' }, l.title),
          h('div', { class: 'meta' }, l.subject)),
        h('span', { class: 'pill' }, l.views + ' ' + plural(l.views, 'просмотр', 'просмотра', 'просмотров'))))
        : h('div', { class: 'empty' }, 'Пока нет лекций.'));

    const subjectCard = h('div', { class: 'card stack' },
      h('h2', { class: 'h2' }, 'Предметы'),
      h('div', { class: 'hint' }, 'Лекции · просмотры'),
      s.top_subjects.length ? s.top_subjects.map(x => h('div', { class: 'stat-row' },
        h('span', {}, x.subject), h('b', {}, x.lectures + ' · ' + x.views)))
        : h('div', { class: 'empty' }, 'Пока нет данных.'));

    const recentCard = h('div', { class: 'card stack' },
      h('h2', { class: 'h2' }, 'Последние входы'),
      s.recent_logins.length ? s.recent_logins.map(e => h('div', { class: 'item' },
        h('div', { class: 'grow' },
          h('div', { class: 't' }, e.actor_name || '—'),
          h('div', { class: 'meta' }, roleOne(e.actor_role) + ' · ' + fmtDateTime(e.created_at)))))
        : h('div', { class: 'empty' }, 'Входов пока не было.'));

    return [seg, cards, h('div', { class: 'stats-two' }, loginCard, newCard), topCard, subjectCard, recentCard];
  }

  paint();
  return h('div', { class: 'stack' }, head, body);
}

// Запоминаем положение списка только при переходе из него в материал.
if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
$app.addEventListener('click', e => {
  const link = e.target.closest('a[href^="#/"]');
  if (!link || e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey ||
      formDirty || link.hash === location.hash || link.target) return;
  if ($app.querySelector('.catalog-tools')) {
    const panel = $app.querySelector('.filter-panel');
    const catalog = { top: scrollY, expanded: !!(panel && !panel.hidden) };
    history.replaceState({ ...history.state, catalog }, '');
  }
  e.preventDefault();
  history.pushState({ portalBack: true }, '', link.hash);
  currentHash = link.hash;
  render();
});

// ------------------------------------------------------------------ старт
window.addEventListener('hashchange', () => {
  if (!me) { currentHash = location.hash || '#/'; return; }
  if (formDirty && !confirm('Выйти без сохранения? Введённые данные будут потеряны.')) {
    history.replaceState(null, '', currentHash);   // адрес возвращаем, форму на экране не трогаем
    return;
  }
  formDirty = false;
  currentHash = location.hash || '#/';
  render();
});
window.addEventListener('beforeunload', e => {
  if (formDirty) { e.preventDefault(); e.returnValue = ''; }   // закрытие вкладки или оболочки
});

// Длинные формы (лекция, книга) защищаем от случайного ухода: черновиков сервер не хранит.
function guardForm(form) {
  formDirty = false;
  const mark = () => { formDirty = true; };
  form.addEventListener('input', mark);
  form.addEventListener('change', mark);
  return form;
}

// ------------------------------------------------------------------ синхронизация и сеть
function setNet(online) { $net.hidden = online; }

// Раз в cfg.sync_interval секунд спрашиваем у сервера «отпечаток» списка и обновляем его, только если он изменился.
// Так лекция, добавленная с другого устройства (сайт, приложение), появляется сама, без перезагрузки.
function startSync() {
  let busy = false;
  let appCheckedAt = Date.now();
  // Приложение может быть открыто днями: раз в десяток проверок списка узнаём, не легла ли на сервер новая версия
  async function checkApp() {
    if (!inApp || Date.now() - appCheckedAt < Math.max(2, cfg.sync_interval || 30) * 10000) return;
    appCheckedAt = Date.now();
    try {
      const res = await fetch('/api/app');
      const a = res.ok ? await res.json() : null;
      if (!a || !a.android) return;
      const had = !!updateNotice();
      appCfg = a;
      if (!had && updateNotice()) {
        if (listReload && listReload.refreshNotice) listReload.refreshNotice();
        toast('Доступна новая версия приложения');
      }
    } catch (e) { /* нет связи — проверим в следующий раз */ }
  }
  async function tick() {
    if (document.hidden || !navigator.onLine) return;
    checkApp();
    if (busy || !me || me.must_change || !listReload) return;
    busy = true;
    try {
      const s = await api('GET', listReload.stateUrl || '/api/lectures/state');
      if (s.token !== syncToken && listReload) await listReload();
    } catch (e) {
      if (e && e.status === 401) { me = null; showLogin('Сессия закончилась — войдите снова'); }
      // остальное (нет связи, сбой сервера) пропускаем: повторим в следующий раз
    }
    busy = false;
  }
  setInterval(tick, Math.max(2, cfg.sync_interval || 30) * 1000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) tick(); });
  window.addEventListener('online', () => { setNet(true); if (offlineScreen) location.reload(); else tick(); });
  window.addEventListener('offline', () => setNet(false));
  setNet(navigator.onLine);
}

function registerWorker() {
  if (!('serviceWorker' in navigator)) return;
  const go = () => {
    navigator.serviceWorker.register('/sw.js').catch(() => { /* без https или в приватном режиме — работаем без офлайн-оболочки */ });
  };
  // к моменту вызова страница обычно уже загружена, и событие load не придёт
  if (document.readyState === 'complete') go(); else window.addEventListener('load', go);
}

(async function boot() {
  const getJson = async url => { try { return await (await fetch(url)).json(); } catch (e) { return null; } };
  const [c, a, m] = await Promise.all([
    getJson('/api/config'),
    getJson('/api/app'),
    api('GET', '/api/me').catch(e => (e.status === 0 ? 'offline' : null)),
  ]);
  if (c) cfg = Object.assign(cfg, c);
  if (a && a.android) appCfg = a;
  startSync();
  registerWorker();
  if (m === 'offline') return showOffline();
  me = m;
  render();
})();
})();
