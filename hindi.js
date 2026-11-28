// ================================================================
//  Watchanidubs - HINDI Dub Alerts v5 (har 15 minute)
//  Topic: GitHub Secret NTFY_TOPIC_HINDI   |  har alert par [HINDI]
//
//  A) KHABREIN (har ~55 min):
//     - Google News + Bing News (anime Hindi dub khabrein)
//     - RSS: Anime News Network (Crunchyroll / Muse / Netflix India dubs yahan foran aate hain)
//     - YouTube: Crunchyroll India, Muse India, Muse Hindi Dub, Netflix India...
//       (list hindi-sources.json mein, aap khud badal sakte ho)
//  B) SCHEDULE:
//     - AI (Claude) khabar parh kar anime + start date + weekly/daily nikalta hai
//     - hindi-schedule.json mein aap khud bhi anime daal sakte ho (yeh AI se upar)
//     - Har episode: 1 din pehle, 1 ghanta pehle (agar time pata ho), release par
//  C) Roz raat: is hafte ke Hindi dub episodes + nayi launch + khabron ki ginti
// ================================================================
const fs = require('fs');
const path = require('path');
const L = require('./lib');
const { ENV, int, MIN, HOUR, DAY, sleep, pkDay, pkHour, pkDate, pkClock, hash36, slug } = L;

const N = L.makeNtfy('NTFY_TOPIC_HINDI', '[HINDI] ', 'flag-in');
const AI_KEY = (ENV.ANTHROPIC_API_KEY || '').trim();
const AI_MODEL = (ENV.HINDI_AI_MODEL || 'claude-haiku-5-5').trim();
const AI_MAX = int(ENV.HINDI_AI_MAX, 10);            // ek run mein max kitni khabrein AI ko
const EVERY_MIN = int(ENV.HINDI_EVERY_MIN, 55);      // khabrein kitne minute baad dobara
const REPORT_HOUR = int(ENV.REPORT_HOUR, 21);        // roz raat report (PK)
const FRESH_DAYS = int(ENV.FRESH_DAYS, 3);           // sirf itne din purani khabar
const BACKFILL_DAYS = int(ENV.BACKFILL_DAYS, 45);    // pehli run: itne din purani khabron se schedule bharo
const PRE_MIN = int(ENV.PRE_MIN, 60);
const MAX_EPS = int(ENV.HINDI_MAX_EPS, 30);          // total episode pata na ho to max itne
const FORCE = (ENV.FORCE || '') === 'true';
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36';

function readJson(file, def) {
  try { return JSON.parse(fs.readFileSync(path.join(__dirname, file), 'utf8')); }
  catch (e) { console.log(file, 'nahi padh saka:', e.message); return def; }
}
const CFG = readJson('hindi-sources.json', {});
const QUERIES = (CFG.queries && CFG.queries.length ? CFG.queries : [
  '"Hindi dub" anime', '"Hindi dubbed" anime', 'Crunchyroll Hindi dub', 'Netflix anime Hindi',
  'Muse India Hindi dub', 'anime Hindi release date', 'एनीमे हिंदी डब'
]);

// ------------------------- filter -------------------------
const HINDI_RX = /hindi|हिंदी|हिन्दी/i;
const ANIME_RX = /\banime\b|एनीमे|एनिमे|crunchyroll|animax|sony yay|muse india|\bmanga\b/i;
const ANNOUNCE_RX = /trailer|teaser|promo|announce|coming|release|premiere|date|launch|streaming|out now|episode|ep\s?\d|season/i;
const BLOCK_RX = /bollywood|tollywood|kollywood|mollywood|sandalwood|box office|south (indian )?(movie|film)|bhojpuri|web ?series|\bserial\b|पुष्पा|बॉलीवुड|साउथ/i;
const STOP = new Set(['another', 'monster', 'given', 'orange', 'erased', 'nana', 'gate', 'rewrite', 'akira', 'kingdom',
  'pluto', 'blood', 'angel', 'charlotte', 'overlord', 'trigun', 'chaos', 'beyond', 'hunter', 'world', 'anime']);
