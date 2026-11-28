// ================================================================
//  Watchanidubs - Site Monitor v3 (har ghante)
//  - Site khul rahi hai ya nahi (DNS, HTTP, Blogger "blog removed")
//  - Site kisi doosre domain par redirect to nahi ho rahi
//  - SSL certificate aur domain expiry ka alert
//  - Koi published post achanak gayab ho jaye to alert
//  v3: saare messages English mein
// ================================================================
const admin = require('firebase-admin');
const tls = require('tls');
const dns = require('dns').promises;

const ENV = process.env;
const BLOG_URL = (ENV.BLOG_URL || '').trim().replace(/\/+$/, '');
const NTFY_SERVER = (ENV.NTFY_SERVER || 'https://ntfy.sh').trim().replace(/\/+$/, '');
const NTFY_TOPIC = (ENV.NTFY_TOPIC_MONITOR || ENV.NTFY_TOPIC || '').trim();
const NTFY_TOKEN = (ENV.NTFY_TOKEN || '').trim();
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36';
const DAY = 86400e3;
const HOUR = 3600e3;
const MAX_LIST = 20;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const bare = (h) => String(h || '').toLowerCase().replace(/^www\./, '');

const REMOVED_WORDS = ['blog has been removed', 'blog has been deleted', 'sorry, the blog at', 'blog not found',
  'this blog is open to invited readers only', 'has been removed for violating'];

async function notify(title, body, opts = {}) {
  if (!NTFY_TOPIC) { console.log('[ntfy off]', title, body); return true; }
  const msg = body.length > 3500 ? body.slice(0, 3450) + '\n... and more' : body;
  let q = '?title=' + encodeURIComponent(title) + '&tags=' + encodeURIComponent(opts.tags || 'bell') +
          '&priority=' + encodeURIComponent(opts.priority || 'default');
  if (opts.click) q += '&click=' + encodeURIComponent(opts.click);
  if ((ENV.NTFY_CACHE || 'yes').trim().toLowerCase() === 'no') q += '&cache=no';
  const headers = NTFY_TOKEN ? { Authorization: 'Bearer ' + NTFY_TOKEN } : {};
  for (let t = 1; t <= 3; t++) {
    try {
      const r = await fetch(`${NTFY_SERVER}/${NTFY_TOPIC}${q}`, { method: 'POST', body: msg, headers });
      console.log('ntfy', r.status, title);
      if (r.ok) return true;
      if (r.status === 429) { await sleep(10000); continue; }
      return false;
    } catch (e) { console.log('ntfy error:', e.message); await sleep(3000); }
  }
  return false;
}

async function fetchT(url, opts = {}, ms = 20000) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ms);
  try { return await fetch(url, Object.assign({ signal: ctrl.signal }, opts)); }
  finally { clearTimeout(timer); }
}

async function feedAlive(host) {
  for (let t = 1; t <= 2; t++) {
    try {
      const r = await fetchT(`${BLOG_URL}/feeds/posts/summary?alt=json&max-results=1&_=${Date.now()}`, { redirect: 'follow', headers: { 'User-Agent': UA } });
      console.log('Feed check:', r.status, r.url);
      if (r.ok && bare(new URL(r.url).hostname) === bare(host)) {
        const j = await r.json();
        if (j && j.feed) return true;
      }
    } catch (e) { console.log('Feed check error:', e.message); }
    if (t < 2) await sleep(15000);
  }
  return false;
}

// ---------------- 1. Site up / DNS / redirect ----------------
async function checkSite(host) {
  try { await dns.lookup(host); }
  catch (e) {
    await sleep(20000);
    try { await dns.lookup(host); }
    catch (e2) { return { ok: false, reason: 'DNS is not working (domain may have expired or DNS settings changed): ' + (e2.code || e2.message) }; }
  }
  let last = '';
  for (let t = 1; t <= 3; t++) {
    try {
      const r = await fetchT(BLOG_URL + '/', { redirect: 'follow', headers: { 'User-Agent': UA } });
      const finalHost = new URL(r.url).hostname;
      const body = (await r.text()).toLowerCase();
      console.log('Homepage:', r.status, r.url);
      if (bare(finalHost) !== bare(host)) {
        if (/(^|\.)(google\.[a-z.]+|blogger\.com|blogspot\.com|googleusercontent\.com)$/i.test(finalHost)) {
          if (await feedAlive(host)) { console.log('Google bot-check page, but feed is fine: site OK'); return { ok: true }; }
          return { ok: false, reason: `Site is going to a Google/Blogger page and the feed is not opening either.\n${r.url}\nThe blog may be closed, private or removed. Check the Blogger dashboard and Gmail.` };
        }
        return { ok: false, reason: `Site is redirecting to another domain: ${r.url}\nThis could be a domain hijack or a DNS change.` };
      }
      const rm = REMOVED_WORDS.find((w) => body.includes(w));
      if (rm) return { ok: false, reason: `Blogger page says: "${rm}"\nCheck the Blogger dashboard and Gmail right away.` };
      if (r.status >= 400) throw new Error('HTTP ' + r.status);
      if (body.length < 500) throw new Error('page is almost empty');
      return { ok: true };
    } catch (e) {
      last = e.name === 'AbortError' ? 'timeout (20 sec)' : String(e.message || e);
      if (t < 3) await sleep(30000);
    }
  }
  return { ok: false, reason: last };
}

