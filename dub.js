// ================================================================
//  Watchanidubs - English DUB Alerts v4 (AnimeSchedule.net, har 15 minute)
//  Topic: GitHub Secret NTFY_TOPIC_DUB   |  har alert par [DUB]
//
//  Har dub episode ke liye:
//   1. 1 din pehle
//   2. 1 ghanta pehle
//   3. Release par
//  Roz ek dafa (raat 8 baje): agle 7 din mein shuru hone wale naye dubs
// ================================================================
const L = require('./lib');
const { ENV, int, HOUR, DAY, sleep, hash36, uniqBy, listOf } = L;

const N = L.makeNtfy('NTFY_TOPIC_DUB', '[DUB] ', 'microphone');
const AS_TOKEN = (ENV.ANIMESCHEDULE_TOKEN || '').trim();
const PRE_MIN = int(ENV.PRE_MIN, 60);
const SCHEDULE_AHEAD_H = int(ENV.SCHEDULE_AHEAD_H, 3);
const RELEASE_WINDOW_H = int(ENV.RELEASE_WINDOW_H, 3);
const DIGEST_HOUR = int(ENV.DIGEST_HOUR, 20);
const FORCE = (ENV.FORCE || '') === 'true';

// ------------------------- AnimeSchedule -------------------------
function isoWeek(ms) {
  const d = new Date(ms); d.setUTCHours(0, 0, 0, 0);
  const day = d.getUTCDay() || 7;
  d.setUTCDate(d.getUTCDate() + 4 - day);
  const y0 = Date.UTC(d.getUTCFullYear(), 0, 1);
  return { year: d.getUTCFullYear(), week: Math.ceil(((d.getTime() - y0) / DAY + 1) / 7) };
}

async function asGet(url) {
  for (let t = 1; t <= 3; t++) {
    const r = await fetch(url, { headers: { Authorization: 'Bearer ' + AS_TOKEN, Accept: 'application/json', 'User-Agent': 'watchanidubs-alerts' } });
    if (r.status === 401 || r.status === 403) throw new Error(`AnimeSchedule token ghalat ya band hai (HTTP ${r.status})`);
    if (r.status === 429) { await sleep(30000); continue; }
    if (!r.ok) { if (t === 3) throw new Error('AnimeSchedule HTTP ' + r.status); await sleep(5000); continue; }
    return r.json();
  }
  throw new Error('AnimeSchedule rate limit (429)');
}

// Pichle 3 ghante se agle 8 din tak ka dub schedule
async function dubSchedule(now) {
  const weeks = [];
  for (let t = now - 3 * HOUR; t <= now + 8 * DAY; t += DAY) {
    const w = isoWeek(t);
    if (!weeks.some((x) => x.year === w.year && x.week === w.week)) weeks.push(w);
  }
  const out = new Map();
  for (const w of weeks) {
    const data = await asGet(`https://animeschedule.net/api/v3/timetables/dub?year=${w.year}&week=${w.week}&tz=UTC`);
    for (const a of listOf(data)) {
      if (!a || !a.episodeDate || a.airingStatus === 'delayed-air') continue;
      const at = Date.parse(a.episodeDate);
      if (isNaN(at)) continue;
      const ep = a.episodeNumber || 0, from = a.subtractedEpisodeNumber || 0;
      const plat = [...new Set(listOf(a.streams)
        .map((x) => typeof x === 'string' ? x : (x && (x.name || x.platform)))
        .filter(Boolean))].slice(0, 2).join(', ');
      const key = `${a.route}_${ep}`;
      out.set(key, {
        key, route: a.route, at, plat, total: a.episodes || 0,
        name: String(a.english || a.title || a.romaji || a.route).slice(0, 90),
        epTxt: (from && from < ep) ? `EP ${from}-${ep}` : `EP ${ep}`,
        isNew: ep === 1 || from === 1, last: !!(a.episodes && ep === a.episodes)
      });
    }
    await sleep(1000);
  }
  return [...out.values()].sort((x, y) => x.at - y.at);
}