const EXTRA = ['doraemon', 'shinchan', 'shin chan', 'crayon shin chan', 'ninja hattori', 'kiteretsu', 'perman',
  'pokemon', 'beyblade', 'dragon ball', 'naruto', 'boruto', 'one piece', 'demon slayer', 'jujutsu kaisen', 'solo leveling',
  'attack on titan', 'death note', 'chainsaw man', 'spy x family', 'black clover', 'my hero academia', 'bleach',
  'haikyuu', 'blue lock', 'dandadan', 'kaiju no 8', 'frieren', 'tokyo revengers', 'hunter x hunter', 'dr stone',
  'mashle', 'wind breaker', 'sakamoto days', 'oshi no ko', 'kuroko', 'one punch man', 'fairy tail', 'jojo'];

const norm = (s) => String(s || '').toLowerCase().normalize('NFKD').replace(/[\u0300-\u036f]/g, '')
  .replace(/[^a-z0-9\u0900-\u097f]+/g, ' ').trim();
const titleCase = (s) => s.replace(/\b[a-z]/g, (c) => c.toUpperCase());

function titleVariants(t) {
  const out = new Set();
  for (const raw of [t && t.english, t && t.romaji]) {
    if (!raw) continue;
    for (const p of [raw, raw.split(/[:：]/)[0], raw.replace(/\b(season|part|cour)\s*\d+\b|\b\d+(st|nd|rd|th)\s+season\b|\bfinal season\b/gi, '')]) {
      const n = norm(p);
      if (n.length >= 5 && !STOP.has(n) && !/^\d+$/.test(n)) out.add(n);
    }
  }
  return out;
}

// Khabar anime Hindi dub ki hai? (anime ka naam mile to woh bhi)
function classify(text, titles, needHindi = true) {
  if ((needHindi && !HINDI_RX.test(text)) || BLOCK_RX.test(text)) return null;
  const n = ' ' + norm(text) + ' ';
  let best = '';
  for (const t of titles) if (t.length > best.length && n.includes(' ' + t + ' ')) best = t;
  if (best) return { anime: titleCase(best) };
  if (ANIME_RX.test(text)) return { anime: '' };
  return null;
}

// ------------------------- AniList titles (din mein ek dafa) -------------------------
const AL_QUERY = 'query($page:Int,$sort:[MediaSort]){Page(page:$page,perPage:50){media(type:ANIME,sort:$sort,isAdult:false){title{romaji english}}}}';
async function loadTitles(R, now) {
  const c = (await R.child('titles').get()).val();
  let list = (c && Array.isArray(c.list)) ? c.list : [];
  if (!(c && c.day === pkDay(now) && list.length)) {
    try {
      const set = new Set();
      const stopAt = Date.now() + 90e3;
      const jobs = [];
      for (let p = 1; p <= 10; p++) jobs.push([p, 'POPULARITY_DESC']);
      for (let p = 1; p <= 2; p++) jobs.push([p, 'TRENDING_DESC']);
      for (const [p, s] of jobs) {
        if (Date.now() > stopAt) throw new Error('AniList slow hai');
        const r = await fetch('https://graphql.anilist.co', {
          method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ query: AL_QUERY, variables: { page: p, sort: [s] } })
        });
        if (!r.ok) throw new Error('AniList HTTP ' + r.status);
        const j = await r.json();
        for (const m of (j.data && j.data.Page && j.data.Page.media) || []) for (const v of titleVariants(m.title)) set.add(v);
        await sleep(2100);
      }
      if (set.size < 100) throw new Error('kam titles: ' + set.size);
      list = [...set];
      await R.child('titles').set({ day: pkDay(now), list });
    } catch (e) { console.log('AniList titles error (purani list use hogi):', e.message); }
  }
  return [...new Set([...list, ...EXTRA])];
}