// ---------------- 2. SSL expiry ----------------
function sslExpiry(host) {
  return new Promise((resolve, reject) => {
    const s = tls.connect(443, host, { servername: host, timeout: 15000, rejectUnauthorized: false }, () => {
      const c = s.getPeerCertificate();
      const authErr = s.authorized ? '' : String(s.authorizationError || '');
      s.end();
      resolve(c && c.valid_to ? { date: new Date(c.valid_to), authErr } : null);
    });
    s.on('error', reject);
    s.on('timeout', () => { s.destroy(); reject(new Error('timeout')); });
  });
}

// ---------------- 3. Domain expiry (RDAP) ----------------
function apexDomain(host) {
  const p = bare(host).split('.');
  if (p.length >= 3 && /^(com|net|org|edu|gov|co|ac)$/.test(p[p.length - 2]) && p[p.length - 1].length === 2) return p.slice(-3).join('.');
  return p.slice(-2).join('.');
}
async function domainExpiry(host) {
  const r = await fetchT('https://rdap.org/domain/' + apexDomain(host), { redirect: 'follow', headers: { Accept: 'application/rdap+json, application/json' } }, 25000);
  if (!r.ok) throw new Error('RDAP HTTP ' + r.status);
  const j = await r.json();
  const ev = (j.events || []).find((e) => /expiration/i.test(e.eventAction || ''));
  return ev && ev.eventDate ? new Date(ev.eventDate) : null;
}

async function expiryAlert(st, key, name, date, thresholds) {
  const left = Math.ceil((date.getTime() - Date.now()) / DAY);
  const iso = date.toISOString().slice(0, 10);
  const rec = st[key] || {};
  if (rec.date !== iso) {
    if (rec.date && rec.date < iso) await notify(`${name} renewed`, `New expiry: ${iso} (${left} days left)`, { tags: 'white_check_mark', priority: 'low' });
    st[key] = { date: iso, lastTh: 9999 };
  }
  const th = thresholds.filter((t) => left <= t).sort((a, b) => a - b)[0];
  if (th !== undefined && th < st[key].lastTh) {
    const expired = left <= 0;
    const ok = await notify(expired ? `${name} has EXPIRED!` : `${name} expires in ${left} days`,
      `Expiry date: ${iso}\n${expired ? 'Renew right away or the site will go down.' : 'Renew it in time.'}`,
      { tags: expired ? 'rotating_light' : 'warning', priority: (left <= 3 ? 'urgent' : 'high') });
    if (ok) st[key].lastTh = th;
  }
  return left;
}

// ---------------- 4. All published posts ----------------
async function allPosts() {
  const out = {};
  let start = 1;
  for (let page = 0; page < 200; page++) {
    const url = `${BLOG_URL}/feeds/posts/summary?alt=json&max-results=150&start-index=${start}&_=${Date.now()}`;
    let f = null;
    for (let t = 1; t <= 3; t++) {
      try {
        const r = await fetchT(url, { headers: { 'User-Agent': UA } }, 30000);
        if (!r.ok) throw new Error('feed HTTP ' + r.status);
        f = (await r.json()).feed || {};
        break;
      } catch (e) { if (t === 3) throw e; await sleep(5000); }
    }
    const ents = f.entry || [];
    for (const e of ents) {
      const id = String((e.id && e.id.$t) || '').split('post-').pop();
      if (!id) continue;
      const alt = (e.link || []).find((l) => l.rel === 'alternate');
      out[id] = { t: String((e.title && e.title.$t) || '(no title)').slice(0, 150), u: alt ? alt.href : '' };
    }
    if (ents.length < 150) break;
    start += 150;
  }
  return out;
}

