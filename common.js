/* Partagé entre l'appli (index.html) et la page de partage (share.html). */
'use strict';

// Dépôt GitHub : déduit de l'adresse (xxx.github.io/<dépôt>/), sinon valeurs de test locales.
const REPO = (() => {
  if (location.hostname.endsWith('.github.io')) {
    return { owner: location.hostname.split('.')[0], name: location.pathname.split('/').filter(Boolean)[0] || '' };
  }
  return { owner: 'neocpt', name: 'recettes' };
})();
const API = `https://api.github.com/repos/${REPO.owner}/${REPO.name}`;
const ON_GITHUB = location.hostname.endsWith('.github.io');

// ---- réglages (stockés sur le téléphone)
const DEFAULT_BASICS = ['sel', 'poivre', 'eau', 'huile', 'sucre', 'farine'];
const store = {
  get(k, def) { try { const v = localStorage.getItem('recettes.' + k); return v == null ? def : JSON.parse(v); } catch { return def; } },
  set(k, v) { try { localStorage.setItem('recettes.' + k, JSON.stringify(v)); } catch { /* stockage indisponible */ } },
};
// Dans l'appli Android, prénom et code sont gardés par l'appli (window.Appli), qui s'en sert aussi pour les partages.
const cfg = () => ({ prenom: '', token: '', basiques: DEFAULT_BASICS, ...store.get('cfg', {}), ...(window.Appli ? JSON.parse(Appli.reglages()) : {}) });
const saveCfg = (patch) => {
  const { prenom, token, ...reste } = { ...cfg(), ...patch };
  if (window.Appli) Appli.enregistrer(prenom, token);
  store.set('cfg', window.Appli ? reste : { ...reste, prenom, token });
};

// Nettoie un code collé (espaces, retours à la ligne, « Bearer » en trop).
const cleanToken = (t) => String(t || '').replace(/^\s*bearer\s+/i, '').replace(/\s+/g, '');

// Vérifie le code d'accès auprès de GitHub et renvoie un message lisible.
async function checkToken(token) {
  if (!/^(github_pat_|ghp_)/.test(token)) return "✗ Le code doit commencer par github_pat_ : copie-le en entier";
  try {
    const r = await fetch(`${API}/issues?per_page=1`, { headers: { Authorization: `Bearer ${token}`, Accept: 'application/vnd.github+json' }, cache: 'no-store' });
    if (r.ok) return "✓ Code d'accès valide";
    if (r.status === 401) return "✗ Code refusé par GitHub : il est incomplet ou mal copié";
    if (r.headers.get('x-ratelimit-remaining') === '0') return '✗ GitHub limite les vérifications, réessaie dans quelques minutes';
    if (r.status === 403 || r.status === 404) return "✗ Ce code n'a pas accès au dépôt recettes";
    return `✗ GitHub a répondu ${r.status}`;
  } catch { return '✗ Pas de connexion internet'; }
}

// ---- liens vidéo
const VIDEO_RE = /https?:\/\/(?:www\.|m\.)?(?:instagram\.com\/(?:[\w.]+\/)?(?:p|reels?|tv)\/[\w-]+|tiktokv?\.com\/[^\s"'<>]*?(?:video|share\/video)\/\d+|(?:vm|vt)\.tiktok\.com\/[\w-]+|tiktok\.com\/t\/[\w-]+)[^\s"'<>]*/gi;
const findVideoUrls = (text) => [...new Set((String(text || '').match(VIDEO_RE) || []).map((u) => u.replace(/[).,;]+$/, '')))];

// Vidéos en priorité, sinon la première adresse trouvée (Marmiton, blog…).
const findLinks = (text) => {
  const videos = findVideoUrls(text);
  return videos.length ? videos : (String(text || '').match(/https?:\/\/[^\s"'<>]+/i) || []).slice(0, 1).map((u) => u.replace(/[).,;]+$/, ''));
};

// ---- envoi d'une demande (= une issue GitHub, traitée automatiquement par le robot)
const sendCommand = (title, body) => sendRaw(`[recette] ${title}`, body);

const sendRaw = (title, body) => callApi('POST', '/issues', { title, body });

async function callApi(method, path, data) {
  const token = cleanToken(cfg().token);
  if (!token) throw new Error("Ajoute d'abord ton code d'accès dans les réglages ⚙️");
  const r = await fetch(API + path, {
    method,
    headers: { Authorization: `Bearer ${token}`, Accept: 'application/vnd.github+json', 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
  if (r.status === 401 || r.status === 403 || r.status === 404) throw new Error("Code d'accès refusé : vérifie-le dans les réglages ⚙️");
  if (!r.ok) throw new Error(`GitHub a répondu ${r.status}, réessaie dans un moment`);
  return r.json();
}

const addUrls = (urls, par) => sendCommand(urls.length > 1 ? `import (${urls.length})` : 'ajout', `par: ${par}\n${urls.join('\n')}`);

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

// ---- photos : réduites sur le téléphone, puis déposées en morceaux (un commentaire GitHub = 65 000 caractères max)
const MAX_PHOTOS = 4;
const PART = 60000;

async function photoToBase64(file, max = 1600, qualite = 0.65) {
  let img;
  try { img = await createImageBitmap(file); } catch { throw new Error('Cette image ne peut pas être lue (essaie en JPG)'); }
  const k = Math.min(1, max / Math.max(img.width, img.height));
  const c = document.createElement('canvas');
  c.width = Math.round(img.width * k);
  c.height = Math.round(img.height * k);
  const x = c.getContext('2d');
  x.fillStyle = '#fff'; // fond des PNG transparents
  x.fillRect(0, 0, c.width, c.height);
  x.drawImage(img, 0, 0, c.width, c.height);
  return c.toDataURL('image/jpeg', qualite).split(',')[1];
}

// Les photos vont dans une demande « [photo] » que le robot ignore ; la vraie demande part
// en dernier, quand tout est arrivé. Le robot efface les photos après lecture.
async function sendPhotos(files, par) {
  const photos = [];
  for (const f of files) photos.push(await photoToBase64(f));
  return sendWithPhotos(photos, 'photo', { action: 'photo', par });
}

async function sendWithPhotos(photos, title, cmd) {
  const { number } = await callApi('POST', '/issues', { title: '[photo] données', body: 'Photos en attente de lecture.' });
  try {
    for (const [i, data] of photos.entries()) {
      const total = Math.ceil(data.length / PART);
      for (let j = 0; j < total; j += 1) {
        await callApi('POST', `/issues/${number}/comments`, { body: `photo ${i + 1}/${photos.length} ${j + 1}/${total}\n${data.slice(j * PART, (j + 1) * PART)}` });
      }
    }
    return await sendCommand(title, JSON.stringify({ ...cmd, source: number }));
  } catch (e) {
    callApi('PATCH', `/issues/${number}`, { state: 'closed' }).catch(() => {});
    throw e;
  }
}