// ------------------------- fetch + parse -------------------------
function decode(s) {
  return String(s || '').replace(/^<!\[CDATA\[|\]\]>$/g, '')
    .replace(/&#(\d+);/g, (_, n) => String.fromCodePoint(+n))
    .replace(/&#x([0-9a-f]+);/gi, (_, n) => String.fromCodePoint(parseInt(n, 16)))
    .replace(/&quot;/g, '"').replace(/&#39;|&apos;/g, "'").replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&')
    .replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
}
const tagOf = (xml, tag) => { const x = xml.match(new RegExp('<' + tag + '(?:\\s[^>]*)?>([\\s\\S]*?)</' + tag + '>', 'i')); return x ? decode(x[1]) : ''; };

function parseRss(xml) {
  return [...String(xml).matchAll(/<item>([\s\S]*?)<\/item>/g)].map((m) => {
    let link = tagOf(m[1], 'link');
    const u = link.match(/[?&]url=([^&]+)/);
    if (/bing\.com/i.test(link) && u) { try { link = decodeURIComponent(u[1]); } catch (e) {} }
    return { title: tagOf(m[1], 'title'), link, date: Date.parse(tagOf(m[1], 'pubDate')) || 0,
             src: tagOf(m[1], 'source') || tagOf(m[1], 'News:Source'), desc: tagOf(m[1], 'description').slice(0, 500) };
  });
}
// YouTube channel feed (Atom)
function parseAtom(xml) {
  return [...String(xml).matchAll(/<entry>([\s\S]*?)<\/entry>/g)].map((m) => {
    const href = (m[1].match(/<link[^>]*href="([^"]+)"/i) || [])[1] || '';
    return { title: tagOf(m[1], 'title'), link: decode(href), date: Date.parse(tagOf(m[1], 'published')) || 0,
             desc: tagOf(m[1], 'media:description').slice(0, 500) };
  });
}

async function getText(url, lang) {
  let last = null;
  for (let t = 1; t <= 2; t++) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 20000);
    try {
      const r = await fetch(url, { signal: ctrl.signal, headers: { 'User-Agent': UA, 'Accept-Language': lang || 'en-IN,en;q=0.9' } });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return await r.text();
    } catch (e) {
      last = e.name === 'AbortError' ? new Error('timeout') : e;
      if (t < 2) await sleep(4000);
    } finally { clearTimeout(timer); }
  }
  throw last;
}

const SEARCH = [
  { name: 'Google', url: (q, hi, days) => `https://news.google.com/rss/search?q=${encodeURIComponent(q + ' when:' + days + 'd')}&hl=${hi ? 'hi' : 'en-IN'}&gl=IN&ceid=IN:${hi ? 'hi' : 'en'}` },
  { name: 'Bing', url: (q, hi) => `https://www.bing.com/news/search?q=${encodeURIComponent(q)}&format=rss&cc=IN&setlang=${hi ? 'hi' : 'en-IN'}` }
];

// YouTube @handle se channel id (Firebase mein cache)
async function youtubeIds(R) {
  const cache = (await R.child('yt').get()).val() || {};
  const out = [];
  for (const c of (CFG.youtube || [])) {
    let id = (c.channel_id || '').trim() || cache[slug(c.handle)];
    if (!id && c.handle) {
      try {
        const html = await getText('https://www.youtube.com/' + c.handle.replace(/^\/+/, ''));
        id = (html.match(/"(?:channelId|externalId)":"(UC[\w-]{22})"/) || html.match(/channel\/(UC[\w-]{22})/) || [])[1];
        if (id) { cache[slug(c.handle)] = id; await R.child('yt').set(cache); }
      } catch (e) { console.log('YouTube handle error', c.handle, e.message); }
    }
    out.push({ ...c, id: id || '' });
  }
  return out;
}

// ------------------------- khabrein jama karo -------------------------
async function collect(R, titles, seen, now, days) {
  const items = [], batch = new Set(), stat = {};
  const add = (it, kind, c, srcName) => {
    if (!it.title || !it.link) return;
    const th = hash36(norm(it.title)), h = hash36(it.link);
    if (batch.has(th)) return;
    batch.add(th);
    const isNew = !seen[h] && !seen[th];
    seen[h] = seen[h] || now; seen[th] = seen[th] || now;
    if (!it.date || now - it.date > days * DAY) return;
    items.push({ ...it, kind, isNew, anime: c ? c.anime : '', srcName });
  };
  const stopAt = Date.now() + 8 * MIN;

  // 1) Google + Bing
  for (const S of SEARCH) stat[S.name] = { ok: 0, fail: 0 };
  for (const q of QUERIES) {
    if (Date.now() > stopAt) break;
    const hi = /[\u0900-\u097F]/.test(q);
    for (const S of SEARCH) {
      if (stat[S.name].fail >= 3 && !stat[S.name].ok) continue;
      try {
        const xml = await getText(S.url(q, hi, Math.max(days, 1)), hi ? 'hi-IN,hi;q=0.9,en;q=0.8' : '');
        if (!/<rss|<channel/i.test(xml)) throw new Error('RSS nahi mila');
        for (const it of parseRss(xml)) {
          if (it.src && it.title.endsWith(' - ' + it.src)) it.title = it.title.slice(0, -(it.src.length + 3));
          const c = classify(it.title, titles);
          if (c) add(it, 'news', c, S.name);
        }
        stat[S.name].ok++;
      } catch (e) { stat[S.name].fail++; console.log(`${S.name} FAIL | ${q} -> ${e.message}`); }
      await sleep(1200);
    }
  }

  // 2) RSS feeds (Anime News Network wagaira): sab anime hain, bas Hindi ho
  for (const f of (CFG.rss || [])) {
    try {
      const xml = await getText(f.url);
      for (const it of parseRss(xml)) {
        const c = classify(it.title + ' ' + it.desc, titles, true) || (HINDI_RX.test(it.title + ' ' + it.desc) ? { anime: '' } : null);
        if (c) add({ ...it, src: f.name }, 'news', c, f.name);
      }
      stat[f.name] = { ok: 1 };
    } catch (e) { stat[f.name] = { fail: 1, err: e.message }; console.log('RSS FAIL', f.name, e.message); }
  }

  // 3) YouTube channels
  for (const c of await youtubeIds(R)) {
    if (!c.id) { stat['YT ' + c.name] = { fail: 1, err: 'channel nahi mila, handle check karo' }; continue; }
    try {
      const xml = await getText('https://www.youtube.com/feeds/videos.xml?channel_id=' + c.id);
      for (const it of parseAtom(xml)) {
        const txt = it.title + ' ' + it.desc;
        let ok = null;
        if (c.mode === 'all') ok = classify(it.title, titles, false) || { anime: '' };
        else if (c.mode === 'hindi') ok = HINDI_RX.test(txt) ? (classify(txt, titles) || { anime: '' }) : null;
        else if (c.mode === 'announce') ok = HINDI_RX.test(txt) && ANNOUNCE_RX.test(it.title) ? (classify(txt, titles) || { anime: '' }) : null;
        else ok = classify(txt, titles);                       // 'anime'
        if (ok) add({ ...it, src: c.name, mode: c.mode }, 'video', ok, c.name);
      }
      stat['YT ' + c.name] = { ok: 1 };
    } catch (e) { stat['YT ' + c.name] = { fail: 1, err: e.message }; }
    await sleep(800);
  }
  return { items, stat };
}

const statTxt = (stat) => Object.entries(stat).map(([k, v]) => `${v.ok ? '✅' : '❌'} ${k}${v.err ? ' (' + v.err + ')' : ''}`).join('\n');

// ------------------------- AI: khabar se schedule -------------------------
async function aiExtract(items, now) {
  if (!AI_KEY || !items.length) return [];
  const out = [];
  for (let i = 0; i < items.length; i += 10) {
    const part = items.slice(i, i + 10);
    const txt = part.map((it, k) => `#${k}\nTITLE: ${it.title}\nTEXT: ${it.desc || ''}\nPUBLISHED: ${it.date ? new Date(it.date).toISOString().slice(0, 10) : '?'}\nSOURCE: ${it.src || ''}`).join('\n\n');
    const prompt = `Today is ${pkDay(now)}. Below are news items / video titles about anime.
Extract ONLY confirmed HINDI DUB releases of anime that give a start date (or a clear day like "today", "this Friday" relative to the published date).
Ignore Tamil/Telugu-only dubs, English dubs, rumors, Indian live-action films and cartoons that are not anime.
Return ONLY a JSON array, no other text. Each element:
{"i": item number, "anime": "official English title incl. season, e.g. Haikyu!! Season 4", "platform": "Crunchyroll | Netflix | Muse India YouTube | Muse Hindi Dub YouTube | Prime Video | JioHotstar | Sony YAY | other name",
 "start_date": "YYYY-MM-DD", "time_ist": "HH:MM 24h or empty", "every_days": 7 for weekly, 1 for daily, 0 if all episodes at once or unknown,
 "first_episode": number (default 1), "last_episode": number or 0 if unknown}
If nothing qualifies return [].

${txt}`;
    try {
      const r = await fetch('https://api.anthropic.com/v1/messages', {
        method: 'POST',
        headers: { 'content-type': 'application/json', 'x-api-key': AI_KEY, 'anthropic-version': '2023-06-01' },
        body: JSON.stringify({ model: AI_MODEL, max_tokens: 1500, messages: [{ role: 'user', content: prompt }] })
      });
      const j = await r.json();
      if (!r.ok) throw new Error((j.error && j.error.message) || 'HTTP ' + r.status);
      const text = (j.content || []).map((c) => c.text || '').join('').replace(/```json|```/g, '').trim();
      const arr = JSON.parse(text.slice(text.indexOf('['), text.lastIndexOf(']') + 1) || '[]');
      for (const x of arr) {
        if (!x || !x.anime || !/^\d{4}-\d{2}-\d{2}$/.test(x.start_date || '')) continue;
        const it = part[x.i] || {};
        out.push({ anime: String(x.anime).slice(0, 90), platform: String(x.platform || '').slice(0, 40), start: x.start_date,
                   time_ist: /^\d{1,2}:\d{2}$/.test(x.time_ist || '') ? x.time_ist : '', every: int(x.every_days, 7),
                   first_ep: int(x.first_episode, 1) || 1, last_ep: int(x.last_episode, 0), src: it.link || '' });
      }
    } catch (e) { console.log('AI error:', e.message); }
  }
  return out;
}

// ------------------------- schedule -> episodes -------------------------
const showKey = (s) => slug(s.anime).slice(0, 60) + '~' + slug(s.platform || 'x').slice(0, 20);

function base(sh) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(sh.start || '');
  if (!m) return null;
  const tp = /^(\d{1,2}):(\d{2})$/.exec(sh.time_pk || ''), ti = /^(\d{1,2}):(\d{2})$/.exec(sh.time_ist || '');
  let hh = 10, mm = 0, off = 5 * HOUR, known = false;            // time pata nahi: subah 10 baje (PK) maan lo
  if (tp) { hh = +tp[1]; mm = +tp[2]; known = true; }
  else if (ti) { hh = +ti[1]; mm = +ti[2]; off = 5.5 * HOUR; known = true; }   // India time = PK + 30 min
  return { at: Date.UTC(+m[1], +m[2] - 1, +m[3], hh, mm) - off, known };
}