async function main() {
  if (!BLOG_URL) throw new Error('BLOG_URL secret missing');
  const host = new URL(BLOG_URL).hostname;
  admin.initializeApp({
    credential: admin.credential.cert(JSON.parse(ENV.FIREBASE_SERVICE_ACCOUNT)),
    databaseURL: ENV.FIREBASE_DB_URL
  });
  const M = admin.database().ref('monitor');
  const st = (await M.child('state').get()).val() || {};
  const firstRun = !st.started;
  const summary = [];

  // ---- 1. site ----
  const site = await checkSite(host);
  if (!site.ok) {
    if (!st.downSince) {
      st.downSince = Date.now(); st.downNotified = Date.now();
      await notify('Site is DOWN!', `${BLOG_URL}\n${site.reason}`, { tags: 'rotating_light', priority: 'urgent', click: BLOG_URL });
    } else if (Date.now() - st.downNotified > 6 * HOUR) {
      const h = Math.round((Date.now() - st.downSince) / HOUR);
      await notify('Site is still down', `Down for ${h} hours\n${site.reason}`, { tags: 'rotating_light', priority: 'high', click: BLOG_URL });
      st.downNotified = Date.now();
    }
    console.log('SITE DOWN:', site.reason);
  } else {
    if (st.downSince) {
      const m = Math.max(1, Math.round((Date.now() - st.downSince) / 60000));
      await notify('Site is back up', `It was down for about ${m} minutes.`, { tags: 'white_check_mark' });
      st.downSince = 0; st.downNotified = 0;
    }
    console.log('Site OK');
    summary.push('Site: up');
  }

  // ---- 2. SSL ----
  try {
    const ssl = await sslExpiry(host);
    if (ssl) {
      const d = await expiryAlert(st, 'ssl', 'SSL certificate', ssl.date, [10, 3, 1]);
      summary.push(`SSL: ${d} days left`); console.log('SSL days left', d);
      if (d > 0 && ssl.authErr && !/EXPIRED/i.test(ssl.authErr)) {
        const today = new Date(Date.now() + 5 * HOUR).toISOString().slice(0, 10);
        if (st.sslErrDay !== today) {
          await notify('SSL certificate problem', `${host}: ${ssl.authErr}\nBrowsers may show "Not secure". Check Blogger > Settings > HTTPS.`, { tags: 'warning', priority: 'high' });
          st.sslErrDay = today;
        }
      }
    }
  } catch (e) { console.log('SSL check error:', e.message); }

  // ---- 3. Domain ----
  if (!/\.blogspot\.com$/i.test(host)) {
    try {
      const exp = await domainExpiry(host);
      if (exp) { const d = await expiryAlert(st, 'domain', 'Domain', exp, [30, 14, 7, 3, 1]); summary.push(`Domain: ${d} days left`); console.log('Domain days left', d); }
      else throw new Error('expiry date not found');
    } catch (e) {
      console.log('Domain check error:', e.message);
      if (!st.rdapWarned) {
        await notify('Could not check domain expiry automatically',
          `The expiry date for ${apexDomain(host)} could not be found online (${e.message}). Check it on your registrar's website and keep a reminder.`, { tags: 'information_source', priority: 'low' });
        st.rdapWarned = 1;
      }
    }
  }

  // ---- 4. Posts (only when site is up) ----
  if (site.ok) {
    try {
      const now = await allPosts();
      const prev = (await M.child('posts').get()).val();
      const n = Object.keys(now).length;
      if (!prev) {
        await M.child('posts').set(now);
        console.log('Post list saved for the first time:', n);
      } else {
        const prevN = Object.keys(prev).length;
        const missing = Object.keys(prev).filter((id) => !now[id]);
        if (missing.length > 5 && n < prevN * 0.5) {
          if (!st.massWarned || Date.now() - st.massWarned > 6 * HOUR) {
            await notify('Far fewer posts showing on the site!',
              `There were ${prevN} posts, now only ${n} are visible.\nCheck the Blogger dashboard and Gmail right away.`, { tags: 'rotating_light', priority: 'urgent' });
            st.massWarned = Date.now();
          }
        } else {
          st.massWarned = 0;
          let ok = true;
          if (missing.length) {
            ok = await notify(`${missing.length} post${missing.length > 1 ? 's' : ''} removed from the site`,
              missing.slice(0, MAX_LIST).map((id) => `• ${prev[id].t}\n  ${prev[id].u}`).join('\n') +
              (missing.length > MAX_LIST ? `\n... and ${missing.length - MAX_LIST} more posts` : '') +
              '\n\nIf you did not draft or delete them yourself, check the Blogger dashboard and Gmail.',
              { tags: 'rotating_light', priority: 'high', click: (prev[missing[0]] || {}).u || BLOG_URL });
          }
          if (ok) await M.child('posts').set(now);
        }
        console.log(`Posts: ${n} (before ${prevN}), missing: ${missing.length}`);
      }
      summary.push(`Posts: ${n}`);
    } catch (e) { console.log('Post check error:', e.message); }
  }

  if (firstRun) {
    await notify('Site monitor is active', summary.join('\n') + '\n\nChecking every hour from now on.', { tags: 'white_check_mark' });
    st.started = Date.now();
  }
  st.lastRun = Date.now();
  await M.child('state').set(st);
}

main().then(() => process.exit(0)).catch(async (e) => {
  console.error(e);
  await notify('Site monitor FAILED', String(e.message || e), { tags: 'x', priority: 'high' });
  process.exit(1);
});
