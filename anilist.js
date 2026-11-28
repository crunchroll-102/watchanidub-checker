// ================================================================
//  Watchanidubs - SUB Alerts v4 (AniList, har 15 minute)
//  Topic: GitHub Secret NTFY_TOPIC_SUB   |  har alert par [SUB]
//
//  Har episode ke liye:
//   1. 1 din pehle
//   2. 1 ghanta pehle
//   3. Release par
//  Roz ek dafa (raat 8 baje): agle 7 din mein launch hone wali nayi anime
//
//  v4: news / announcements / raat ki lambi list hata di. Sirf episodes.
// ================================================================
const fs = require('fs');
const path = require('path');
const L = require('./lib');
const { ENV, int, HOUR, DAY, pkDay, sleep, hash36, uniqBy } = L;

const N = L.makeNtfy('NTFY_TOPIC_SUB', '[SUB] ', 'tv');
const POP = int(ENV.POP, 2000);                 // episode alerts: sirf itni popularity se upar (0 = sab)
const WEEK_POP = int(ENV.WEEK_POP, 1000);
const MOVIE_POP = int(ENV.MOVIE_POP, 1000);          // anime movies: popularity limit (0 = sab)       // roz ki launch list: popularity limit (0 = sab)
const PRE_MIN = int(ENV.PRE_MIN, 60);
const SCHEDULE_AHEAD_H = int(ENV.SCHEDULE_AHEAD_H, 3);
const RELEASE_WINDOW_H = int(ENV.RELEASE_WINDOW_H, 3);
const DIGEST_HOUR = int(ENV.DIGEST_HOUR, 20);
const FORCE = (ENV.FORCE || '') === 'true';
const FORMATS = ['TV', 'TV_SHORT', 'MOVIE', 'ONA', 'OVA', 'SPECIAL'];
const FMT = { TV: 'TV', TV_SHORT: 'TV short', MOVIE: 'Movie', ONA: 'ONA', OVA: 'OVA', SPECIAL: 'Special' };

// ------------------------- AniList -------------------------
let lastCall = 0;
async function anilist(query, variables = {}) {
  for (let t = 1; t <= 4; t++) {
    const wait = lastCall + 2200 - Date.now();
    if (wait > 0) await sleep(wait);
    lastCall = Date.now();
    try {
      const r = await fetch('https://graphql.anilist.co', {
        method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ query, variables })
      });
      if (r.status === 429) { const ra = int(r.headers.get('retry-after'), 60); console.log('AniList rate limit', ra, 'sec'); await sleep((ra + 1) * 1000); continue; }
      const j = await r.json();
      if (!r.ok || j.errors) throw new Error('AniList: ' + (j.errors ? j.errors.map((e) => e.message).join('; ') : 'HTTP ' + r.status));
      return j.data;
    } catch (e) { if (t === 4) throw e; await sleep(5000 * t); }
  }
}

const FIELDS = 'episode airingAt media{id isAdult popularity format episodes title{romaji english} externalLinks{site type}}';
const SCHED_Q = `query($from:Int,$to:Int,$p:Int){Page(page:$p,perPage:50){pageInfo{hasNextPage}
  airingSchedules(airingAt_greater:$from,airingAt_lesser:$to,sort:TIME){${FIELDS}}}}`;
const WEEK_Q = `query($from:Int,$to:Int,$p:Int){Page(page:$p,perPage:50){pageInfo{hasNextPage}
  airingSchedules(airingAt_greater:$from,airingAt_lesser:$to,episode:1,sort:TIME){${FIELDS}}}}`;

const MOVIE_Q = `query($from:FuzzyDateInt,$to:FuzzyDateInt){Page(perPage:50){media(type:ANIME,format:MOVIE,isAdult:false,
  startDate_greater:$from,startDate_lesser:$to,sort:POPULARITY_DESC){id popularity title{romaji english} startDate{year month day} externalLinks{site type}}}}`;
const fuzzy = (ms) => { const d = new Date(ms + 9 * HOUR); return d.getUTCFullYear() * 10000 + (d.getUTCMonth() + 1) * 100 + d.getUTCDate(); };

const nameOf = (m) => ((m.title && (m.title.english || m.title.romaji)) || ('#' + m.id)).slice(0, 90);

async function schedule(query, fromMs, toMs) {
  const out = [];
  for (let p = 1; p <= 15; p++) {
    const d = await anilist(query, { from: Math.floor(fromMs / 1000), to: Math.floor(toMs / 1000), p });
    const pg = d.Page || {};
    for (const s of pg.airingSchedules || []) {
      const m = s.media;
      if (!m || m.isAdult || !FORMATS.includes(m.format)) continue;
      const plat = [...new Set((m.externalLinks || []).filter((l) => l && l.type === 'STREAMING' && l.site).map((l) => l.site))].slice(0, 2).join(', ');
      out.push({ id: m.id, ep: s.episode, at: s.airingAt * 1000, pop: m.popularity || 0, total: m.episodes || 0, fmt: m.format, name: nameOf(m), plat });
    }
    if (!pg.pageInfo || !pg.pageInfo.hasNextPage) break;
  }
  return out.sort((a, b) => a.at - b.at);
}

function loadWatch() {
  try {
    const raw = JSON.parse(fs.readFileSync(path.join(__dirname, 'watchlist.json'), 'utf8'));
    return new Set((raw.ids || []).map((x) => parseInt(x, 10)).filter((n) => n > 0));
  } catch (e) { return new Set(); }
}