// ======================= MAIN =======================
async function main() {
  L.requireTopic(N);
  const R = L.firebase().ref('dub');
  const st = (await R.child('state').get()).val() || {};
  const sent = (await R.child('sent').get()).val() || {};
  const now = Date.now();

  if (!AS_TOKEN) {
    if (!st.noTokenWarned || FORCE) {
      const ok = await N.notify('English dub alerts band hain', 'GitHub Secret ANIMESCHEDULE_TOKEN nahi mila. animeschedule.net par free account bana kar API token lo aur secret mein daalo.', { tags: 'warning' });
      if (ok) { st.noTokenWarned = 1; await R.update({ state: st }); }
    }
    console.error('ANIMESCHEDULE_TOKEN missing');
    process.exit(1);
  }

  const topicH = hash36(N.topic);
  const firstV4 = !st.v4;
  const topicChanged = st.topicH !== topicH;

  const all = await dubSchedule(now);
  const list = all.filter((s) => s.at <= now + 26 * HOUR);
  console.log('Dub entries:', all.length, '| agle 26 ghante:', list.length);

  const c = await L.episodeAlerts(N, list, sent, now, {
    quiet: firstV4, preMin: PRE_MIN, aheadH: SCHEDULE_AHEAD_H, releaseH: RELEASE_WINDOW_H, tag: 'microphone',
    releaseFooter: 'Platform par aane mein kabhi 5-30 min lag jate hain.'
  });

  // Roz ek dafa: agle 7 din mein shuru hone wale naye dubs
  const launches = uniqBy(all.filter((s) => s.isNew && s.at > now && s.at - now <= 7 * DAY), (s) => s.route)
    .map((s) => ({ at: s.at, name: s.name, plat: s.plat, info: s.epTxt }));
  await L.weeklyLaunches(N, launches, st, now, DIGEST_HOUR, 'naye English dub');

  if (firstV4 || topicChanged) {
    const next24 = list.filter((s) => s.at > now && s.at - now <= DAY).length;
    const ok = await N.notify('English DUB alerts is topic par chalu (v4)',
      `Agle 24 ghante mein ${next24} dub episode.\n• 1 din pehle: har episode\n• ${PRE_MIN} min pehle: har episode\n• Release par: alert\n• Roz raat ${DIGEST_HOUR > 12 ? DIGEST_HOUR - 12 : DIGEST_HOUR} baje: is hafte ke naye dubs\n\nDelete fix: ${N.cacheOff ? 'ON' : 'OFF'}`,
      { tags: 'white_check_mark' });
    if (ok) { st.v4 = now; st.topicH = topicH; }
  } else if (FORCE) {
    await N.notify('Manual check: DUB system chal raha hai',
      `Agle 24 ghante mein ${list.filter((s) => s.at > now && s.at - now <= DAY).length} dub episode.\nIs run mein bheje: 1 din pehle ${c.day}, 1 ghanta pehle ${c.hour}, release ${c.rel}.`,
      { tags: 'mag', priority: 'low' });
  }

  L.cleanSent(sent, now);
  st.lastCheck = now;
  await R.update({ state: st, sent });
  console.log(`1 din pehle: ${c.day} | 1 ghanta pehle: ${c.hour} | Release: ${c.rel}`);
}

main().then(() => process.exit(0)).catch(async (e) => {
  console.error(e);
  try {
    const R = L.firebase().ref('dub/state');
    const st = (await R.get()).val() || {};
    if (st.errDay !== L.pkDay(Date.now())) {           // din mein ek dafa
      const ok = await N.notify('DUB alerts mein masla', String(e.message || e), { tags: 'x', priority: 'high' });
      if (ok) await R.update({ errDay: L.pkDay(Date.now()) });
    }
  } catch (e2) { await N.notify('DUB alerts FAIL hue', String(e.message || e), { tags: 'x', priority: 'high' }); }
  process.exit(1);
});