function episodesOf(key, sh, from, to) {
  const b = base(sh); if (!b) return [];
  const every = int(sh.every, 7), first = int(sh.first_ep, 1) || 1, last = int(sh.last_ep, 0);
  const common = { name: sh.anime, plat: sh.platform || '', noHour: !b.known, clockTxt: b.known ? '' : 'time pata nahi' };
  if (every <= 0) {
    if (b.at < from || b.at > to) return [];
    return [{ ...common, key: `${key}_${first}`, at: b.at, epTxt: last > first ? `EP ${first}-${last}` : `EP ${first}`, isNew: first === 1, last: false }];
  }
  const out = [];
  const count = last ? last - first + 1 : MAX_EPS;
  for (let i = 0; i < count; i++) {
    const at = b.at + i * every * DAY;
    if (at > to) break;
    if (at < from) continue;
    const ep = first + i;
    out.push({ ...common, key: `${key}_${ep}`, at, epTxt: `EP ${ep}`, isNew: i === 0 && first === 1, last: !!(last && ep === last) });
  }
  return out;
}

function showEnded(sh, now) {
  const b = base(sh); if (!b) return true;
  const every = int(sh.every, 7), first = int(sh.first_ep, 1) || 1, last = int(sh.last_ep, 0);
  if (every <= 0) return b.at < now - 7 * DAY;
  const n = last ? last - first : MAX_EPS - 1;
  return b.at + n * every * DAY < now - 2 * DAY;
}

