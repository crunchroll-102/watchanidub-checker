// ================================================================
//  Watchanidubs - lib.js (sab scripts ka common code)
//  - ntfy bhejna (topic sirf GitHub Secret se, code mein koi naam nahi)
//  - NTFY_CACHE=no : message ntfy server par save nahi hota,
//    is liye app se delete karo to wapas nahi aata
//  - Episode alerts ka engine: 1 din pehle, 1 ghanta pehle, release par
//  - Roz ek dafa: is hafte launch hone wali anime
// ================================================================
const ENV = process.env;

function int(v, d) { const n = parseInt(v, 10); return Number.isFinite(n) ? n : d; }

const MIN = 60e3, HOUR = 3600e3, DAY = 86400e3, TZ = 5 * HOUR;
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const WD = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const pkDay = (ms) => new Date(ms + TZ).toISOString().slice(0, 10);
const pkHour = (ms = Date.now()) => new Date(ms + TZ).getUTCHours();
const pkDate = (ms) => { const d = new Date(ms + TZ); return `${WD[d.getUTCDay()]} ${d.getUTCDate()} ${MON[d.getUTCMonth()]}`; };
function pkClock(ms) {
  const d = new Date(ms + TZ), h = d.getUTCHours();
  return `${((h + 11) % 12) + 1}:${String(d.getUTCMinutes()).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}`;
}
const whenWord = (at, now) => pkDay(at) === pkDay(now) ? 'Today' : pkDay(at) === pkDay(now + DAY) ? 'Tomorrow' : pkDate(at);
const hash36 = (s) => { let h = 5381; for (const c of String(s)) h = ((h * 33) ^ c.charCodeAt(0)) >>> 0; return h.toString(36); };
const uniqBy = (arr, fn) => { const m = new Map(); for (const x of arr) if (!m.has(fn(x))) m.set(fn(x), x); return [...m.values()]; };
const groupByTime = (arr) => { const m = new Map(); for (const s of arr) { if (!m.has(s.at)) m.set(s.at, []); m.get(s.at).push(s); } return [...m.entries()]; };
const listOf = (v) => Array.isArray(v) ? v : (v && typeof v === 'object' ? Object.values(v) : []);
const slug = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'x';

// ------------------------- Firebase -------------------------
function firebase() {
  const admin = require('firebase-admin');
  if (!admin.apps.length) {
    admin.initializeApp({
      credential: admin.credential.cert(JSON.parse(ENV.FIREBASE_SERVICE_ACCOUNT)),
      databaseURL: ENV.FIREBASE_DB_URL
    });
  }
  return admin.database();
}

// ------------------------- ntfy -------------------------
// topicEnv = GitHub Secret ka naam (jaise NTFY_TOPIC_SUB). Code mein topic ka naam kabhi nahi likha.
function makeNtfy(topicEnv, label = '', defaultTags = 'bell') {
  const server = (ENV.NTFY_SERVER || 'https://ntfy.sh').trim().replace(/\/+$/, '');
  const topic = (ENV[topicEnv] || '').trim();
  const token = (ENV.NTFY_TOKEN || '').trim();
  const cacheOff = (ENV.NTFY_CACHE || 'yes').trim().toLowerCase() === 'no';

  async function notify(title, body, opts = {}) {
    title = label + title;
    if (!topic) { console.log(`[${topicEnv} secret nahi mila, message nahi gaya]`, title, '\n' + body); return false; }
    const msg = body.length > 3800 ? body.slice(0, 3750) + '\n... and more' : body;
    let q = '?title=' + encodeURIComponent(title) +
            '&tags=' + encodeURIComponent(opts.tags || defaultTags) +
            '&priority=' + encodeURIComponent(opts.priority || 'default');
    if (opts.click) q += '&click=' + encodeURIComponent(opts.click);
    if (cacheOff) q += '&cache=no';   // server par save nahi: delete kiya to wapas nahi aayega
    else if (opts.delay && opts.delay - Date.now() > 15e3) q += '&delay=' + Math.floor(opts.delay / 1000);
    const headers = token ? { Authorization: 'Bearer ' + token } : {};
    for (let t = 1; t <= 3; t++) {
      try {
        const r = await fetch(`${server}/${topic}${q}`, { method: 'POST', body: msg, headers });
        console.log('ntfy', r.status, '|', title, opts.delay && !cacheOff ? '(scheduled ' + new Date(opts.delay).toISOString() + ')' : '');
        if (r.ok) return true;
        if (r.status === 429) { await sleep(10000); continue; }
        return false;
      } catch (e) { console.log('ntfy error:', e.message); await sleep(3000); }
    }
    return false;
  }

  async function notifyList(title, lines, footer, opts) {
    const chunks = []; let cur = [], len = 0;
    for (const l of lines) {
      if (cur.length && len + l.length + 1 > 3300) { chunks.push(cur); cur = []; len = 0; }
      cur.push(l); len += l.length + 1;
    }
    if (cur.length) chunks.push(cur);
    let ok = true;
    for (let i = 0; i < chunks.length; i++) {
      const t = chunks.length > 1 ? `${title} (${i + 1}/${chunks.length})` : title;
      const b = chunks[i].join('\n') + (i === chunks.length - 1 && footer ? '\n\n' + footer : '');
      ok = (await notify(t, b, opts)) && ok;
    }
    return ok;
  }

  return { notify, notifyList, topic, cacheOff, topicEnv };
}

