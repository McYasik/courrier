/* Courrier : interface. Vanilla JS, sans dépendance.
   Tout contenu venant d'un mail passe par des nœuds texte (fonctions h et fill) : jamais
   d'innerHTML sur des données. Le corps HTML d'un mail s'affiche dans un iframe isolé, servi
   assaini par le serveur. */
'use strict';

// --- Outils DOM -----------------------------------------------------------------------------

/** Enfants acceptés partout : tableaux aplatis, null/false ignorés, texte en nœud texte. */
function noeuds(children) {
  return children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false)
    .map((c) => (c instanceof Node ? c : document.createTextNode(String(c))));
}

/** Crée un élément. props : class, text, style, attributs, propriétés (checked…) et on<Événement>. */
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === 'class') el.className = value;
    // Styles par CSSOM : la CSP de la page interdit les attributs style écrits en dur.
    else if (key === 'style') el.style.cssText = value;
    else if (key === 'text') el.textContent = value;
    else if (key.startsWith('on')) el.addEventListener(key.slice(2).toLowerCase(), value);
    else if (key in el && typeof value !== 'string') el[key] = value;
    else el.setAttribute(key, value === true ? '' : value);
  }
  el.append(...noeuds(children));
  return el;
}

/** Remplace le contenu d'un élément (replaceChildren n'aplatit pas les tableaux et écrit « null »). */
function fill(el, ...children) {
  el.replaceChildren(...noeuds(children));
  return el;
}

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const etroit = () => matchMedia('(max-width: 48rem)').matches;

async function get(path, params = {}) {
  const url = new URL(path, location.origin);
  for (const [k, v] of Object.entries(params)) if (v !== '' && v !== undefined && v !== null) url.searchParams.set(k, v);
  const response = await fetch(url);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || response.statusText);
  return data;
}