const showLine = (s) => {
  const b = base(s);
  const freq = int(s.every, 7) === 1 ? 'roz' : int(s.every, 7) === 7 ? 'har hafte' : int(s.every, 7) <= 0 ? 'saare episode ek saath' : `har ${s.every} din`;
  return `• ${s.anime}${s.platform ? ' (' + s.platform + ')' : ''}: ${pkDate(b.at)} se, ${freq}` +
         `${b.known ? ', ' + pkClock(b.at) : ''}${int(s.last_ep, 0) ? ', EP ' + (int(s.first_ep, 1) || 1) + '-' + s.last_ep : ''}`;
};

// ======================= MAIN =======================
async function main() {
  L.requireTopic(N);
  const R = L.firebase().ref('hindi');
  const st = (await R.child('state').get()).val() || {};
  const sent = (await R.child('sent').get()).val() || {};
  const now = Date.now();
  const verH = hash36(N.topic + '|v5');
  const firstRun = st.verH !== verH;                       // naya version ya naya topic

  // ---------- A) Khabrein ----------
  if (FORCE || firstRun || !st.newsAt || now - st.newsAt >= EVERY_MIN * MIN) {
    const titles = await loadTitles(R, now);
    const seen = (await R.child('seen').get()).val() || {};
    const days = firstRun ? BACKFILL_DAYS : FRESH_DAYS;
    const { items, stat } = await collect(R, titles, seen, now, days);
    const fresh = items.filter((x) => x.isNew && now - x.date <= FRESH_DAYS * DAY).sort((a, b) => b.date - a.date);
    console.log(`Khabrein: ${items.length} mili, ${fresh.length} nayi`);

    const line = (it) => `• ${it.anime ? '[' + it.anime + '] ' : ''}${it.title}${it.src ? ' (' + it.src + ')' : ''}\n  ${it.link}`;
    const news = fresh.filter((x) => x.kind === 'news'), vids = fresh.filter((x) => x.kind === 'video');
    if (!firstRun) {
      if (news.length) await N.notifyList(news.length === 1 ? `Khabar${news[0].anime ? ': ' + news[0].anime : ''}` : `${news.length} nayi Hindi dub khabrein`,
        news.slice(0, 15).map(line), '', { tags: 'flag-in,loudspeaker', click: news[0].link });
      if (vids.length) await N.notifyList(vids.length === 1 ? `YouTube: ${vids[0].src}` : `${vids.length} naye Hindi videos (YouTube)`,
        vids.slice(0, 15).map(line), '', { tags: 'flag-in,tv', click: vids[0].link });
    }

    // AI se schedule (YouTube ke 'all' channels ke roz ke episode uploads AI ko nahi jaate)
    const forAi = (firstRun ? items : fresh).filter((x) => x.mode !== 'all').sort((a, b) => b.date - a.date).slice(0, firstRun ? 30 : AI_MAX);
    const found = await aiExtract(forAi, now);
    const auto = (await R.child('shows').get()).val() || {};
    const changed = [];
    for (const s of found) {
      const k = showKey(s), old = auto[k];
      if (old && old.start === s.start && old.time_ist === s.time_ist && int(old.every, 7) === s.every) continue;
      if (showEnded(s, now)) continue;
      auto[k] = { ...s, auto: 1, added: now };
      changed.push({ ...s, update: !!old });
    }
    if (changed.length) {
      await R.child('shows').set(auto);
      if (!firstRun) await N.notifyList(`Schedule mein ${changed.length} Hindi dub add / update`,
        changed.map((s) => (s.update ? '(update) ' : '') + showLine(s).slice(2)).map((x) => '• ' + x),
        'AI ne khabar se nikala. Ghalat ho to hindi-schedule.json mein theek karo.', { tags: 'flag-in,calendar' });
    }

    for (const k of Object.keys(seen)) if (now - seen[k] > 60 * DAY) delete seen[k];
    await R.child('seen').set(seen);
    st.newsAt = now;
    st.cNews = (st.cNews || 0) + news.length;
    st.cVids = (st.cVids || 0) + vids.length;
    st.cAdded = (st.cAdded || 0) + changed.length;

    if (firstRun || FORCE) {
      st.statTxt = statTxt(stat);
      st.firstFound = changed.length;
      st.firstRecent = items.filter((x) => now - x.date <= FRESH_DAYS * DAY).slice(0, 5).map(line);
    }
  }

  // ---------- B) Schedule se episode alerts ----------
  const auto = (await R.child('shows').get()).val() || {};
  const manual = readJson('hindi-schedule.json', {});
  const ignore = new Set((manual.ignore || []).map(slug));
  const shows = {};
  for (const [k, s] of Object.entries(auto)) {
    if (showEnded(s, now)) { await R.child('shows/' + k).remove(); continue; }
    if (!ignore.has(slug(s.anime))) shows[k] = s;
  }
  for (const s of (manual.shows || [])) {
    if (!s || s._example || !s.anime || !s.start) continue;
    for (const k of Object.keys(shows)) if (k.startsWith(slug(s.anime).slice(0, 60) + '~')) delete shows[k];   // aapki entry AI wali ko replace karti hai
    shows[showKey(s)] = { ...s, every: s.every === undefined ? 7 : s.every };
  }
  const eps = [];
  for (const [k, s] of Object.entries(shows)) eps.push(...episodesOf(k, s, now - 3 * HOUR, now + 8 * DAY));
  eps.sort((a, b) => a.at - b.at);
  console.log('Hindi shows:', Object.keys(shows).length, '| agle 8 din episodes:', eps.length);

  const c = await L.episodeAlerts(N, eps.filter((s) => s.at <= now + 26 * HOUR), sent, now, {
    quiet: firstRun, preMin: PRE_MIN, aheadH: 3, releaseH: 6, tag: 'flag-in',
    releaseFooter: 'Platform par check karo. Kabhi thodi der lag jati hai.'
  });

  // ---------- C) Roz raat report ----------
  if (!firstRun && pkHour(now) >= REPORT_HOUR && st.reportDay !== pkDay(now)) {
    const week = eps.filter((s) => s.at > now && s.at - now <= 7 * DAY);
    const launches = week.filter((s) => s.isNew);
    const lines = [];
    if (launches.length) { lines.push(`🆕 NAYI LAUNCH (${launches.length}):`); for (const s of launches) lines.push(L.epLine(s, now, true)); lines.push(''); }
    if (week.length) { lines.push(`📺 IS HAFTE KE EPISODES (${week.length}):`); for (const s of week) lines.push(L.epLine(s, now, true)); lines.push(''); }
    lines.push(`Aaj: ${st.cNews || 0} khabrein, ${st.cVids || 0} YouTube videos, ${st.cAdded || 0} schedule mein add.`);
    if (!AI_KEY) lines.push('AI band hai (ANTHROPIC_API_KEY nahi). Schedule sirf hindi-schedule.json se.');
    const ok = await N.notifyList(week.length ? `Is hafte ${week.length} Hindi dub episode` : 'Is hafte schedule mein koi Hindi dub episode nahi',
      lines, 'Time Pakistan ka hai.', { tags: 'flag-in,bar_chart', priority: 'low' });
    if (ok) { st.reportDay = pkDay(now); st.cNews = 0; st.cVids = 0; st.cAdded = 0; }
  }

  // ---------- Status (pehli run / manual) ----------
  if (firstRun || FORCE) {
    const body = (firstRun ? 'Hindi system chalu.\n' : 'Manual check.\n') +
      `• Schedule mein ${Object.keys(shows).length} anime, agle 7 din mein ${eps.filter((s) => s.at > now && s.at - now <= 7 * DAY).length} episode\n` +
      `• AI: ${AI_KEY ? 'ON' : 'OFF (ANTHROPIC_API_KEY secret daalo)'}\n• Delete fix: ${N.cacheOff ? 'ON' : 'OFF'}\n\nSOURCES:\n${st.statTxt || ''}` +
      (st.firstRecent && st.firstRecent.length ? `\n\nTAAZA KHABREIN:\n${st.firstRecent.join('\n')}` : '');
    const ok = await N.notify(firstRun ? 'Hindi dub alerts chalu (v5)' : 'Manual check: HINDI system', body, { tags: 'white_check_mark' });
    if (ok && firstRun) st.verH = verH;
    delete st.firstRecent;
  }

  L.cleanSent(sent, now);
  st.lastCheck = now;
  await R.update({ state: st, sent });
  console.log(`1 din pehle: ${c.day} | 1 ghanta pehle: ${c.hour} | Release: ${c.rel}`);
}

if (require.main === module) main().then(() => process.exit(0)).catch(async (e) => {
  console.error(e);
  await N.notify('Hindi alerts FAIL hue', String(e.message || e), { tags: 'x', priority: 'high' });
  process.exit(1);
});

module.exports = { classify, parseRss, parseAtom, episodesOf, base, showEnded, showLine };