// Topic secret na ho to job ko laal (fail) kar do, taake GitHub par foran pata chale
function requireTopic(N) {
  if (!N.topic) { console.error(`GitHub Secret ${N.topicEnv} khali hai. Settings > Secrets mein topic ka naam daalo.`); process.exit(1); }
}

// ------------------------- Episode alerts (naya saaf English format) -------------------------
// Har episode item: { key, at, name, epTxt, plat, isNew, last, star, clockTxt, noHour }
const clockOf = (s) => s.clockTxt || pkClock(s.at);
// purani 1-line shakal (compatibility ke liye)
const epLine = (s, now, withDay) =>
  `• ${withDay ? whenWord(s.at, now) + ' ' : ''}${clockOf(s)} | ${s.name} ${s.epTxt}` +
  `${s.plat ? ' (' + s.plat + ')' : ''}${s.last ? ' (final)' : ''}${s.isNew ? ' 🆕' : ''}${s.star || ''}`;

const isMovie = (s) => /movie/i.test(s.epTxt || '');
const epNum = (s) => isMovie(s) ? 'Movie' : String(s.epTxt || '').replace(/^EP\s*/i, '');
const epTitle = (s) => isMovie(s) ? `${s.name} (Movie)` :
  `${s.name} - Episode ${epNum(s)}${s.isNew ? ' (NEW)' : ''}${s.last ? ' (Final)' : ''}`;
const timeTxt = (s, now) => s.clockTxt ? `${whenWord(s.at, now)}, ${s.clockTxt}` : `${whenWord(s.at, now)}, ${pkClock(s.at)} PKT`;
const namesOf = (arr, n = 3) => {
  const u = [...new Set(arr.map((s) => s.name))];
  return u.slice(0, n).join(', ') + (u.length > n ? ` +${u.length - n} more` : '');
};

// Ek episode ka poora message
function epCard(s, now, type, status) {
  const extra = [s.isNew && !isMovie(s) ? 'new anime' : '', s.last ? 'final episode' : ''].filter(Boolean).join(', ');
  return `Anime: ${s.name}${s.star || ''}\n` +
    `Episode: ${epNum(s)}${extra ? ' (' + extra + ')' : ''}\n` +
    `Type: ${type}\n` +
    `Time: ${timeTxt(s, now)}\n` +
    `Platform: ${s.plat || 'not listed'}\n` +
    `Status: ${status}`;
}

// List ki ek entry
const listItem = (s, i, now, type) =>
  `${i}) ${s.name}${s.star || ''}\n   ${isMovie(s) ? 'Movie' : 'Episode ' + epNum(s)}${s.isNew && !isMovie(s) ? ' (NEW)' : ''}${s.last ? ' (Final)' : ''} | ${type}\n` +
  `   ${timeTxt(s, now)}${s.plat ? ' | ' + s.plat : ''}`;

// Roz subah EK list: agle 24 ghante. Kuch na ho to bhi din mein 1 dafa batata hai.
// o = { hour, type, what }
async function dailyList(N, list, st, now, o) {
  if (pkHour(now) < o.hour || st.listDay === pkDay(now)) return false;
  const eps = list.filter((s) => s.at > now && s.at - now <= DAY).sort((a, b) => a.at - b.at);
  let ok;
  if (eps.length) {
    const lines = eps.map((s, i) => listItem(s, i + 1, now, o.type));
    ok = await N.notifyList(`Today (${eps.length}): ${namesOf(eps)}`,
      [`${eps.length} ${o.what}${eps.length > 1 ? 's' : ''} in the next 24 hours`, '', ...lines.flatMap((l) => [l, '']).slice(0, -1)],
      'All times are Pakistan time (PKT).', { tags: 'calendar' });
  } else {
    ok = await N.notify(`Today: no new ${o.what}s`,
      `Nothing in the next 24 hours.\nYou will get the next list tomorrow at ${((o.hour + 11) % 12) + 1} ${o.hour < 12 ? 'AM' : 'PM'}.`,
      { tags: 'calendar', priority: 'low' });
  }
  if (ok) st.listDay = pkDay(now);
  return ok;
}

