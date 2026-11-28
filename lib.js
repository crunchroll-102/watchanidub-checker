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
const WD = ['Itwar', 'Peer', 'Mangal', 'Budh', 'Jumeraat', 'Juma', 'Hafta'];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const pkDay = (ms) => new Date(ms + TZ).toISOString().slice(0, 10);
const pkHour = (ms = Date.now()) => new Date(ms + TZ).getUTCHours();
const pkDate = (ms) => { const d = new Date(ms + TZ); return `${WD[d.getUTCDay()]} ${d.getUTCDate()} ${MON[d.getUTCMonth()]}`; };
function pkClock(ms) {
  const d = new Date(ms + TZ), h = d.getUTCHours();
  const part = h < 4 ? 'raat' : h < 12 ? 'subah' : h < 16 ? 'dopehar' : h < 19 ? 'sham' : 'raat';
  return `${part} ${((h + 11) % 12) + 1}:${String(d.getUTCMinutes()).padStart(2, '0')}`;
}
const whenWord = (at, now) => pkDay(at) === pkDay(now) ? 'Aaj' : pkDay(at) === pkDay(now + DAY) ? 'Kal' : pkDate(at);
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
    const msg = body.length > 3800 ? body.slice(0, 3750) + '\n... aur bhi hain' : body;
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

// ------------------------- Episode alerts -------------------------
// Har episode item: { key, at, name, epTxt, plat, isNew, last, star, clockTxt, noHour }
const clockOf = (s) => s.clockTxt || pkClock(s.at);
const epLine = (s, now, withDay) =>
  `• ${withDay ? whenWord(s.at, now) + ' ' : ''}${clockOf(s)} | ${s.name} ${s.epTxt}` +
  `${s.plat ? ' (' + s.plat + ')' : ''}${s.last ? ' (aakhri)' : ''}${s.isNew ? ' 🆕' : ''}${s.star || ''}`;

// o = { quiet, preMin, aheadH, releaseH, tag, releaseFooter }
async function episodeAlerts(N, list, sent, now, o) {
  const c = { day: 0, hour: 0, rel: 0 };
  const tag = o.tag || 'tv';

  // 1) 1 din pehle (har run mein jo episode 24 ghante ke andar aaye, unka ek message)
  const day = list.filter((s) => s.at > now + 2 * HOUR && s.at - now <= DAY + 20 * MIN && !sent['d_' + s.key]);
  if (day.length && o.quiet) {
    for (const s of day) sent['d_' + s.key] = now;
  } else if (day.length) {
    const ok = await N.notifyList(
      day.length === 1 ? `${whenWord(day[0].at, now)} ${clockOf(day[0])}: ${day[0].name} ${day[0].epTxt}` : `24 ghante mein ${day.length} episode`,
      day.map((s) => epLine(s, now, true)), 'Time Pakistan ka hai.', { tags: tag + ',calendar' });
    if (ok) { for (const s of day) sent['d_' + s.key] = now; c.day = day.length; }
  }

  // 2) 1 ghanta pehle
  const lead = o.preMin * MIN;
  const window = N.cacheOff ? lead + 16 * MIN : o.aheadH * HOUR + lead;   // cache band: delay nahi chalta, is liye qareeb aa kar bhejo
  const up = list.filter((s) => !s.noHour && s.at > now && s.at - now <= window && !sent['a_' + s.key]);
  for (const [at, eps] of groupByTime(up)) {
    const fireAt = at - lead;
    const late = N.cacheOff || fireAt <= now + 15e3;
    const mins = late ? Math.max(1, Math.round((at - now) / MIN)) : o.preMin;
    const naye = eps.filter((s) => s.isNew).length;
    const title = eps.length === 1
      ? `${mins} min mein: ${eps[0].name} ${eps[0].epTxt}${eps[0].isNew ? ' (NAYI)' : ''}`
      : `${mins} min mein: ${eps.length} episode${naye ? ', ' + naye + ' nayi anime' : ''}`;
    const ok = await N.notifyList(title, eps.map((s) => epLine(s, now, false)), `Release: ${pkClock(at)} (Pakistan time)`,
      { tags: tag + ',alarm_clock', priority: 'high', delay: late ? 0 : fireAt });
    if (ok) { for (const s of eps) sent['a_' + s.key] = now; c.hour += eps.length; }
  }

  // 3) Release par
  const rel = list.filter((s) => s.at <= now && now - s.at <= o.releaseH * HOUR && !sent['r_' + s.key]);
  if (rel.length && o.quiet) {
    for (const s of rel) sent['r_' + s.key] = now;
  } else if (rel.length) {
    const ok = await N.notifyList(
      rel.length === 1 ? `Release ho gaya: ${rel[0].name} ${rel[0].epTxt}` : `${rel.length} episode release ho gaye`,
      rel.map((s) => epLine(s, now, false)), o.releaseFooter || '', { tags: tag + ',white_check_mark', priority: 'high' });
    if (ok) { for (const s of rel) sent['r_' + s.key] = now; c.rel = rel.length; }
  }
  return c;
}

// Roz ek dafa: agle 7 din mein launch hone wali anime
// launches = [{ at, name, info, plat, star }]
async function weeklyLaunches(N, launches, st, now, hour, what) {
  if (pkHour(now) < hour || st.launchDay === pkDay(now)) return false;
  const l = [...launches].sort((a, b) => a.at - b.at);
  const ok = l.length
    ? await N.notifyList(`Is hafte ${l.length} ${what} launch`,
        l.map((s) => `• ${pkDate(s.at)}, ${s.clockTxt || pkClock(s.at)} | ${s.name}${s.info ? ' (' + s.info + ')' : ''}${s.plat ? ' (' + s.plat + ')' : ''}${s.star || ''}`),
        'Agle 7 din ki list. Time Pakistan ka hai.', { tags: 'calendar,sparkles' })
    : await N.notify(`Is hafte koi ${what} launch nahi`, 'Agle 7 din mein koi nayi launch nahi mili.', { tags: 'calendar', priority: 'low' });
  if (ok) st.launchDay = pkDay(now);
  return ok;
}

function cleanSent(sent, now, days = 40) {
  for (const k of Object.keys(sent)) if (now - sent[k] > days * DAY) delete sent[k];
}

module.exports = {
  ENV, int, MIN, HOUR, DAY, TZ, MON, WD, sleep, pkDay, pkHour, pkDate, pkClock, whenWord, hash36,
  uniqBy, groupByTime, listOf, slug, firebase, makeNtfy, requireTopic, epLine, episodeAlerts, weeklyLaunches, cleanSent
};