/** Écriture : l'en-tête X-Courrier et le corps JSON sont exigés par le serveur (anti-CSRF). */
async function post(path, body = {}) {
  const response = await fetch(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Courrier': '1' }, body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || response.statusText);
  return data;
}

// --- Formats --------------------------------------------------------------------------------

const MOIS = ['janv.', 'févr.', 'mars', 'avr.', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.'];
/** Date courte de liste : l'heure aujourd'hui, le jour cette année, la date complète sinon. */
function dateCourte(iso) {
  if (!iso) return '';
  const d = new Date(iso), now = new Date();
  if (d.toDateString() === now.toDateString()) return d.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
  if (d.getFullYear() === now.getFullYear()) return `${d.getDate()} ${MOIS[d.getMonth()]}`;
  return d.toLocaleDateString('fr-FR');
}
function dateLongue(iso) {
  if (!iso) return 'date inconnue';
  return new Date(iso).toLocaleString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}
function taille(octets) {
  if (octets < 1024) return `${octets} o`;
  if (octets < 1048576) return `${(octets / 1024).toLocaleString('fr-FR', { maximumFractionDigits: 0 })} Ko`;
  return `${(octets / 1048576).toLocaleString('fr-FR', { maximumFractionDigits: 1 })} Mo`;
}
const pluriel = (n, un, plusieurs) => `${Number(n).toLocaleString('fr-FR')} ${n > 1 ? plusieurs : un}`;
const nomPersonne = (nom, adresse) => nom || adresse || 'inconnu';
const sansPrefixe = (objet) => (objet || '').replace(/^((re|tr|fw|fwd|réf|ref)\s*:\s*)+/i, '') || '(sans objet)';
const VISIBLES = /^(image\/(png|jpe?g|gif|webp|bmp)|application\/pdf|text\/plain|text\/csv)$/;

// --- Annonces et notifications --------------------------------------------------------------

/** Annonce aux lecteurs d'écran, sans déplacer le focus. */
function annoncer(texte, zone = $('#direct')) {
  zone.textContent = '';
  setTimeout(() => { zone.textContent = texte; }, 50);
}

/** Notification. Avec une action (Annuler), elle reste jusqu'à fermeture : l'utilisateur au
    clavier doit avoir le temps de l'atteindre (ou d'utiliser Ctrl+Z). Sans action, elle part
    après quelques secondes, sauf si la souris ou le focus est dessus. Trois au plus. */
function toast(texte, action) {
  const fermer = () => el.remove();
  const el = h('div', { class: 'toast' }, h('p', { text: texte }),
    action && h('button', { type: 'button', class: 'bouton petit', text: action.label, onclick: async () => { fermer(); await action.run(); } }),
    h('button', { type: 'button', class: 'bouton petit', 'aria-label': 'Fermer la notification', onclick: fermer }, h('span', { 'aria-hidden': 'true', text: '×' })));
  const pile = $('#toasts');
  pile.append(el);
  while (pile.children.length > 3) pile.firstElementChild.remove();
  annoncer(texte);
  if (!action) {
    const armer = () => setTimeout(() => (el.matches(':hover, :focus-within') ? armer() : fermer()), 7000);
    armer();
  }
}

function erreur(e) {
  console.error(e);
  toast(`Erreur : ${e.message || e}`);
}

// --- Focus ----------------------------------------------------------------------------------
// Un nouveau rendu détruit souvent l'élément qui avait le focus. On retient de quoi le retrouver
// (id, data-focus ou ligne de liste) et on le rend après coup, à défaut à un repli donné.

function memoFocus() {
  const a = document.activeElement;
  if (!a || a === document.body) return null;
  return { id: a.id || null, focus: a.dataset?.focus || null, cle: a.closest('.ligne')?.dataset.cle || null, coche: a.type === 'checkbox' };
}

function rendreFocus(memo, repli) {
  const actif = document.activeElement;
  if (actif && actif !== document.body && actif.isConnected) return;
  let el = null;
  if (memo) {
    el = (memo.id && document.getElementById(memo.id))
      || (memo.focus && $(`[data-focus="${CSS.escape(memo.focus)}"]`))
      || (memo.cle && $(`.ligne[data-cle="${CSS.escape(memo.cle)}"] ${memo.coche ? 'input' : '.ouvrir'}`));
  }
  if (!el && memo) el = typeof repli === 'string' ? $(repli) : repli;
  el?.focus();
}

// --- État -----------------------------------------------------------------------------------

const S = {
  folders: [], stats: {}, q: '', vue: '', route: {}, annulation: null, avantRecherche: null,
  liste: { cle: '', items: [], total: 0, selection: new Set() },
  dossier: { grouped: localStorage.getItem('courrier.grouped') === '1', sort: 'recent', filters: new Set() },
  conv: { cle: '', items: [], total: 0, filters: new Set() },
  pj: { kind: '', inline: false, folder: 'all', items: [], total: 0 },
};

const folderById = (id) => S.folders.find((f) => String(f.id) === String(id));
const roleId = (role) => S.folders.find((f) => f.role === role)?.id;
const dossierNom = (id) => (id === 'all' ? 'Tous les mails' : id === 'starred' ? 'Suivis' : folderById(id)?.name || 'Dossier');
const dansCorbeille = () => String(S.route.dossier) === String(roleId('trash'));

/** Chemin complet d'un dossier (« Projets / Orion »), lisible sans indentation. */
function chemin(f) {
  const noms = [];
  for (let d = f; d; d = d.parent_id ? folderById(d.parent_id) : null) noms.unshift(d.name);
  return noms.join(' / ');
}

async function chargerEtat() {
  const data = await get('/api/state');
  S.folders = data.folders;
  S.stats = data.stats;
}

/** Dossiers dans l'ordre d'affichage : spéciaux, arbre des dossiers perso, corbeille. */
function dossiersOrdonnes() {
  const special = ['inbox', 'sent', 'archive'].map((r) => S.folders.find((f) => f.role === r)).filter(Boolean);
  const perso = [];
  const visiter = (parent, profondeur) => {
    S.folders.filter((f) => !f.role && (f.parent_id ?? null) === parent)
      .sort((a, b) => a.name.localeCompare(b.name, 'fr'))
      .forEach((f) => { perso.push({ ...f, profondeur }); visiter(f.id, profondeur + 1); });
  };
  visiter(null, 0);
  return { special: special.map((f) => ({ ...f, profondeur: 0 })), perso, corbeille: S.folders.find((f) => f.role === 'trash') };
}
const tousLesDossiers = () => { const o = dossiersOrdonnes(); return [...o.special, ...o.perso, o.corbeille].filter(Boolean); };

// --- Routage --------------------------------------------------------------------------------
// #/dossiers/<dossier>[/m/<mail>|/c/<conversation>]  #/conversations[/<conversation>[/<mail>]]  #/pieces-jointes

function lireRoute() {
  const parts = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean);
  const vue = parts[0] || 'dossiers';
  if (vue === 'conversations') return { vue, fil: parts[1] || null, cible: parts[2] || null };
  if (vue === 'pieces-jointes') return { vue };
  return { vue: 'dossiers', dossier: parts[1] || String(roleId('inbox')), type: parts[2] || null, id: parts[3] || null };
}
const aller = (hash) => { if (location.hash !== hash) location.hash = hash; else afficher(); };

async function afficher() {
  const memo = memoFocus();
  const route = lireRoute();
  const changeVue = route.vue !== S.vue;
  S.route = route;
  $$('.vues a').forEach((a) => (a.dataset.vue === route.vue ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current')));
  try {
    if (route.vue === 'dossiers') await vueDossiers(route, changeVue);
    else if (route.vue === 'conversations') await vueConversations(route, changeVue);
    else await vuePJ(changeVue);
  } catch (e) { erreur(e); }
  S.vue = route.vue;
  rendreFocus(memo, route.vue === 'pieces-jointes' ? '#titre-pj' : '#titre-liste');
}

function titrePage(...morceaux) {
  document.title = [...morceaux.filter(Boolean), 'Courrier'].join(' · ');
}

// --- Vue Dossiers ---------------------------------------------------------------------------

function arbre() {
  const { special, perso, corbeille } = dossiersOrdonnes();
  const courant = String(S.route.dossier);
  const lien = (id, nom, nb, profondeur = 0) => {
    const a = h('a', {
      class: 'dossier', href: `#/dossiers/${id}`, 'data-focus': `dossier-${id}`, 'aria-current': String(id) === courant ? 'page' : null,
      style: profondeur ? `padding-left:${0.6 + profondeur}rem` : null,
    }, h('span', { class: 'nom', text: nom }), nb ? h('span', { class: 'nb' }, h('span', { class: 'vc', text: ', ' }), nb.toLocaleString('fr-FR'), h('span', { class: 'vc', text: nb > 1 ? ' mails' : ' mail' })) : null);
    if (typeof id === 'number') cibleDepot(a, id);
    return h('li', {}, a);
  };
  const hors = S.folders.filter((f) => f.role !== 'trash');
  return h('nav', { class: 'colonne arbre-col arbre', 'aria-label': 'Dossiers' },
    h('h2', { text: 'Raccourcis' }),
    h('ul', {}, lien('all', 'Tous les mails', hors.reduce((s, f) => s + f.total, 0)), lien('starred', 'Suivis', hors.reduce((s, f) => s + f.starred, 0))),
    h('h2', { text: 'Dossiers' }),
    h('ul', {}, special.map((f) => lien(f.id, f.name, f.total)), perso.map((f) => lien(f.id, f.name, f.total, f.profondeur)),
      corbeille && lien(corbeille.id, corbeille.name, corbeille.total)),
    h('button', { type: 'button', class: 'bouton ajout', 'data-focus': 'nouveau-dossier', onclick: () => dialogueDossier(null) },
      h('span', { 'aria-hidden': 'true', text: '+ ' }), 'Nouveau dossier'));
}

/** Choix du dossier quand l'arbre est masqué (écran étroit, zoom) : on choisit puis on valide,
    pour ne pas changer de dossier à chaque flèche dans la liste déroulante. */
function choixDossierMobile() {
  const select = h('select', { id: 'dossier-mobile' },
    h('option', { value: 'all', text: 'Tous les mails' }), h('option', { value: 'starred', text: 'Suivis' }),
    tousLesDossiers().map((f) => h('option', { value: f.id, text: `${chemin(f)} (${f.total})` })));
  select.value = String(S.route.dossier);
  return h('div', { class: 'rangee choix-dossier-mobile' },
    h('label', { for: 'dossier-mobile', text: 'Dossier' }), select,
    h('button', { type: 'button', class: 'bouton petit', text: 'Ouvrir', onclick: () => aller(`#/dossiers/${select.value}`) }),
    h('button', { type: 'button', class: 'bouton petit', text: 'Nouveau dossier', onclick: () => dialogueDossier(null) }));
}

const cleListe = () => JSON.stringify([S.route.dossier, S.q, S.dossier.grouped, S.dossier.sort, [...S.dossier.filters]]);

async function vueDossiers(route, changeVue) {
  let cadre = $('.cadre.dossiers');
  if (changeVue || !cadre || cadre.dataset.dossier !== String(route.dossier)) {
    cadre = h('div', { class: 'cadre dossiers', 'data-dossier': route.dossier },
      arbre(), h('section', { class: 'colonne liste-col', 'aria-labelledby': 'titre-liste' }),
      h('section', { class: 'colonne lecture', 'aria-label': 'Lecture' }));
    fill($('#contenu'), cadre);
    S.liste.cle = '';
  }
  if (cleListe() !== S.liste.cle) {
    if (S.liste.cle && JSON.parse(S.liste.cle)[0] !== route.dossier) S.liste.selection.clear();
    await chargerListe(true);
    S.liste.cle = cleListe();
  }
  marquerOuverte();
  cadre.dataset.panneau = route.type ? 'lecture' : 'liste';
  const lecture = $('.lecture', cadre);
  if (route.type === 'm') await lireMail(lecture, Number(route.id));
  else if (route.type === 'c') await lireFil(lecture, Number(route.id), { portee: route.dossier });
  else {
    fill(lecture, h('p', { class: 'vide', text: S.liste.total ? 'Choisissez un mail dans la liste.' : '' }));
    titrePage(dossierNom(route.dossier));
  }
}

async function chargerListe(reset) {
  const r = S.route;
  const data = await get('/api/messages', {
    folder: r.dossier, q: S.q, f: [...S.dossier.filters].join(','), sort: S.dossier.sort,
    grouped: S.dossier.grouped ? '1' : '', offset: reset ? 0 : S.liste.items.length,
  });
  S.liste.items = reset ? data.items : S.liste.items.concat(data.items);
  S.liste.total = data.total;
  dessinerListe(reset ? 0 : S.liste.items.length - data.items.length);
}

/** Clé de sélection : m:<mail> en liste simple, c:<conversation> en liste groupée. */
const cleItem = (item) => (S.dossier.grouped && S.route.vue === 'dossiers' ? `c:${item.thread_id}` : `m:${item.id}`);

function avisRecherche(effacer) {
  if (!S.q) return null;
  const avant = S.avantRecherche;
  return h('div', { class: 'avis' },
    h('span', {}, 'Recherche : « ', h('strong', { text: S.q }), ' »'),
    S.route.vue === 'dossiers' && avant && String(S.route.dossier) === 'all'
      && h('button', { type: 'button', class: 'lien', text: `Seulement dans « ${dossierNom(avant)} »`, onclick: () => aller(`#/dossiers/${avant}`) }),
    S.route.vue === 'dossiers' && !['all', 'starred'].includes(String(S.route.dossier))
      && h('button', { type: 'button', class: 'lien', text: 'Chercher dans tous les dossiers', onclick: () => aller('#/dossiers/all') }),
    h('button', { type: 'button', class: 'lien', 'data-focus': 'effacer-recherche', text: 'Effacer la recherche', onclick: effacer }));
}

function effacerRecherche() {
  S.q = '';
  $('#q').value = '';
  const avant = S.avantRecherche;
  S.avantRecherche = null;
  if (S.route.vue === 'dossiers' && avant && String(S.route.dossier) === 'all') aller(`#/dossiers/${avant}`);
  else afficher();
}

function enteteListe() {
  const r = S.route;
  const groupe = S.dossier.grouped;
  const dossier = folderById(r.dossier);
  const titre = h('h1', { id: 'titre-liste', tabindex: '-1' }, dossierNom(r.dossier), ' ',
    h('span', { class: 'compte', text: pluriel(S.liste.total, groupe ? 'conversation' : 'mail', groupe ? 'conversations' : 'mails') }));
  const tri = h('select', { id: 'tri', onchange: (e) => { S.dossier.sort = e.target.value; afficher(); } },
    h('option', { value: 'recent', text: 'Plus récents' }), h('option', { value: 'ancien', text: 'Plus anciens' }),
    !groupe && h('option', { value: 'expediteur', text: 'Expéditeur' }), !groupe && h('option', { value: 'objet', text: 'Objet' }));
  tri.value = groupe && !['recent', 'ancien'].includes(S.dossier.sort) ? 'recent' : S.dossier.sort;
  const grouper = h('input', { type: 'checkbox', id: 'grouper', checked: groupe, onchange: (e) => {
    S.dossier.grouped = e.target.checked;
    S.liste.selection.clear();
    localStorage.setItem('courrier.grouped', e.target.checked ? '1' : '0');
    aller(`#/dossiers/${S.route.dossier}`);
  } });
  const filtre = (cle, texte) => h('button', { type: 'button', class: 'bouton petit', 'data-focus': `filtre-${cle}`, 'aria-pressed': String(S.dossier.filters.has(cle)), text: texte,
    onclick: () => { S.dossier.filters.has(cle) ? S.dossier.filters.delete(cle) : S.dossier.filters.add(cle); afficher(); } });
  const toutCocher = h('input', { type: 'checkbox', id: 'tout', onchange: (e) => {
    S.liste.items.forEach((i) => (e.target.checked ? S.liste.selection.add(cleItem(i)) : S.liste.selection.delete(cleItem(i))));
    majSelection(true);
  } });
  return h('div', { class: 'tete' }, choixDossierMobile(), titre,
    (dossier && !dossier.role || dansCorbeille() && S.liste.total > 0) && h('div', { class: 'rangee' },
      dossier && !dossier.role && h('button', { type: 'button', class: 'bouton petit', 'data-focus': 'gerer-dossier', text: 'Gérer le dossier', onclick: () => dialogueDossier(dossier) }),
      dansCorbeille() && S.liste.total > 0 && h('button', { type: 'button', class: 'bouton petit danger', text: 'Vider la corbeille', onclick: viderCorbeille })),
    avisRecherche(effacerRecherche),
    h('div', { class: 'rangee' },
      h('label', { for: 'tout' }, toutCocher, `Tout sélectionner (${pluriel(S.liste.items.length, 'affiché', 'affichés')})`),
      h('label', { for: 'grouper' }, grouper, 'Grouper par conversation')),
    h('div', { class: 'rangee' },
      h('div', { class: 'rangee', role: 'group', 'aria-label': 'Filtres' }, filtre('pj', 'Avec pièces jointes'), filtre('moi', 'Envoyés par moi'), filtre('suivi', 'Suivis')),
      h('label', { for: 'tri', class: 'tri' }, 'Trier', tri)),
    h('p', { id: 'aide-liste', class: 'vc', text: 'Flèches haut et bas pour passer d\'un mail à l\'autre, Suppr pour la corbeille, Ctrl+Z pour annuler.' }));
}

/** Ligne de liste. Le lien étiré couvre la ligne ; son nom se limite à qui, quand et l'objet ;
    aperçu et marques sont annoncés en description. */
function ligneListe({ cle, href, qui, date, objet, apercu, badges, selection }) {
  const id = cle.replace(':', '-');
  const coche = selection && h('input', { type: 'checkbox', checked: S.liste.selection.has(cle),
    'aria-label': `Sélectionner : ${objet}, ${qui}, ${dateCourte(date)}`,
    onchange: (e) => { e.target.checked ? S.liste.selection.add(cle) : S.liste.selection.delete(cle); majSelection(true); } });
  const li = h('li', { class: 'ligne' + (S.liste.selection.has(cle) ? ' cochee' : ''), 'data-cle': cle, draggable: selection ? 'true' : null },
    h('span', { class: 'coche' }, coche),
    h('div', { class: 'ligne-corps' },
      h('a', { class: 'ouvrir', href, 'aria-describedby': `ap-${id} mq-${id}` },
        h('span', { class: 'l1' }, h('span', { class: 'qui', text: qui }),
          h('span', { class: 'quand' }, h('span', { 'aria-hidden': 'true', text: dateCourte(date) }), h('span', { class: 'vc', text: `, ${dateLongue(date)}` }))),
        h('span', { class: 'objet' }, h('span', { class: 'vc', text: ', ' }), objet)),
      h('div', { class: 'apercu', id: `ap-${id}`, text: apercu || '' }),
      // Seuls les badges réels : un compteur à 0 (x && badge) ne doit pas s'écrire « 0 ».
      h('div', { class: 'marques', id: `mq-${id}` }, badges.filter((b) => b instanceof Node))));
  if (selection) {
    li.addEventListener('dragstart', (e) => {
      const cles = S.liste.selection.has(cle) ? [...S.liste.selection] : [cle];
      e.dataTransfer.setData('application/x-courrier', JSON.stringify(cles));
      e.dataTransfer.effectAllowed = 'move';
      li.classList.add('glisse');
    });
    li.addEventListener('dragend', () => li.classList.remove('glisse'));
  }
  return li;
}

const badge = (texte, classe = '') => h('span', { class: `badge ${classe}`, text: texte });

function ligne(item) {
  const cle = cleItem(item);
  const groupe = cle.startsWith('c:');
  const dossierCourant = String(S.route.dossier);
  const transversal = ['all', 'starred'].includes(dossierCourant);
  const destinataires = (item.to_list || []).map(([n, a]) => nomPersonne(n, a)).join(', ');
  let qui, href, badges;
  if (groupe) {
    qui = (item.people || []).slice(0, 3).join(', ') || nomPersonne(item.from_name, item.from_addr);
    href = `#/dossiers/${dossierCourant}/c/${item.thread_id}`;
    const ici = !transversal && item.matching < item.thread_count;
    badges = [
      item.thread_count > 1 && badge(ici ? `${item.matching} sur ${pluriel(item.thread_count, 'message', 'messages')} ici` : pluriel(item.thread_count, 'message', 'messages'), 'fil'),
      item.mine && badge('Vous avez répondu', 'moi'),
      item.thread_files && badge(pluriel(item.thread_files, 'pièce jointe', 'pièces jointes')),
      item.thread_starred && badge('Suivi', 'suivi'),
    ];
  } else {
    qui = item.from_me ? `À : ${destinataires || '(sans destinataire)'}` : nomPersonne(item.from_name, item.from_addr);
    href = `#/dossiers/${dossierCourant}/m/${item.id}`;
    badges = [
      item.from_me && item.folder_role !== 'sent' && badge('Envoyé', 'moi'),
      item.thread_count > 1 && badge(`Conversation : ${pluriel(item.thread_count, 'message', 'messages')}`, 'fil'),
      item.attach_count && badge(pluriel(item.attach_count, 'pièce jointe', 'pièces jointes')),
      item.starred && badge('Suivi', 'suivi'),
      transversal && badge(item.folder_name),
    ];
  }
  return ligneListe({ cle, href, qui, date: item.date, objet: groupe ? sansPrefixe(item.subject) : item.subject || '(sans objet)',
                      apercu: item.snippet, badges, selection: true });
}

function dessinerListe(depuis) {
  const col = $('.liste-col');
  if (!col) return;
  let ul = $('.liste', col);
  if (depuis === 0 || !ul) {
    ul = h('ul', { class: 'liste', 'aria-labelledby': 'titre-liste', 'aria-describedby': 'aide-liste', onkeydown: naviguerListe });
    fill(col, enteteListe(), ul, h('div', { class: 'plus', hidden: true }),
      h('div', { class: 'selection-barre', id: 'barre-selection', role: 'group', 'aria-label': 'Actions sur la sélection', hidden: true }));
  }
  S.liste.items.slice(depuis).forEach((item) => ul.append(ligne(item)));
  if (!S.liste.items.length) {
    ul.append(h('li', { class: 'vide', text: S.q || S.dossier.filters.size ? 'Aucun mail ne correspond.' : 'Ce dossier est vide.' }));
  }
  const plus = $('.plus', col);
  plus.hidden = S.liste.items.length >= S.liste.total;
  fill(plus, !plus.hidden && h('button', { type: 'button', class: 'bouton', 'data-focus': 'plus', onclick: async () => {
    const n = S.liste.items.length;
    await chargerListe(false);
    $$('.ligne .ouvrir', col)[n]?.focus();
  } }, `Afficher les suivants (${(S.liste.total - S.liste.items.length).toLocaleString('fr-FR')} restants)`));
  // Hauteur de l'en-tête collant : sert au défilement, pour qu'une ligne au focus ne passe pas dessous.
  col.style.setProperty('--tete-h', `${$('.tete', col).offsetHeight + 8}px`);
  majSelection(false);
}

/** Flèches haut et bas : passer d'un mail à l'autre (et l'ouvrir sur grand écran, où la liste
    reste visible). Suppr : mettre à la corbeille. */
function naviguerListe(e) {
  const liens = $$('.ligne .ouvrir', e.currentTarget);
  const i = liens.indexOf(document.activeElement);
  if (i < 0) return;
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Home' || e.key === 'End') {
    e.preventDefault();
    const j = e.key === 'Home' ? 0 : e.key === 'End' ? liens.length - 1 : Math.min(liens.length - 1, Math.max(0, i + (e.key === 'ArrowDown' ? 1 : -1)));
    liens[j].focus();
    if (!etroit()) aller(liens[j].getAttribute('href'));
  } else if (e.key === 'Delete' && S.route.vue === 'dossiers') {
    e.preventDefault();
    agir(dansCorbeille() ? 'supprimer-def' : 'corbeille', [document.activeElement.closest('.ligne').dataset.cle]);
  }
}

function marquerOuverte() {
  const r = S.route;
  const cle = r.vue === 'conversations' ? `c:${r.fil}` : r.type === 'm' ? `m:${r.id}` : r.type === 'c' ? `c:${r.id}` : '';
  for (const li of $$('.liste .ligne')) {
    const ouverte = li.dataset.cle === cle;
    li.classList.toggle('ouverte', ouverte);
    const a = $('.ouvrir', li);
    ouverte ? a.setAttribute('aria-current', 'true') : a.removeAttribute('aria-current');
  }
}

/** Barre d'actions de la sélection, collée en bas de la colonne : elle ne décale pas la liste. */
function majSelection(annonce) {
  const barre = $('#barre-selection');
  if (!barre) return;
  const n = S.liste.selection.size;
  for (const li of $$('.liste .ligne')) li.classList.toggle('cochee', S.liste.selection.has(li.dataset.cle));
  const tout = $('#tout');
  if (tout) {
    const visibles = S.liste.items.filter((i) => S.liste.selection.has(cleItem(i))).length;
    tout.checked = visibles > 0 && visibles === S.liste.items.length;
    tout.indeterminate = visibles > 0 && visibles < S.liste.items.length;
  }
  const etaitCachee = barre.hidden;
  barre.hidden = n === 0;
  if (!n) { fill(barre); if (annonce) annoncer('Sélection vide.'); return; }
  const cles = () => [...S.liste.selection];
  const bouton = (texte, action, classe = '') => h('button', { type: 'button', class: `bouton petit ${classe}`, 'data-focus': `sel-${action}`, text: texte, onclick: () => agir(action, cles()) });
  const portee = S.dossier.grouped && !['all', 'starred'].includes(String(S.route.dossier)) ? ` (leurs mails de « ${dossierNom(S.route.dossier)} »)` : '';
  const quoi = pluriel(n, S.dossier.grouped ? 'conversation' : 'mail', S.dossier.grouped ? 'conversations' : 'mails');
  fill(barre, h('strong', { text: `${quoi} sélectionné${n > 1 ? 's' : ''}${portee}` }),
    dansCorbeille()
      ? [bouton('Restaurer', 'restaurer'), bouton('Supprimer définitivement', 'supprimer-def', 'danger')]
      : [bouton('Déplacer…', 'deplacer'), bouton('Archiver', 'archiver'), bouton('Suivre', 'suivre'), bouton('Ne plus suivre', 'nepas-suivre'), bouton('Supprimer', 'corbeille', 'danger')],
    h('button', { type: 'button', class: 'bouton petit discret', text: 'Tout désélectionner', onclick: () => {
      S.liste.selection.clear();
      majSelection(true);
      $('#tout')?.focus();
    } }));
  if (annonce) annoncer(`${quoi} sélectionné${n > 1 ? 's' : ''}.${etaitCachee ? ' Actions disponibles en bas de la liste.' : ''}`);
}

/** Zone de dépôt du glisser-déposer : un dossier de l'arbre. Alternative clavier : « Déplacer… ». */
function cibleDepot(el, folderId) {
  el.addEventListener('dragover', (e) => {
    if (!e.dataTransfer.types.includes('application/x-courrier')) return;
    e.preventDefault();
    el.classList.add('cible');
  });
  el.addEventListener('dragleave', () => el.classList.remove('cible'));
  el.addEventListener('drop', (e) => {
    e.preventDefault();
    el.classList.remove('cible');
    const cles = JSON.parse(e.dataTransfer.getData('application/x-courrier') || '[]');
    if (cles.length) agir('deplacer', cles, folderId);
  });
}

// --- Actions --------------------------------------------------------------------------------

/** Cibles d'une action. Une conversation de la liste groupée d'un dossier ne vise que ses mails
    de ce dossier ; dans la vue Conversations ou « Tous les mails », toute la conversation. */
function cibles(cles, portee) {
  return {
    ids: cles.filter((c) => c.startsWith('m:')).map((c) => Number(c.slice(2))),
    threads: cles.filter((c) => c.startsWith('c:')).map((c) => Number(c.slice(2))),
    scope: portee ?? (S.route.vue === 'dossiers' ? S.route.dossier : null),
  };
}

/** Décrit ce qui est visé : l'objet s'il n'y a qu'un élément connu de la liste. */
function description(cles) {
  if (cles.length === 1) {
    const item = S.liste.items.find((i) => cleItem(i) === cles[0]) || S.conv.items.find((i) => `c:${i.thread_id}` === cles[0]);
    if (item) return `« ${sansPrefixe(item.subject)} »`;
    return cles[0].startsWith('c:') ? 'La conversation' : 'Le mail';
  }
  return pluriel(cles.length, 'élément', 'éléments');
}

async function agir(action, cles, dossierCible, portee) {
  try {
    const corps = cibles(cles, portee);
    const quoi = description(cles);
    const accord = cles.length > 1 ? 's' : '';
    // Ligne à viser si les éléments quittent la liste : la suivante non concernée, sinon la précédente.
    const lignes = $$('.liste .ligne').map((li) => li.dataset.cle);
    const premier = lignes.findIndex((c) => cles.includes(c));
    const apres = premier < 0 ? null : (lignes.slice(premier).find((c) => !cles.includes(c)) || lignes.slice(0, premier).reverse().find((c) => !cles.includes(c)));
    let reponse, message;
    if (action === 'deplacer') {
      const dest = dossierCible ?? await dialogueDeplacer(quoi);
      if (!dest) return;
      reponse = await post('/api/move', { ...corps, folder: dest });
      message = `${quoi} déplacé${accord} vers « ${folderById(dest)?.name || 'le dossier'} ».`;
    } else if (action === 'archiver') {
      reponse = await post('/api/archive', corps);
      message = `${quoi} archivé${accord}.`;
    } else if (action === 'corbeille') {
      reponse = await post('/api/trash', corps);
      message = `${quoi} mis à la corbeille.`;
    } else if (action === 'restaurer') {
      reponse = await post('/api/restore', corps);
      message = `${quoi} restauré${accord} dans son dossier d'origine.`;
    } else if (action === 'suivre' || action === 'nepas-suivre') {
      await post('/api/star', { ...corps, value: action === 'suivre' });
      message = action === 'suivre' ? `${quoi} marqué${accord} à suivre.` : `Suivi retiré : ${quoi}.`;
    } else if (action === 'supprimer-def') {
      const ok = await confirmer('Supprimer définitivement ?',
        `${quoi} quitte${cles.length > 1 ? 'nt' : ''} Courrier. Les fichiers .eml sont déplacés dans le dossier A_supprimer de votre dossier personnel : vous pourrez encore les récupérer tant que vous ne l'avez pas vidé.`,
        'Supprimer définitivement');
      if (!ok) return;
      const r = await post('/api/trash/empty', corps);
      message = `${pluriel(r.removed, 'mail retiré', 'mails retirés')}, fichiers déplacés dans ${r.to}.`;
    }
    if (action !== 'suivre' && action !== 'nepas-suivre') S.liste.selection.clear();
    const avant = reponse?.before;
    if (avant?.length) S.annulation = { items: avant, cles };
    await rafraichir(apres);
    toast(avant?.length ? `${message} Ctrl+Z pour annuler.` : message, avant?.length ? { label: 'Annuler', run: annuler } : null);
  } catch (e) { erreur(e); }
}

/** Annule le dernier rangement (bouton du toast ou Ctrl+Z) et remet le focus sur l'élément rétabli. */
async function annuler() {
  const a = S.annulation;
  if (!a) { toast('Rien à annuler.'); return; }
  S.annulation = null;
  try {
    await post('/api/place', { items: a.items });
    await rafraichir(null);
    const ligneRetablie = a.cles.map((c) => $(`.ligne[data-cle="${CSS.escape(c)}"] .ouvrir`)).find(Boolean);
    (ligneRetablie || $('#titre-liste') || $('#titre-lecture'))?.focus();
    toast('Action annulée.');
  } catch (e) { erreur(e); }
}

/** Recharge l'arbre, la liste et la lecture après une action. Si l'élément ouvert a quitté la
    liste, la lecture se ferme. Le focus revient sur la ligne voisine (cleSuivante), à défaut
    sur ce qu'il visait avant, à défaut sur le titre de la liste. */
async function rafraichir(cleSuivante) {
  const memo = memoFocus();
  await chargerEtat();
  if (S.route.vue === 'dossiers') {
    const r = S.route;
    const ouverte = r.type === 'm' ? `m:${r.id}` : r.type === 'c' ? `c:${r.id}` : null;
    $('.arbre-col')?.replaceWith(arbre());
    await chargerListe(true);
    S.liste.cle = cleListe();
    const encore = new Set($$('.liste .ligne').map((li) => li.dataset.cle));
    if (ouverte && !encore.has(ouverte)) {
      history.replaceState(null, '', `#/dossiers/${r.dossier}`);
      S.route = lireRoute();
      fill($('.lecture'), h('p', { class: 'vide', text: 'Choisissez un mail dans la liste.' }));
      $('.cadre.dossiers').dataset.panneau = 'liste';
    } else if (ouverte) {
      const lecture = $('.lecture');
      if (r.type === 'm') await lireMail(lecture, Number(r.id));
      else await lireFil(lecture, Number(r.id), { portee: r.dossier });
    }
    marquerOuverte();
  } else {
    S.vue = '';
    await afficher();
  }
  if (cleSuivante && document.activeElement === document.body) $(`.ligne[data-cle="${CSS.escape(cleSuivante)}"] .ouvrir`)?.focus();
  rendreFocus(memo, '#titre-liste');
  if (document.activeElement === document.body) ($('#titre-liste') || $('#titre-lecture'))?.focus();
}

async function viderCorbeille() {
  const ok = await confirmer('Vider la corbeille ?',
    `${pluriel(folderById(roleId('trash')).total, 'mail quittera', 'mails quitteront')} Courrier. Les fichiers .eml sont déplacés dans le dossier A_supprimer de votre dossier personnel, que vous videz vous-même.`,
    'Vider la corbeille');
  if (!ok) return;
  try {
    const r = await post('/api/trash/empty', {});
    await rafraichir(null);
    toast(`${pluriel(r.removed, 'mail retiré', 'mails retirés')}. Fichiers dans ${r.to}.`);
  } catch (e) { erreur(e); }
}

// --- Lecture d'un mail ----------------------------------------------------------------------

/** Lien « Voir » : ouvre un nouvel onglet, ce que l'icône et le texte masqué signalent. */
function lienVoir(f) {
  return VISIBLES.test(f.mime) && h('a', { class: 'bouton petit', href: `/api/attachments/${f.id}?inline=1`, target: '_blank', rel: 'noopener' },
    'Voir', h('span', { class: 'vc', text: ` ${f.filename} (nouvel onglet)` }), h('span', { 'aria-hidden': 'true', text: ' ↗' }));
}
function lienTelecharger(f) {
  return h('a', { class: 'bouton petit', href: `/api/attachments/${f.id}`, download: f.filename },
    'Télécharger', h('span', { class: 'vc', text: ` ${f.filename}` }));
}

function listeFichiers(fichiers, avecSource = false) {
  return h('ul', { class: 'fichiers' }, fichiers.map((f) => h('li', { class: 'fichier' },
    h('span', { class: 'nom-fichier', text: f.filename }),
    h('span', { class: 'taille', text: taille(f.size) + (avecSource && f.de ? ` · ${f.de}` : '') }),
    lienVoir(f), lienTelecharger(f))));
}

/** Corps du mail : mise en forme d'origine (iframe isolé) ou texte seul. Avec bascule=false,
    le choix appartient à l'appelant (lecture en conversation) et seul le mode imposé s'affiche. */
function corpsMail(mail, { bascule = true, mode: impose = null } = {}) {
  const zone = h('div', { class: 'corps' });
  const avis = h('div', { class: 'avis', hidden: true });
  let mode = impose || (mail.has_html && localStorage.getItem('courrier.mode') !== 'texte' ? 'html' : 'texte');
  let distantes = false;
  const bOrigine = h('button', { type: 'button', class: 'bouton petit', 'data-focus': `origine-${mail.id}`, text: "Mise en forme d'origine" });
  const bTexte = h('button', { type: 'button', class: 'bouton petit', 'data-focus': `texte-${mail.id}`, text: 'Texte seul' });
  const titre = `Contenu du mail de ${mail.from_me ? 'Moi' : nomPersonne(mail.from_name, mail.from_addr)}, ${dateCourte(mail.date)} : ${mail.subject || 'sans objet'}`;
  const dessiner = async () => {
    bOrigine.setAttribute('aria-pressed', String(mode === 'html'));
    bTexte.setAttribute('aria-pressed', String(mode === 'texte'));
    avis.hidden = true;
    if (mode === 'texte') {
      fill(zone, h('pre', { class: 'texte', text: mail.text || '(message vide)' }),
        mail.quoted && h('details', { class: 'cite' }, h('summary', { text: 'Afficher le texte cité' }), h('pre', { class: 'texte', text: mail.quoted })));
      return;
    }
    const frame = h('iframe', { class: 'cadre-mail', title: titre,
      sandbox: 'allow-same-origin allow-popups allow-popups-to-escape-sandbox', referrerpolicy: 'no-referrer',
      src: `/api/messages/${mail.id}/body${distantes ? '?remote=1' : ''}` });
    // Hauteur ajustée au contenu : l'iframe n'exécute aucun script, c'est la page qui mesure.
    frame.addEventListener('load', () => {
      const ajuster = () => { try { frame.style.height = `${frame.contentDocument.documentElement.scrollHeight + 4}px`; } catch { /* rien */ } };
      ajuster();
      $$('img', frame.contentDocument).forEach((img) => img.addEventListener('load', ajuster));
      new ResizeObserver(ajuster).observe(frame);
    });
    fill(zone, frame);
    if (!distantes) {
      const { blocked } = await get(`/api/messages/${mail.id}/blocked`);
      if (blocked) {
        fill(avis, h('span', { text: `${pluriel(blocked, 'image distante bloquée', 'images distantes bloquées')} : elles peuvent signaler à l'expéditeur que vous avez lu le mail.` }),
          h('button', { type: 'button', class: 'bouton petit', text: 'Afficher les images', onclick: () => { distantes = true; dessiner(); frame.focus(); } }));
        avis.hidden = false;
      }
    }
  };
  bOrigine.addEventListener('click', () => { mode = 'html'; localStorage.setItem('courrier.mode', 'html'); dessiner(); });
  bTexte.addEventListener('click', () => { mode = 'texte'; localStorage.setItem('courrier.mode', 'texte'); dessiner(); });
  dessiner();
  return h('div', { class: 'carte', style: 'display:grid;gap:.7rem' },
    bascule && mail.has_html && h('div', { class: 'rangee', role: 'group', 'aria-label': 'Affichage du message' }, bOrigine, bTexte), avis, zone);
}

async function lireMail(conteneur, id) {
  const mail = await get(`/api/messages/${id}`);
  const enCorbeille = mail.folder_role === 'trash';
  const cle = [`m:${id}`];
  const personnes = (liste) => liste.map(([n, a]) => (n ? `${n} <${a}>` : a)).join(', ');
  const fichiers = mail.attachments.filter((f) => !f.inline);
  const titre = h('h2', { id: 'titre-lecture', tabindex: '-1', text: mail.subject || '(sans objet)' });
  const bouton = (texte, action, attrs = {}) => h('button', { type: 'button', class: 'bouton petit', 'data-focus': `act-${action}`, text: texte, onclick: () => agir(action, cle, null, 'all'), ...attrs });
  fill(conteneur,
    h('div', { class: 'tete' },
      h('div', { class: 'rangee retour' }, h('a', { class: 'bouton petit', href: `#/dossiers/${S.route.dossier}` }, h('span', { 'aria-hidden': 'true', text: '← ' }), 'Retour à la liste')),
      titre,
      h('div', { class: 'rangee', role: 'group', 'aria-label': 'Actions sur ce mail' },
        mail.thread_count > 1 && h('a', { class: 'bouton petit', href: `#/conversations/${mail.thread_id}/${mail.id}`, text: `Lire la conversation (${mail.thread_count} messages)` }),
        enCorbeille
          ? bouton('Restaurer', 'restaurer')
          : [h('button', { type: 'button', class: 'bouton petit', 'data-focus': 'act-suivi', 'aria-pressed': String(!!mail.starred), text: 'Suivi',
               onclick: () => agir(mail.starred ? 'nepas-suivre' : 'suivre', cle, null, 'all') }),
             bouton('Déplacer…', 'deplacer'),
             mail.folder_role !== 'archive' && bouton('Archiver', 'archiver'),
             bouton('Supprimer', 'corbeille', { class: 'bouton petit danger' })],
        h('a', { class: 'bouton petit', href: `/api/messages/${id}/eml` }, 'Télécharger', h('span', { class: 'vc', text: ' le mail' }), ' (.eml)'))),
    h('div', { class: 'corps-lecture' },
      h('div', { class: 'carte' }, h('dl', { class: 'entetes' },
        h('dt', { text: 'De' }), h('dd', { text: personnes([[mail.from_name, mail.from_addr]]) }),
        h('dt', { text: 'À' }), h('dd', { text: personnes(mail.to_list) || '—' }),
        mail.cc_list.length ? [h('dt', { text: 'Cc' }), h('dd', { text: personnes(mail.cc_list) })] : null,
        h('dt', { text: 'Date' }), h('dd', { text: dateLongue(mail.date) }),
        h('dt', { text: 'Dossier' }), h('dd', { text: mail.folder_name }))),
      fichiers.length ? h('section', { class: 'carte', 'aria-labelledby': 'titre-pj-mail' },
        h('h3', { id: 'titre-pj-mail', style: 'margin:0 0 .5rem;font-size:1rem', text: pluriel(fichiers.length, 'pièce jointe', 'pièces jointes') }), listeFichiers(fichiers)) : null,
      corpsMail(mail)));
  titrePage(mail.subject || '(sans objet)', dossierNom(S.route.dossier));
  if (etroit()) titre.focus();
}

// --- Lecture d'une conversation -------------------------------------------------------------

async function lireFil(conteneur, threadId, { portee = null, retour = null, cible = null } = {}) {
  const data = await get(`/api/threads/${threadId}`);
  const msgs = data.messages;
  if (!msgs.length) { fill(conteneur, h('p', { class: 'vide', text: 'Conversation vide (tout est à la corbeille).' })); return; }
  const premier = msgs[0], dernier = msgs[msgs.length - 1];
  const sujet = sansPrefixe(premier.subject || dernier.subject);
  const auteur = (m) => (m.from_me ? 'Moi' : nomPersonne(m.from_name, m.from_addr));
  const personnes = [...new Set(msgs.map(auteur))];
  const fichiers = msgs.flatMap((m) => m.attachments.filter((f) => !f.inline).map((f) => ({ ...f, de: `${auteur(m)}, ${dateCourte(m.date)}` })));
  const cle = [`c:${threadId}`];
  const dansUnDossier = portee && !['all', 'starred'].includes(String(portee));
  const porteeAction = dansUnDossier ? portee : 'all';
  const nbIci = dansUnDossier ? msgs.filter((m) => String(m.folder_id) === String(portee)).length : msgs.length;
  const suivi = msgs.some((m) => m.starred);
  const lienRetour = retour || `#/dossiers/${S.route.dossier}`;
  const titre = h('h2', { id: 'titre-lecture', tabindex: '-1', text: sujet });
  const bouton = (texte, action, classe = '') => h('button', { type: 'button', class: `bouton petit ${classe}`, 'data-focus': `fil-${action}`, text: texte, onclick: () => agir(action, cle, null, porteeAction) });

  const article = (m) => {
    const vers = (m.to_list || []).map(([n, a]) => nomPersonne(n, a)).join(', ');
    const fichiersMsg = m.attachments.filter((f) => !f.inline);
    const contenu = h('div', { class: 'contenu', style: 'display:grid;gap:.6rem' });
    let origine = false;
    const dessiner = () => fill(contenu,
      origine ? corpsMail(m, { bascule: false, mode: 'html' })
        : [h('pre', { class: 'texte', text: m.text || '(message vide)' }),
           m.quoted && h('details', { class: 'cite' }, h('summary', { text: 'Afficher le texte cité' }), h('pre', { class: 'texte', text: m.quoted }))],
      fichiersMsg.length && listeFichiers(fichiersMsg));
    dessiner();
    return h('li', {}, h('article', { class: 'message' + (m.from_me ? ' de-moi' : '') + (String(m.id) === String(cible) ? ' cible' : ''), id: `msg-${m.id}`, tabindex: '-1', 'aria-labelledby': `qui-${m.id}` },
      h('header', {},
        h('h3', { id: `qui-${m.id}`, text: auteur(m) }),
        vers && h('span', { class: 'vers', text: `à ${vers}` }),
        h('span', { class: 'quand', text: dateLongue(m.date) })),
      h('div', { class: 'rangee' }, badge(m.folder_name), m.starred && badge('Suivi', 'suivi')),
      contenu,
      h('div', { class: 'pied' },
        m.has_html && h('button', { type: 'button', class: 'bouton petit discret', 'data-focus': `origine-fil-${m.id}`, 'aria-pressed': 'false', text: "Mise en forme d'origine", onclick: (e) => {
          origine = !origine;
          e.currentTarget.setAttribute('aria-pressed', String(origine));
          dessiner();
        } }),
        h('a', { class: 'bouton petit discret', href: `#/dossiers/${m.folder_id}/m/${m.id}` }, 'Ouvrir seul', h('span', { class: 'vc', text: ` : message de ${auteur(m)}` })),
        h('a', { class: 'bouton petit discret', href: `/api/messages/${m.id}/eml` }, 'Télécharger', h('span', { class: 'vc', text: ` le message de ${auteur(m)}` }), ' (.eml)'))));
  };

  const porteeTexte = dansUnDossier
    ? `Les actions portent sur les ${pluriel(nbIci, 'mail', 'mails')} de cette conversation rangés dans « ${dossierNom(portee)} » (sur ${msgs.length}).`
    : `Les actions portent sur les ${pluriel(msgs.length, 'message', 'messages')} de la conversation, tous dossiers confondus.`;
  fill(conteneur,
    h('div', { class: 'tete' },
      h('div', { class: 'rangee retour' }, h('a', { class: 'bouton petit', href: lienRetour }, h('span', { 'aria-hidden': 'true', text: '← ' }), 'Retour à la liste')),
      titre,
      h('p', { class: 'discret', style: 'margin:0' },
        `${pluriel(msgs.length, 'message', 'messages')} · ${personnes.join(', ')} · du ${dateCourte(premier.date)} au ${dateCourte(dernier.date)}`),
      h('div', { class: 'rangee', role: 'group', 'aria-label': 'Actions sur la conversation', 'aria-describedby': 'portee-fil' },
        h('button', { type: 'button', class: 'bouton petit', 'data-focus': 'fil-suivi', 'aria-pressed': String(suivi), text: 'Suivi', onclick: () => agir(suivi ? 'nepas-suivre' : 'suivre', cle, null, porteeAction) }),
        bouton('Déplacer…', 'deplacer'), bouton('Archiver', 'archiver'), bouton('Supprimer', 'corbeille', 'danger'),
        msgs.length > 2 && h('button', { type: 'button', class: 'bouton petit discret', text: 'Aller au dernier message', onclick: () => {
          const a = $(`#msg-${dernier.id}`);
          a.scrollIntoView({ block: 'start' });
          a.focus({ preventScroll: true });
        } })),
      h('p', { class: 'aide', id: 'portee-fil', style: 'margin:0', text: porteeTexte })),
    h('div', { class: 'corps-lecture' },
      fichiers.length ? h('details', { class: 'carte', open: true },
        h('summary', { style: 'cursor:pointer;font-weight:600;min-height:2rem', text: `Fichiers de la conversation (${fichiers.length})` }),
        h('div', { style: 'margin-top:.6rem' }, listeFichiers(fichiers, true))) : null,
      h('ol', { class: 'fil-messages', 'aria-label': 'Messages, du plus ancien au plus récent' }, msgs.map(article))));
  titrePage(sujet, 'Conversation');
  // On arrive en haut de l'échange, sauf si l'on vient d'un mail précis : on se place alors dessus.
  conteneur.scrollTop = 0;
  const viseur = cible && $(`#msg-${cible}`);
  if (viseur) {
    viseur.scrollIntoView({ block: 'start' });
    viseur.focus({ preventScroll: true });
  } else if (etroit()) titre.focus();
}

// --- Vue Conversations ----------------------------------------------------------------------

async function vueConversations(route, changeVue) {
  let cadre = $('.cadre.conversations');
  const cle = JSON.stringify([S.q, [...S.conv.filters]]);
  if (changeVue || !cadre) {
    cadre = h('div', { class: 'cadre conversations' },
      h('section', { class: 'colonne liste-col', 'aria-labelledby': 'titre-liste' }),
      h('section', { class: 'colonne lecture', 'aria-label': 'Lecture' }));
    fill($('#contenu'), cadre);
    S.conv.cle = '';
  }
  if (S.conv.cle !== cle) {
    await chargerConversations(true);
    S.conv.cle = cle;
  }
  marquerOuverte();
  cadre.dataset.panneau = route.fil ? 'lecture' : 'liste';
  const lecture = $('.lecture', cadre);
  if (route.fil) await lireFil(lecture, Number(route.fil), { retour: '#/conversations', cible: route.cible });
  else {
    fill(lecture, h('p', { class: 'vide', text: 'Choisissez une conversation pour la lire du début à la fin.' }));
    titrePage('Conversations');
  }
}

async function chargerConversations(reset) {
  const col = $('.cadre.conversations .liste-col');
  if (reset) S.conv.items = [];
  const data = await get('/api/messages', { folder: 'all', grouped: '1', q: S.q, f: [...S.conv.filters].join(','), offset: S.conv.items.length });
  const depuis = S.conv.items.length;
  S.conv.items = S.conv.items.concat(data.items);
  S.conv.total = data.total;
  const filtre = (cle, texte) => h('button', { type: 'button', class: 'bouton petit', 'data-focus': `cfiltre-${cle}`, 'aria-pressed': String(S.conv.filters.has(cle)), text: texte,
    onclick: () => { S.conv.filters.has(cle) ? S.conv.filters.delete(cle) : S.conv.filters.add(cle); afficher(); } });
  const ligneConv = (item) => ligneListe({
    cle: `c:${item.thread_id}`, href: `#/conversations/${item.thread_id}`, date: item.date,
    qui: (item.people || []).slice(0, 3).join(', ') || nomPersonne(item.from_name, item.from_addr),
    objet: sansPrefixe(item.subject), apercu: item.snippet, selection: false,
    badges: [item.thread_count > 1 && badge(pluriel(item.thread_count, 'message', 'messages'), 'fil'),
             item.mine && badge('Vous avez répondu', 'moi'),
             item.thread_files && badge(pluriel(item.thread_files, 'pièce jointe', 'pièces jointes')),
             item.thread_starred && badge('Suivie', 'suivi')],
  });
  let ul = $('.liste', col);
  if (reset || !ul) {
    ul = h('ul', { class: 'liste', 'aria-labelledby': 'titre-liste', 'aria-describedby': 'aide-liste', onkeydown: naviguerListe });
    fill(col,
      h('div', { class: 'tete' },
        h('h1', { id: 'titre-liste', tabindex: '-1' }, 'Conversations ', h('span', { class: 'compte', text: pluriel(S.conv.total, 'conversation', 'conversations') })),
        avisRecherche(effacerRecherche),
        h('p', { class: 'aide', style: 'margin:0', text: 'Tous les dossiers sauf la corbeille, regroupés par échange.' }),
        h('div', { class: 'rangee', role: 'group', 'aria-label': 'Filtres' }, filtre('pj', 'Avec pièces jointes'), filtre('moi', "Où j'ai écrit"), filtre('suivi', 'Suivies')),
        h('p', { id: 'aide-liste', class: 'vc', text: "Flèches haut et bas pour passer d'une conversation à l'autre." })),
      ul, h('div', { class: 'plus' }));
  }
  S.conv.items.slice(depuis).forEach((item) => ul.append(ligneConv(item)));
  if (!S.conv.items.length) ul.append(h('li', { class: 'vide', text: 'Aucune conversation ne correspond.' }));
  const plus = $('.plus', col);
  fill(plus, S.conv.items.length < S.conv.total && h('button', { type: 'button', class: 'bouton', 'data-focus': 'plus', onclick: async () => {
    const n = S.conv.items.length;
    await chargerConversations(false);
    $$('.ligne .ouvrir', col)[n]?.focus();
  } }, `Afficher les suivantes (${(S.conv.total - S.conv.items.length).toLocaleString('fr-FR')} restantes)`));
  col.style.setProperty('--tete-h', `${$('.tete', col).offsetHeight + 8}px`);
  marquerOuverte();
}

// --- Vue Pièces jointes ---------------------------------------------------------------------
// L'en-tête (filtres) est construit une fois ; seuls les résultats sont redessinés, ce qui garde
// le focus sur le filtre qu'on vient de changer.

const TYPES = [['', 'Tous'], ['pdf', 'PDF'], ['image', 'Images'], ['texte', 'Textes'], ['tableur', 'Tableurs'],
               ['presentation', 'Présentations'], ['archive', 'Archives'], ['mail', 'Mails et invitations']];

function etiquetteType(mime, nom) {
  const ext = nom.includes('.') ? (nom.split('.').pop() || '').toUpperCase() : '';
  return ext && ext.length <= 4 ? ext : (mime.split('/')[1] || '?').slice(0, 4).toUpperCase();
}

async function vuePJ(changeVue) {
  const p = S.pj;
  if (changeVue || !$('.cadre.pj')) {
    const choixDossier = h('select', { id: 'pj-dossier', onchange: (e) => { p.folder = e.target.value; resultatsPJ(false); } },
      h('option', { value: 'all', text: 'Tous (hors corbeille)' }), tousLesDossiers().map((f) => h('option', { value: f.id, text: chemin(f) })));
    choixDossier.value = p.folder;
    const types = h('div', { class: 'rangee', role: 'group', 'aria-label': 'Type de fichier' }, TYPES.map(([c, t]) => h('button', {
      type: 'button', class: 'bouton petit', 'data-type': c, 'aria-pressed': String(p.kind === c), text: t,
      onclick: () => { p.kind = c; $$('[data-type]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.type === c))); resultatsPJ(false); },
    })));
    fill($('#contenu'), h('div', { class: 'cadre pj' }, h('section', { class: 'colonne', 'aria-labelledby': 'titre-pj' },
      h('div', { class: 'tete' },
        h('h1', { id: 'titre-pj', tabindex: '-1' }, 'Pièces jointes ', h('span', { class: 'compte', id: 'pj-compte' })),
        h('div', { id: 'pj-recherche' }),
        types,
        h('div', { class: 'rangee' }, h('label', { for: 'pj-dossier', text: 'Dossier' }), choixDossier,
          h('label', { for: 'pj-inline' }, h('input', { type: 'checkbox', id: 'pj-inline', checked: p.inline, onchange: (e) => { p.inline = e.target.checked; resultatsPJ(false); } }),
            'Inclure les images insérées (signatures, logos)'))),
      h('div', { id: 'pj-resultats' }))));
  }
  titrePage('Pièces jointes');
  await resultatsPJ(false);
}

async function resultatsPJ(plus) {
  const p = S.pj;
  if (!plus) p.items = [];
  const data = await get('/api/attachments', { q: S.q, kind: p.kind, inline: p.inline ? '1' : '', folder: p.folder, offset: p.items.length });
  const depuis = p.items.length;
  p.items = p.items.concat(data.items);
  p.total = data.total;
  $('#pj-compte').textContent = pluriel(p.total, 'fichier', 'fichiers');
  fill($('#pj-recherche'), S.q && h('div', { class: 'avis' }, h('span', {}, 'Recherche : « ', h('strong', { text: S.q }), ' » (nom du fichier, objet ou expéditeur)'),
    h('button', { type: 'button', class: 'lien', text: 'Effacer la recherche', onclick: () => { S.q = ''; $('#q').value = ''; resultatsPJ(false); $('#titre-pj').focus(); } })));
  const ligneFichier = (f) => h('tr', {},
    h('td', {}, f.mime.startsWith('image/') && !f.mime.includes('svg')
      ? h('img', { class: 'vignette', src: `/api/attachments/${f.id}?inline=1`, alt: '', loading: 'lazy' })
      : h('span', { class: 'type', text: etiquetteType(f.mime, f.filename) })),
    h('th', { scope: 'row', style: 'font-weight:400' }, h('span', { class: 'nom-fichier', text: f.filename }), h('br'), h('span', { class: 'discret', text: f.subject || '(sans objet)' })),
    h('td', { class: 'nombre', text: taille(f.size) }),
    h('td', {}, h('span', { 'aria-hidden': 'true', text: dateCourte(f.date) }), h('span', { class: 'vc', text: dateLongue(f.date) })),
    h('td', { text: f.from_me ? 'Moi' : nomPersonne(f.from_name, f.from_addr) }),
    h('td', {}, h('div', { class: 'actions-pj' }, lienVoir(f), lienTelecharger(f),
      h('a', { class: 'bouton petit discret', href: `#/conversations/${f.thread_id}/${f.message_id}` }, "Lire l'échange", h('span', { class: 'vc', text: ` de ${f.filename}` })))));
  const zone = $('#pj-resultats');
  let corps = $('tbody', zone);
  if (!plus || !corps) {
    corps = h('tbody');
    fill(zone, p.items.length
      ? h('table', { class: 'table-pj' }, h('caption', { class: 'vc', text: 'Pièces jointes, de la plus récente à la plus ancienne' }),
          h('thead', {}, h('tr', {}, ['Aperçu', 'Fichier et mail', 'Taille', 'Date', 'De', 'Actions'].map((t) => h('th', { scope: 'col', text: t })))), corps)
      : h('p', { class: 'vide', text: 'Aucune pièce jointe ne correspond.' }), h('div', { class: 'plus' }));
  }
  p.items.slice(depuis).forEach((f) => corps.append(ligneFichier(f)));
  fill($('.plus', zone), p.items.length < p.total && h('button', { type: 'button', class: 'bouton', 'data-focus': 'plus-pj',
    text: `Afficher les suivantes (${(p.total - p.items.length).toLocaleString('fr-FR')} restantes)`,
    onclick: async () => { const n = p.items.length; await resultatsPJ(true); $$('.table-pj tbody tr')[n]?.querySelector('a')?.focus(); } }));
  if (!plus) annoncer(`${pluriel(p.total, 'fichier trouvé', 'fichiers trouvés')}.`);
}

// --- Dialogues ------------------------------------------------------------------------------

/** Ouvre un dialogue modal et rend la valeur du bouton qui l'a fermé. */
function ouvrir(dialog) {
  return new Promise((resolve) => {
    dialog.returnValue = '';
    dialog.addEventListener('close', () => resolve(dialog.returnValue), { once: true });
    dialog.showModal();
  });
}

async function confirmer(titre, texte, libelle) {
  $('#dlg-confirmer-titre').textContent = titre;
  $('#dlg-confirmer-texte').textContent = texte;
  $('#dlg-confirmer-ok').textContent = libelle;
  return (await ouvrir($('#dlg-confirmer'))) === 'ok';
}

/** Choix d'un dossier de destination. Le dossier courant n'est pas proposé. Sans choix, le
    dialogue reste ouvert et dit pourquoi. */
async function dialogueDeplacer(quoi) {
  const d = $('#dlg-deplacer');
  const liste = $('#deplacer-liste');
  const courant = String(S.route.dossier);
  const erreurDeplacer = $('#deplacer-erreur');
  $('#dlg-deplacer-quoi').textContent = `${quoi} à ranger.`;
  fill(erreurDeplacer);
  const dossiers = tousLesDossiers().filter((f) => f.role !== 'trash' && String(f.id) !== courant);
  fill(liste, dossiers.map((f) => h('label', {}, h('input', { type: 'radio', name: 'dest', value: f.id }), chemin(f))));
  const filtre = $('#deplacer-filtre');
  const compte = $('#deplacer-compte') || h('p', { id: 'deplacer-compte', class: 'vc', 'aria-live': 'polite' });
  filtre.after(compte);
  filtre.value = '';
  filtre.oninput = () => {
    const t = filtre.value.toLocaleLowerCase('fr');
    let n = 0;
    $$('label', liste).forEach((l) => { l.hidden = !l.textContent.toLocaleLowerCase('fr').includes(t); n += l.hidden ? 0 : 1; });
    annoncer(pluriel(n, 'dossier', 'dossiers'), compte);
  };
  $('#deplacer-nouveau').value = '';
  $('#deplacer-creer').open = false;
  filtre.autofocus = true;
  let resultat = null;
  $('form', d).onsubmit = async (e) => {
    if (e.submitter && e.submitter.value !== 'ok') return;
    e.preventDefault();
    const nouveau = $('#deplacer-nouveau').value.trim();
    const choisi = $('input[name="dest"]:checked', liste);
    if (nouveau && choisi) {
      erreurDeplacer.textContent = 'Choisissez soit un dossier existant, soit un nouveau nom, pas les deux.';
      $('#deplacer-nouveau').focus();
      return;
    }
    if (!nouveau && !choisi) {
      erreurDeplacer.textContent = 'Choisissez un dossier de destination (ou créez-en un).';
      ($('label:not([hidden]) input', liste) || filtre).focus();
      return;
    }
    try {
      resultat = nouveau ? (await post('/api/folders', { name: nouveau })).id : Number(choisi.value);
      if (nouveau) await chargerEtat();
      d.close('ok');
    } catch (err) {
      erreurDeplacer.textContent = err.message;
      $('#deplacer-nouveau').focus();
    }
  };
  if ((await ouvrir(d)) !== 'ok') return null;
  return resultat;
}

/** Création (dossier = null) ou gestion d'un dossier : nom, emplacement, suppression. */
async function dialogueDossier(dossier) {
  const d = $('#dlg-dossier');
  $('#dlg-dossier-titre').textContent = dossier ? `Gérer « ${dossier.name} »` : 'Nouveau dossier';
  const nom = $('#dossier-nom');
  nom.value = dossier?.name || '';
  nom.removeAttribute('aria-invalid');
  fill($('#dossier-erreur'));
  const parent = $('#dossier-parent');
  const { perso } = dossiersOrdonnes();
  fill(parent, h('option', { value: '', text: '(à la racine)' }),
    perso.filter((f) => !dossier || f.id !== dossier.id).map((f) => h('option', { value: f.id, text: chemin(f) })));
  const courant = folderById(S.route.dossier);
  parent.value = dossier?.parent_id ? String(dossier.parent_id) : (!dossier && courant && !courant.role ? String(courant.id) : '');
  const supprimer = $('#dossier-supprimer');
  supprimer.hidden = !dossier;
  let suppression = false;
  supprimer.onclick = () => { suppression = true; d.close('supprimer'); };
  nom.autofocus = true;
  let cree = null;
  // Enregistrement avant fermeture : une erreur du serveur (nom en double…) reste affichée dans le dialogue.
  $('form', d).onsubmit = async (e) => {
    if (e.submitter && e.submitter.value !== 'ok') return;
    e.preventDefault();
    try {
      const parentId = parent.value ? Number(parent.value) : null;
      if (dossier) {
        if (nom.value.trim() !== dossier.name) await post(`/api/folders/${dossier.id}/rename`, { name: nom.value });
        if ((dossier.parent_id || null) !== parentId) await post(`/api/folders/${dossier.id}/move`, { parent: parentId });
      } else {
        cree = (await post('/api/folders', { name: nom.value, parent: parentId })).id;
      }
      d.close('ok');
    } catch (err) {
      $('#dossier-erreur').textContent = err.message;
      nom.setAttribute('aria-invalid', 'true');
      nom.focus();
    }
  };
  const valeur = await ouvrir(d);
  if (suppression) {
    const ok = await confirmer(`Supprimer le dossier « ${dossier.name} » ?`,
      `${pluriel(dossier.total, 'mail part', 'mails partent')} à la corbeille ; les sous-dossiers remontent d'un niveau. Rien n'est effacé.`, 'Supprimer le dossier');
    if (!ok) { $('[data-focus="gerer-dossier"]')?.focus(); return; }
    try {
      await post(`/api/folders/${dossier.id}/delete`);
      await chargerEtat();
      toast(`Dossier « ${dossier.name} » supprimé.`);
      S.vue = '';
      aller(`#/dossiers/${roleId('inbox')}`);
      setTimeout(() => $('#titre-liste')?.focus(), 300);
    } catch (e) { erreur(e); }
    return;
  }
  if (valeur !== 'ok') return;
  await chargerEtat();
  S.vue = '';
  toast(cree ? `Dossier « ${nom.value.trim()} » créé.` : 'Dossier enregistré.');
  aller(cree ? `#/dossiers/${cree}` : location.hash);
  setTimeout(() => $('#titre-liste')?.focus(), 300);
}

async function dialogueImport() {
  const { special, perso } = dossiersOrdonnes();
  fill($('#import-dossier'), h('option', { value: '', text: "Deviner d'après le nom des exports (recommandé)" }),
    [...special, ...perso].map((f) => h('option', { value: f.id, text: chemin(f) })));
  $('#import-chemin').value = localStorage.getItem('courrier.import') || '';
  fill($('#import-erreur'));
  suivreImport();
  $('#dlg-import').showModal();
}

let suiviImport = null;
/** Avancement de l'import, interrogé tant qu'il tourne. La zone d'état n'est pas une région
    live : seuls le lancement et la fin sont annoncés, dans la région du dialogue. */
async function suivreImport() {
  clearTimeout(suiviImport);
  const etat = await get('/api/import/status');
  const zone = $('#import-etat');
  $('#import-lancer').disabled = !!etat.running;
  if (etat.running) {
    fill(zone, h('p', { style: 'margin:0', text: `Import en cours : ${etat.seen} lus, ${etat.added} ajoutés, ${etat.duplicate} déjà présents.` }),
      h('progress', { 'aria-label': 'Import en cours' }));
    suiviImport = setTimeout(suivreImport, 800);
  } else if (etat.done) {
    const bilan = etat.failed ? `Import impossible : ${etat.failed}`
      : `Import terminé : ${pluriel(etat.added, 'mail ajouté', 'mails ajoutés')}, ${etat.duplicate} déjà présents, ${pluriel(etat.error_count || 0, 'erreur', 'erreurs')}.`;
    fill(zone, h('p', { style: 'margin:0', text: bilan }), (etat.errors || []).slice(0, 5).map((e) => h('p', { class: 'aide', text: e })));
    if (S.importLance) {
      S.importLance = false;
      annoncer(bilan, $('#import-annonce'));
      await chargerEtat();
      S.vue = '';
      afficher();
    }
  } else fill(zone);
}

async function dialogueReglages() {
  await chargerEtat();
  const s = S.stats;
  $('#reglages-moi').value = (s.moi || []).join('\n');
  fill($('#reglages-stats'),
    h('dt', { text: 'Mails' }), h('dd', { text: (s.messages || 0).toLocaleString('fr-FR') }),
    h('dt', { text: 'Conversations' }), h('dd', { text: (s.threads || 0).toLocaleString('fr-FR') }),
    h('dt', { text: 'Pièces jointes' }), h('dd', { text: (s.files || 0).toLocaleString('fr-FR') }),
    h('dt', { text: 'Période' }), h('dd', { text: s.first ? `du ${new Date(s.first).toLocaleDateString('fr-FR')} au ${new Date(s.last).toLocaleDateString('fr-FR')}` : '—' }),
    h('dt', { text: 'Emplacement' }), h('dd', { text: s.root }));
  if ((await ouvrir($('#dlg-reglages'))) !== 'ok') return;
  try {
    await post('/api/identities', { addresses: $('#reglages-moi').value.split(/[\s,;]+/).filter(Boolean) });
    toast('Adresses enregistrées.');
    await rafraichir(null);
  } catch (e) { erreur(e); }
}

// --- Démarrage ------------------------------------------------------------------------------

document.addEventListener('DOMContentLoaded', async () => {
  // Boutons Annuler/Fermer : type="button", hors soumission, pour qu'Entrée valide l'action principale.
  $$('[data-fermer]').forEach((b) => b.addEventListener('click', () => b.closest('dialog').close('annuler')));
  $('#form-import').append(h('p', { id: 'import-annonce', class: 'vc', 'aria-live': 'polite' }));

  // La recherche porte sur tous les dossiers (on cherche justement ce qu'on ne sait pas où trouver) ;
  // l'encart de recherche propose de revenir au dossier d'où l'on venait.
  $('#form-recherche').addEventListener('submit', (e) => {
    e.preventDefault();
    S.q = $('#q').value.trim();
    if (S.route.vue === 'pieces-jointes') { resultatsPJ(false); return; }
    if (S.route.vue === 'dossiers' && S.q && !['all', 'starred'].includes(String(S.route.dossier))) {
      S.avantRecherche = S.route.dossier;
      aller('#/dossiers/all');
    } else afficher();
    setTimeout(() => $('#titre-liste')?.focus(), 200);
  });
  $('#q').addEventListener('search', () => { if (!$('#q').value && S.q) effacerRecherche(); });
  $('#ouvrir-import').addEventListener('click', dialogueImport);
  $('#ouvrir-reglages').addEventListener('click', dialogueReglages);
  $('#form-import').addEventListener('submit', async (e) => {
    if (e.submitter && e.submitter.value !== 'ok') return;
    e.preventDefault();  // le dialogue reste ouvert pour suivre l'avancement
    const champ = $('#import-chemin');
    const chemin = champ.value.trim();
    fill($('#import-erreur'));
    champ.removeAttribute('aria-invalid');
    localStorage.setItem('courrier.import', chemin);
    try {
      await post('/api/import', { path: chemin, folder: $('#import-dossier').value || null });
      S.importLance = true;
      annoncer('Import lancé.', $('#import-annonce'));
      suivreImport();
    } catch (err) {
      $('#import-erreur').textContent = err.message;
      champ.setAttribute('aria-invalid', 'true');
      champ.focus();
    }
  });
  $('#dlg-import').addEventListener('close', () => clearTimeout(suiviImport));
  // Ctrl+Z hors des champs de saisie : annule le dernier rangement.
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'z' && !e.target.closest('input, textarea, select, dialog')) {
      e.preventDefault();
      annuler();
    }
  });
  window.addEventListener('hashchange', afficher);
  try {
    await chargerEtat();
    if (!S.stats.messages) toast('Le magasin est vide : utilisez « Importer » pour ajouter vos exports.');
  } catch (e) { erreur(e); }
  afficher();
});