// o = { quiet, preMin, releaseH, tag, type, releaseFooter }
// 1) episode se preMin minute pehle   2) release par
// Ek hi waqt par 3 se zyada episodes hon to ek combined message (spam se bachne ke liye)
async function episodeAlerts(N, list, sent, now, o) {
  const c = { day: 0, hour: 0, rel: 0 };
  const tag = o.tag || 'tv';

  async function push(group, title1, titleMany, status, opts, mark, counter) {
    if (group.length <= 3) {
      for (const s of group) {
        const ok = await N.notify(title1(s), epCard(s, now, o.type, status(s)), opts);
        if (ok) { sent[mark + s.key] = now; c[counter]++; }
      }
    } else {
      const ok = await N.notifyList(titleMany(group),
        group.flatMap((s, i) => [listItem(s, i + 1, now, o.type), '']).slice(0, -1), status(group[0]), opts);
      if (ok) { for (const s of group) sent[mark + s.key] = now; c[counter] += group.length; }
    }
  }

  // 1) preMin minute pehle (cache band hai, is liye qareeb aa kar bhejte hain)
  const lead = o.preMin * MIN;
  const up = list.filter((s) => !s.noHour && s.at > now && s.at - now <= lead + 16 * MIN && !sent['a_' + s.key]);
  if (o.quiet) for (const s of up) sent['a_' + s.key] = now;
  else for (const [at, eps] of groupByTime(up)) {
    const mins = Math.max(1, Math.round((at - now) / MIN));
    await push(eps, epTitle, (g) => `In ${mins} min (${g.length}): ${namesOf(g)}`,
      () => `Starts in ${mins} minutes`, { tags: tag + ',alarm_clock', priority: 'high' }, 'a_', 'hour');
  }

  // 2) Release par
  const rel = list.filter((s) => s.at <= now && now - s.at <= o.releaseH * HOUR && !sent['r_' + s.key]);
  if (o.quiet) for (const s of rel) sent['r_' + s.key] = now;
  else for (const [, eps] of groupByTime(rel)) {
    await push(eps, (s) => epTitle(s) + ' is out', (g) => `Out now (${g.length}): ${namesOf(g)}`,
      () => 'OUT NOW' + (o.releaseFooter ? ' - ' + o.releaseFooter : ''),
      { tags: tag + ',white_check_mark', priority: 'high' }, 'r_', 'rel');
  }
  return c;
}

// Roz ek dafa: agle 7 din mein shuru hone wali nayi anime. Kuch na ho to bhi 1 dafa batata hai.
// launches = [{ at, name, info, plat, star, clockTxt }]
async function weeklyLaunches(N, launches, st, now, hour, what) {
  if (pkHour(now) < hour || st.launchDay === pkDay(now)) return false;
  const l = [...launches].sort((a, b) => a.at - b.at);
  const lines = l.flatMap((s, i) => [
    `${i + 1}) ${s.name}${s.star || ''}\n   Starts: ${pkDate(s.at)}${s.clockTxt === 'date' ? '' : ', ' + (s.clockTxt || pkClock(s.at) + ' PKT')}` +
    `${s.plat ? ' | ' + s.plat : ''}${s.info ? '\n   ' + s.info : ''}`, '']);
  const ok = l.length
    ? await N.notifyList(`This week (${l.length} new): ${namesOf(l)}`,
        [`${l.length} ${what} starting in the next 7 days`, '', ...lines.slice(0, -1)],
        'All times are Pakistan time (PKT).', { tags: 'calendar,sparkles' })
    : await N.notify(`This week: no ${what}`, 'Nothing new starting in the next 7 days.', { tags: 'calendar', priority: 'low' });
  if (ok) st.launchDay = pkDay(now);
  return ok;
}

function cleanSent(sent, now, days = 40) {
  for (const k of Object.keys(sent)) if (now - sent[k] > days * DAY) delete sent[k];
}

module.exports = {
  ENV, int, MIN, HOUR, DAY, TZ, MON, WD, sleep, pkDay, pkHour, pkDate, pkClock, whenWord, hash36,
  uniqBy, groupByTime, listOf, slug, firebase, makeNtfy, requireTopic, epLine, epCard, dailyList, episodeAlerts, weeklyLaunches, cleanSent
};