// Anime movies (Japan theater release date). Time pata nahi hota, is liye subah 10 baje (PK) maana.
async function movies(fromMs, toMs) {
  const d = await anilist(MOVIE_Q, { from: fuzzy(fromMs) - 1, to: fuzzy(toMs) + 1 });
  return ((d.Page && d.Page.media) || []).filter((m) => m.startDate && m.startDate.year && m.startDate.month && m.startDate.day).map((m) => ({
    id: m.id, pop: m.popularity || 0, name: nameOf(m),
    at: Date.UTC(m.startDate.year, m.startDate.month - 1, m.startDate.day, 5, 0),
    plat: [...new Set((m.externalLinks || []).filter((l) => l && l.type === 'STREAMING' && l.site).map((l) => l.site))].slice(0, 2).join(', ')
  }));
}

// ======================= MAIN =======================
async function main() {
  L.requireTopic(N);
  const R = L.firebase().ref('airing');
  const st = (await R.child('state').get()).val() || {};
  const sent = (await R.child('sent').get()).val() || {};
  const watch = loadWatch();
  const now = Date.now();
  const topicH = hash36(N.topic);
  const firstV4 = !st.v4;                       // naya version: purane alerts ka spam nahi
  const topicChanged = st.topicH !== topicH;
  const big = (s, min) => s.pop >= min || watch.has(s.id);
  const star = (s) => watch.has(s.id) ? ' ⭐' : '';

  const raw = await schedule(SCHED_Q, now - RELEASE_WINDOW_H * HOUR, now + 26 * HOUR);
  const list = raw.filter((s) => big(s, POP)).map((s) => ({
    key: `${s.id}_${s.ep}`, at: s.at, name: s.name, epTxt: `EP ${s.ep}`, plat: s.plat,
    isNew: s.ep === 1, last: !!(s.total && s.ep === s.total), star: star(s)
  }));
  let mv = [];
  try { mv = (await movies(now - DAY, now + 7 * DAY)).filter((m) => big(m, MOVIE_POP)); } catch (e) { console.log('Movie error:', e.message); }
  for (const m of mv) if (m.at <= now + 26 * HOUR && m.at >= now - RELEASE_WINDOW_H * HOUR) list.push({
    key: `movie_${m.id}`, at: m.at, name: m.name, epTxt: '(MOVIE)', plat: m.plat, isNew: true, noHour: true,
    clockTxt: 'Japan theaters', star: star(m)
  });
  list.sort((a, b) => a.at - b.at);
  console.log('Schedule:', raw.length, '| alert wale:', list.length, '| movies:', mv.length, '| watchlist:', watch.size);

  const c = await L.episodeAlerts(N, list, sent, now, {
    quiet: firstV4, preMin: PRE_MIN, aheadH: SCHEDULE_AHEAD_H, releaseH: RELEASE_WINDOW_H, tag: 'tv',
    releaseFooter: 'Aired in Japan. Subs should be up shortly.'
  });

  // Roz ek dafa: agle 7 din ki nayi anime
  if (L.pkHour(now) >= DIGEST_HOUR && st.launchDay !== pkDay(now)) {
    try {
      const wk = uniqBy((await schedule(WEEK_Q, now, now + 7 * DAY)).filter((s) => big(s, WEEK_POP)), (s) => s.id);
      await L.weeklyLaunches(N, [
        ...wk.map((s) => ({ at: s.at, name: s.name, plat: s.plat, star: star(s), info: `${FMT[s.fmt] || s.fmt}${s.total ? ', ' + s.total + ' ep' : ''}` })),
        ...mv.filter((m) => m.at > now).map((m) => ({ at: m.at, name: '🎬 ' + m.name, plat: m.plat, star: star(m), info: 'Movie, Japan theaters', clockTxt: 'date' }))
      ], st, now, DIGEST_HOUR, 'new anime / movies');
    } catch (e) { console.log('Launch list error:', e.message); }
  }

  if (firstV4 || topicChanged) {
    const next24 = list.filter((s) => s.at > now && s.at - now <= DAY).length;
    const ok = await N.notify('SUB alerts are now active',
      `Next 24 hours: ${next24} episodes.\n• 1 day before: every episode\n• ${PRE_MIN} min before: every episode\n• On release: alert\n• Daily at ${DIGEST_HOUR > 12 ? DIGEST_HOUR - 12 : DIGEST_HOUR} PM: new anime launching this week`,
      { tags: 'white_check_mark' });
    if (ok) { st.v4 = now; st.topicH = topicH; }
  } else if (FORCE) {
    await N.notify('Manual check: SUB system is running',
      `Next 24 hours: ${list.filter((s) => s.at > now && s.at - now <= DAY).length} episodes.\nSent this run: 1 day before ${c.day}, 1 hour before ${c.hour}, released ${c.rel}.`,
      { tags: 'mag', priority: 'low' });
  }

  L.cleanSent(sent, now);
  st.lastCheck = now;
  await R.update({ state: st, sent });
  console.log(`1 din pehle: ${c.day} | 1 ghanta pehle: ${c.hour} | Release: ${c.rel}`);
}

main().then(() => process.exit(0)).catch(async (e) => {
  console.error(e);
  await N.notify('SUB alerts FAILED', String(e.message || e), { tags: 'x', priority: 'high' });
  process.exit(1);
});
