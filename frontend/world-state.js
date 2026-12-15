const API = '';
const YEAR_OFFSET = 24;  // years between real date and in-world date

let orgStore     = {};
let charMapStore = {};
let contactStore = [];   // raw contacts array, refreshed on loadAll
let nonNpcContactStore = {};  // merged contacts without character records, keyed by id
let locStore = {};              // location_id -> location object
let _lastWorldHtml = null;   // cached HTML to skip DOM rebuild when data unchanged
let npcModalCharId = null;

// -- Archetype Edit Modal --------------------------------------
// The official runner archetypes (shared.js RUNNER_ARCHETYPES) + Custom, last. Each colour class
// comes from archetypeClass(), the same name match the runner cards use.
const ARCHETYPES = [...RUNNER_ARCHETYPES, 'Custom'].map(label => ({ label, cls: archetypeClass(label) }));

let selectedArch = '';
let archModalCharId = null;

function selectArchOpt(label) {
  selectedArch = label;
  archSaver.schedule(0);
  document.querySelectorAll('.arch-opt').forEach(el => {
    el.classList.toggle('arch-opt-selected', el.dataset.label === label);
  });
  const isCustom = label === 'Custom';
  const customInput = document.getElementById('archCustomInput');
  customInput.style.display = isCustom ? '' : 'none';
  if (isCustom) {
    if (!customInput.value) customInput.value = 'Hybrid';
    selectedArch = customInput.value;
    setTimeout(() => customInput.focus(), 30);
  }
}

function openArchModal(charId) {
  pausePoll();
  const current = charMapStore[charId]?.archetype || '';
  archModalCharId = charId;

  const named = ARCHETYPES.slice(0, -1).find(a => a.label.toLowerCase() === current.toLowerCase());
  const customInput = document.getElementById('archCustomInput');

  const archList = document.getElementById('archOptList');
  archList.innerHTML = '';
  ARCHETYPES.forEach(a => {
    const div = document.createElement('div');
    div.className = `arch-opt ${a.cls}`;
    div.dataset.label = a.label;
    div.textContent = a.label;
    div.addEventListener('click', () => selectArchOpt(a.label));
    archList.appendChild(div);
  });

  if (named) {
    selectedArch = named.label;
    customInput.style.display = 'none';
    customInput.value = '';
  } else {
    selectedArch = current || 'Hybrid';
    customInput.value = current || 'Hybrid';
    customInput.style.display = '';
  }

  document.querySelectorAll('.arch-opt').forEach(el => {
    el.classList.toggle('arch-opt-selected', el.dataset.label === (named?.label ?? 'Custom'));
  });

  document.getElementById('editModalTitle').textContent = 'Select Archetype';
  document.getElementById('editOverlay').classList.add('open');
  document.body.style.overflow = 'hidden';
  archSaver.open();
}

function closeEditModal() {
  if (!document.getElementById('editOverlay').classList.contains('open')) return;
  resumePoll();
  document.getElementById('editOverlay').classList.remove('open');
  document.body.style.overflow = '';
  archModalCharId = null;
  wsReloadIfSaved();
}

function editOverlayClick(e) {
  if (e.target === document.getElementById('editOverlay')) requestCloseArch();
}

function archPickedValue() {
  return selectedArch === 'Custom'
    ? document.getElementById('archCustomInput').value.trim()
    : selectedArch;
}

// Auto-save target: picking an archetype (or typing a custom one) saves it.
async function saveEditModal() {
  const val = archPickedValue();
  if (!archModalCharId || val === (charMapStore[archModalCharId]?.archetype || '')) return;
  const res = await apiFetch(`${API}/characters/${archModalCharId}`, {
    method: 'PATCH',
    body: JSON.stringify({archetype: val || null})
  });
  if (!res.ok) await apiThrow(res);
  if (charMapStore[archModalCharId]) charMapStore[archModalCharId].archetype = val || null;
  _wsSaved = true;
}

// -- Edit-modal auto-save (makeManageAutoSave, shared.js) ------
// Every World State edit modal saves as you go; OK / x / backdrop / Escape close it after flushing
// any pending save, and the page reloads its data once on close if anything was saved.
let _wsSaved = false;
function wsReloadIfSaved() {
  if (!_wsSaved) return;
  _wsSaved = false;
  loadAll();
}
function wsSaver(overlayId, footId, save, snapshot) {
  return makeManageAutoSave({ overlayId, foot: () => document.getElementById(footId), save, snapshot });
}
const wsIsOpen = id => document.getElementById(id).classList.contains('open');

const archSaver = wsSaver('editOverlay', 'archFoot', saveEditModal, () => archPickedValue());
async function requestCloseArch() {
  if (wsIsOpen('editOverlay') && await archSaver.flush()) closeEditModal();
}

// -- Tooltip definitions ---------------------------------------
const PA_TIPS = {
  'Shadow':           'Unknown to the public -- identity fully secure.',
  'Seen':             'Noticed -- face has surfaced; word is starting to spread in certain circles.',
  'Recognized':       'Known -- regularly recognized on the street or picked up in news feeds.',
  'In the Spotlight': 'Exposed -- featured in media coverage; corp security may already have a file.',
  'Burned':           'Compromised -- identity widely known; too hot to work openly without serious risk.',
};

const CONNECTION_TIPS = [
  '',
  'Connection 1 -- Street-level only. Knows a handful of people; handles small-time requests with limited reach.',
  'Connection 2 -- Neighborhood reach. Reliable within their own community; limited contacts outside it.',
  'Connection 3 -- City-wide network. Can pull strings across Seattle and is trusted in their field.',
  'Connection 4 -- Regional influence. Cross-sector contacts with access to restricted resources and information.',
  'Connection 5 -- National reach. A major player operating in high-stakes circles with serious leverage.',
  'Connection 6 -- Global or corporate-tier. Extraordinary access across borders -- very few doors are closed.',
];

// -- Helpers ---------------------------------------------------
function tierLabel(n) {
  return ['','Street','Local','City','Regional','National','Global'][n] || `T${n}`;
}
function orgClass(t) { return `oc-${TYPE_GROUP[t] || 'other'}`; }

// -- Section collapse state ------------------------------------
const collapsed = {};
function toggleSection(key) {
  // Ensure section is expanded and scroll to it
  const body = document.getElementById(`sec-body-${key}`);
  const head = document.getElementById(`sec-head-${key}`);
  if (body) body.style.display = '';
  collapsed[key] = false;
  if (head) head.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function toggleContactSections() {
  ['contacts', 'npcs'].forEach(key => {
    const body = document.getElementById(`sec-body-${key}`);
    if (body) body.style.display = '';
    collapsed[key] = false;
  });
  const head = document.getElementById('sec-head-contacts');
  if (head) head.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function toggleAllOrgs() {
  const orgKeys = ORG_ORDER.map(g => `org-${g}`)
    .filter(k => document.getElementById(`sec-body-${k}`));
  orgKeys.forEach(key => {
    const body = document.getElementById(`sec-body-${key}`);
    if (body) body.style.display = '';
    collapsed[key] = false;
  });
  const head = document.getElementById(`sec-head-org-${ORG_ORDER[0]}`);
  if (head) head.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

// -- Org description expand ------------------------------------
const expandedOrgs = {};
function toggleOrgDesc(orgId) {
  expandedOrgs[orgId] = !expandedOrgs[orgId];
  const el  = document.getElementById(`oc-desc-${orgId}`);
  const btn = document.getElementById(`oc-xbtn-${orgId}`);
  if (el)  el.classList.toggle('expanded', expandedOrgs[orgId]);
  if (btn) btn.textContent = expandedOrgs[orgId] ? '[ collapse ]' : '[ expand ]';
}

// -- LTG Modal -------------------------------------------------
function ratingClass(r) {
  const color = (r || '').split('-')[0].toLowerCase();
  return { blue:'r-blue', green:'r-green', orange:'r-orange', red:'r-red', black:'r-black' }[color] || 'r-green';
}

// -- Card Builders ---------------------------------------------
async function toggleOrgActive(orgId, isActive) {
  await apiFetch(`${API}/organizations/${orgId}`, {
    method: 'PATCH',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({is_active: !isActive})
  });
  loadAll();
}

function buildOrgCard(org, orgMap) {
  const allyIds  = isAdminMode() ? (org.ally_ids  || []) : (org.revealed_ally_ids  || []);
  const enemyIds = isAdminMode() ? (org.enemy_ids || []) : (org.revealed_enemy_ids || []);
  const allies  = allyIds.map(id => orgMap[id]?.name).filter(Boolean);
  const enemies = enemyIds.map(id => orgMap[id]?.name).filter(Boolean);
  const longDesc = org.description && org.description.length > 160;
  const isActive = org.is_active !== false;
  const toggleBtn = isAdminMode()
    ? `<button class="card-active-btn ${isActive ? '' : 'card-inactive-btn'}" onclick="event.stopPropagation();toggleOrgActive(${org.id},${isActive})" data-tip="${isActive ? 'Mark inactive' : 'Mark active'}">${isActive ? '* active' : 'o activate'}</button>`
    : '';
  const overlay = !isActive ? `<div class="card-inactive-overlay"><div class="card-inactive-lbl">Inactive</div></div>` : '';
  return `
    <div class="org-card ${orgClass(org.org_type)} ${isAdminMode() ? 'org-card--has-toggle' : ''}" onclick="openOrgEditModal(${org.id})" class="clickable" data-tip="Click to edit">
      ${toggleBtn}
      ${overlay}
      <div class="oc-head">
        <div class="oc-name">${esc(org.name)}</div>
        <div class="oc-tier">TIER ${org.tier} // ${tierLabel(org.tier)}</div>
      </div>
      <div class="oc-type">${esc(org.org_type || 'unclassified')}</div>
      ${org.headquarters ? `<div class="oc-hq">${esc(org.headquarters)}</div>` : ''}
      ${org.description
        ? `<div class="desc-clamp-3" id="oc-desc-${org.id}">${esc(org.description)}</div>`
        : '<div class="desc-clamp-3" style="color:#333">No public intel available.</div>'}
      ${longDesc ? `<div><button class="oc-expand-btn" id="oc-xbtn-${org.id}" onclick="event.stopPropagation();toggleOrgDesc(${org.id})">[ expand ]</button></div>` : ''}
      ${(allies.length || enemies.length) ? `
        <div class="oc-foot">
          ${allies.length  ? `<span class="rel-ally">^ ALLIES: ${allies.map(esc).join(', ')}</span>` : ''}
          ${enemies.length ? `<span class="rel-enemy">v HOSTILE: ${enemies.map(esc).join(', ')}</span>` : ''}
        </div>` : ''}
    </div>`;
}

function archetypeClass(arch) {
  if (!arch) return 'arch-custom';
  const a = arch.toLowerCase();
  if (a.includes('samurai') || a.includes('street sam')) return 'arch-samurai';
  if (a.includes('decker'))   return 'arch-decker';
  if (a.includes('rigger'))   return 'arch-rigger';
  if (a.includes('shaman'))   return 'arch-shaman';
  if (a.includes('adept'))    return 'arch-adept';   // matches 'adept' and 'physical adept'
  if (a.includes('mage'))     return 'arch-mage';
  return 'arch-custom';
}

function editCharArchetype(charId) {
  openArchModal(charId);
}

function loyaltyDots(n, max) {
  return Array.from({length: max}, (_, i) =>
    `<span style="color:${i < n ? 'var(--amber)' : '#333'}">*</span>`
  ).join('');
}

function loyaltyPickerDots(currentVal, onClickBuilder, extraClass = '') {
  return `<span class="loyalty-dot-picker ${extraClass}">${Array.from({length: 6}, (_, i) => {
    const val = i + 1;
    const active = val <= currentVal;
    return `<button class="loyalty-dot-btn${active ? ' active' : ''}" onclick="${onClickBuilder(val)}" data-tip="Set loyalty ${val}">${active ? '*' : 'o'}</button>`;
  }).join('')}</span>`;
}

// Merge raw contacts array: group by npc_id (or by name if no npc_id)
function mergeContacts(contacts) {
  const byNpc  = {};  // npc_id (int) -> merged
  const byName = {};  // name (lowercase) -> merged
  contacts.forEach(c => {
    const ownerEntry = { contact_id: c.id, owner_id: c.owner_id, loyalty: c.loyalty, connection: c.connection, is_active: c.is_active };
    if (c.npc_id) {
      if (!byNpc[c.npc_id]) byNpc[c.npc_id] = { ...c, owners: [] };
      byNpc[c.npc_id].owners.push(ownerEntry);
    } else {
      const key = c.name.toLowerCase();
      if (!byName[key]) byName[key] = { ...c, owners: [] };
      byName[key].owners.push(ownerEntry);
    }
  });
  return [...Object.values(byNpc), ...Object.values(byName)];
}

// -- NPC Dossier Modal -----------------------------------------
function openNpcModal(charId) {
  const char = charMapStore[charId];
  if (!char || char.is_pc) return;
  pausePoll();
  npcModalCharId = charId;
  const race      = char.race || null;
  const archetype = char.archetype || null;
  const display   = char.title || archetype || null;
  const raceProf  = [race, display].filter(Boolean).join(' | ');
  const org = char.organization_id ? orgStore[char.organization_id] : null;

  document.getElementById('npcModalName').textContent = `Dossier // ${charName(char)}`;
  document.getElementById('npcModalBadge').innerHTML =
    raceProf ? `<span class="badge-race-prof">${esc(raceProf)}</span>` : '';

  const orgLine = `<div class="cc-org" style="margin-bottom:${char.nationality ? '4px' : '12px'}"><span class="cc-org-lbl">Affiliation</span><span class="cc-org-sep"> // </span>${esc(affiliationLabel(org, char.is_independent))}</div>`;
  const nationalityLine = char.nationality
    ? `<div class="cc-org mb-12"><span class="cc-org-lbl">Nationality</span><span class="cc-org-sep"> // </span><span style="color:var(--text)">${esc(char.nationality)}</span></div>`
    : '';

  const contactSkills = (char.contact_skills || []);
  const isContact = contactStore.some(c => c.npc_id === charId);
  const realNameLine = realNameRow(char, 'toggleDataReveal');

  // Background: shown in player-visible section when show_background=true; GM section otherwise
  const revealBtn = char.background
    ? `<button class="npc-reveal-btn gm-only" onclick="toggleDataReveal(${charId},'show_background',${!!char.show_background})">${char.show_background ? '\u2299 Hide from Players' : '\u25cc Reveal to Players'}</button>`
    : '';
  const bgSection = char.background
    ? `<div class="npc-modal-section">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:4px"><div class="npc-modal-sec-lbl" style="margin-bottom:0">Background</div>${revealBtn}</div>
        <div class="npc-modal-text">${esc(char.background)}</div>
      </div>`
    : '';
  const playerBg = char.show_background ? bgSection : '';
  const gmBg     = char.show_background ? '' : bgSection; // in GM section only when hidden from players

  document.getElementById('npcModalBody').innerHTML = `
    ${orgLine}
    ${nationalityLine}
    ${realNameLine}
    ${char.description ? `<div class="npc-modal-section"><div class="npc-modal-sec-lbl">Profile</div><div class="npc-modal-text">${esc(char.description)}</div></div>` : ''}
    ${playerBg}
    ${contactSkills.length && (isContact || isAdminMode()) ? `
      <div class="npc-modal-section">
        <div class="npc-modal-sec-lbl">Contact Services</div>
        ${contactSkills.map(s => `<div class="npc-skill">&#8250; ${esc(s)}</div>`).join('')}
      </div>` : ''}
    ${renderPromoteSection(charId)}
    <div class="npc-modal-gm gm-only">
      <div class="npc-modal-gm-banner">// GM EYES ONLY //</div>
      ${gmBg}
      <div id="npcNotesAlert" class="alert" style="margin-bottom:4px"></div>
      <div class="npc-modal-section">
        <div class="npc-modal-sec-lbl">GM Notes</div>
        <textarea id="npcNotesInput" rows="4" class="ws-notes-ta">${esc(char.notes || '')}</textarea>
      </div>
    </div>`;

  // Show footer (Save Notes / Cancel) for GMs only
  const foot = document.getElementById('npcModalFoot');
  _npcModalCharId = charId;
  if (isAdmin()) {
    foot.style.display = '';
  } else {
    foot.style.display = 'none';
  }

  // NPC/POI dossier is always dark-purple regardless of affiliation
  const npcOverlayEl = document.getElementById('npcOverlay');
  ['oc-megacorp','oc-government','oc-syndicate','oc-gang','oc-fixer_network','oc-cult','oc-other']
    .forEach(c => npcOverlayEl.classList.remove(c));
  npcOverlayEl.classList.add('npc-overlay-default');

  document.getElementById('npcOverlay').classList.add('open');
  document.body.style.overflow = 'hidden';
  if (isAdmin()) npcSaver.open();
}

function closeNpcModal() {
  if (!wsIsOpen('npcOverlay')) return;
  npcSaver.cancel();
  resumePoll();
  document.getElementById('npcOverlay').classList.remove('open');
  document.body.style.overflow = '';
  wsReloadIfSaved();
}

let _npcModalCharId = null;
const npcNotesValue = () => document.getElementById('npcNotesInput')?.value.trim() || null;
// Auto-save target: the GM Notes box.
async function saveNpcNotes() {
  const charId = _npcModalCharId;
  if (!charId) return;
  const note = npcNotesValue();
  const res = await apiFetch(`${API}/characters/${charId}`, {
    method: 'PATCH',
    body: JSON.stringify({ notes: note })
  });
  if (!res.ok) await apiThrow(res);
  if (charMapStore[charId]) charMapStore[charId].notes = note;
  _wsSaved = true;
}
const npcSaver = wsSaver('npcOverlay', 'npcModalFoot', saveNpcNotes, () => String(npcNotesValue()));
async function requestCloseNpc() {
  if (wsIsOpen('npcOverlay') && await npcSaver.flush()) closeNpcModal();
}

// Generic boolean field reveal toggle -- pass any PATCH-able boolean field name.
// Usage: toggleDataReveal(charId, 'show_background', currentBoolValue)
// The real-name line on a dossier: only for viewers the server sent the real name to (the GM, the
// runner's player, a contact's owning player -- or everyone once it's known). The GM and those
// players can reveal or hide it; `toggleFn` is toggleDataReveal (NPC modal) or togglePcReveal.
function realNameRow(char, toggleFn) {
  const real = realName(char);
  if (!real) return '';
  const canToggle = isAdminMode() || (char.is_pc ? _myCharIds.has(char.id) : _myCharIds.has(char.origin_pc_id));
  const btn = canToggle
    ? `<button class="npc-reveal-btn" onclick="${toggleFn}(${char.id},'real_name_known',${!!char.real_name_known})">${char.real_name_known ? '\u2299 Hide real name' : '\u25cc Reveal real name'}</button>`
    : '';
  const status = char.real_name_known ? '' : ' <span class="dim-label" style="display:inline">(hidden)</span>';
  return `<div class="cc-org mb-12" style="display:flex;align-items:center;justify-content:space-between;gap:8px">
      <span><span class="cc-org-lbl">Real name</span><span class="cc-org-sep"> // </span><span style="color:var(--text)">${esc(real)}</span>${status}</span>${btn}
    </div>`;
}

// Patch one reveal flag and adopt the server's copy of the record (its display_name follows a
// real-name reveal).
async function patchRevealFlag(charId, field, currentState) {
  const res = await apiFetch(`${API}/characters/${charId}`, {
    method: 'PATCH',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ [field]: !currentState })
  });
  if (!res.ok) return false;
  const saved = await res.json().catch(() => null);
  if (charMapStore[charId]) Object.assign(charMapStore[charId], saved && saved.id ? saved : { [field]: !currentState });
  return true;
}

async function toggleDataReveal(charId, field, currentState) {
  // An unsaved edit stays in the form (with its error showing) rather than being rebuilt away.
  if (!await npcSaver.flush()) return;
  if (await patchRevealFlag(charId, field, currentState)) {
    openNpcModal(charId);
    if (field === 'real_name_known') loadAll();
  }
}

// Same as toggleDataReveal but refreshes the PC dossier modal instead of the NPC modal.
async function togglePcReveal(charId, field, currentState) {
  if (!await charEditSaver.flush()) return;
  if (await patchRevealFlag(charId, field, currentState)) {
    openCharEditModal(charId);
    if (field === 'real_name_known') loadAll();
  }
}

function npcOverlayClick(e) {
  if (e.target === document.getElementById('npcOverlay')) requestCloseNpc();
}

document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  requestCloseNpc(); requestCloseArch(); requestCloseOrgEdit(); requestCloseLocEdit(); requestCloseCharEdit(); requestCloseStanding();
});

// -- Contact Promotion (NPC modal) -----------------------------
function renderPromoteSection(charId) {
  const char = charMapStore[charId];
  const existing = contactStore.filter(c => c.npc_id === charId);
  const pcs = Object.values(charMapStore).filter(c => c.is_pc && c.is_active);
  const linkedIds = new Set(existing.map(c => c.owner_id));
  const available = pcs.filter(p => !linkedIds.has(p.id));

  const rows = existing.map(c => {
    const owner = charMapStore[c.owner_id];
    const ownerActive = owner?.is_active !== false;
    return `<div class="promote-row${ownerActive ? '' : ' promote-row-inactive'}">
      <span class="promote-runner">${owner ? esc(owner.name) : '#' + c.owner_id}${ownerActive ? '' : ' <span style="color:#555;font-size:0.6rem">(inactive)</span>'}</span>
      <span class="promote-meta promote-meta-loyalty">Loyalty ${c.loyalty}</span>
      ${loyaltyPickerDots(c.loyalty || 1, (val) => `event.stopPropagation();setContactLoyalty(${c.id},${val})`, 'gm-only')}
      <button class="promote-remove gm-only" onclick="removeContactLink(${c.id})" data-tip="Remove link">x</button>
    </div>`;
  }).join('');

  const addForm = available.length ? `
    <div class="promote-add-form gm-only" id="promoteAddForm" style="display:none">
      <select id="promoteOwnerSel" class="promote-select">
        ${available.map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join('')}
      </select>
      <div class="promote-field-lbl">Loyalty</div>
      <input type="hidden" id="promoteLoyalty" value="1">
      ${loyaltyPickerDots(1, (val) => `event.stopPropagation();setPromoteLoyalty(${val})`, 'picker-promote')}
      <button class="btn btn-green btn-sm" onclick="addContactLink()">Link</button>
      <button class="btn btn-ghost btn-sm" onclick="document.getElementById('promoteAddForm').style.display='none'">Cancel</button>
    </div>
    <button class="btn btn-amber btn-sm gm-only mt-6" onclick="document.getElementById('promoteAddForm').style.display=document.getElementById('promoteAddForm').style.display===''?'none':''">+ Link Runner</button>
  ` : (existing.length ? '<div class="promote-all-linked">All active runners already linked.</div>' : '<div class="promote-all-linked">No active PC runners found.</div>');

  const hasContent = existing.length > 0 || isAdminMode();
  return `<div class="npc-modal-section" id="promoteSectionWrap">
    ${hasContent ? '<div class="npc-modal-sec-lbl">Contact Relationships</div>' : ''}
    ${rows}
    ${addForm}
  </div>`;
}

async function addContactLink() {
  const char = charMapStore[npcModalCharId];
  if (!char) return;
  const ownerId = parseInt(document.getElementById('promoteOwnerSel').value);
  const loyalty = Math.min(6, Math.max(1, parseInt(document.getElementById('promoteLoyalty').value) || 1));
  const conn    = char.connection ?? 1;
  const res = await apiFetch(`${API}/contacts/`, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      name: char.name,
      profession: char.archetype || null,
      race: char.race || null,
      owner_id: ownerId,
      npc_id: npcModalCharId,
      loyalty,
      connection: conn,
      organization_id: char.organization_id || null,
    })
  });
  if (!res.ok) { wsAlert('Failed to create contact link.'); return; }
  const contactsRes = await apiFetch(`${API}/contacts/`);
  contactStore = await contactsRes.json();
  document.getElementById('promoteSectionWrap').outerHTML = renderPromoteSection(npcModalCharId);
  loadAll();
}

function setPromoteLoyalty(value) {
  const n = Math.min(6, Math.max(1, parseInt(value, 10) || 1));
  const hidden = document.getElementById('promoteLoyalty');
  if (hidden) hidden.value = String(n);
  const picker = document.querySelector('#promoteAddForm .picker-promote');
  if (!picker) return;
  picker.querySelectorAll('.loyalty-dot-btn').forEach((btn, idx) => {
    btn.classList.toggle('active', idx < n);
    btn.textContent = idx < n ? '*' : 'o';
  });
}

async function setContactLoyalty(contactId, loyalty) {
  const n = Math.min(6, Math.max(1, parseInt(loyalty, 10) || 1));
  await apiFetch(`${API}/contacts/${contactId}`, {
    method: 'PATCH',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ loyalty: n })
  });
  const contactsRes = await apiFetch(`${API}/contacts/`);
  contactStore = await contactsRes.json();
  if (npcModalCharId) {
    const wrap = document.getElementById('promoteSectionWrap');
    if (wrap) wrap.outerHTML = renderPromoteSection(npcModalCharId);
  }
  if (nonNpcModalId) openNonNpcContactModal(nonNpcModalId);
  loadAll();
}

async function removeContactLink(contactId) {
  wsConfirm('Remove this contact link?', async () => {
    await apiFetch(`${API}/contacts/${contactId}`, { method: 'DELETE' });
    const contactsRes = await apiFetch(`${API}/contacts/`);
    contactStore = await contactsRes.json();
    document.getElementById('promoteSectionWrap').outerHTML = renderPromoteSection(npcModalCharId);
    loadAll();
  });
}

// -- Non-NPC Contact Modal (contacts without a character record) --
let nonNpcModalId = null;

function openNonNpcContactModal(contactId) {
  const merged = nonNpcContactStore[contactId];
  if (!merged) return;
  pausePoll();
  nonNpcModalId = contactId;
  const org = merged.organization_id ? orgStore[merged.organization_id] : null;
  const race = merged.race || null;
  const prof = merged.profession || null;
  const raceProf = [race, prof].filter(Boolean).join(' | ');
  const connVal = merged.connection ?? 1;

  document.getElementById('npcModalName').textContent = `Dossier // ${merged.name}`;
  document.getElementById('npcModalBadge').innerHTML =
    raceProf ? `<span class="badge-race-prof">${esc(raceProf)}</span>` : '';

  const orgLine = `<div class="cc-org mb-12"><span class="cc-org-lbl">Affiliation</span><span class="cc-org-sep"> // </span>${esc(affiliationLabel(org, merged.is_independent))}</div>`;

  const ownerRows = (merged.owners || []).map(o => {
    const ownerChar = charMapStore[o.owner_id];
    const name = ownerChar ? esc(charName(ownerChar)) : `#${o.owner_id}`;
    return `<div class="promote-row">
      <span class="promote-runner">${name}</span>
      <span class="promote-meta promote-meta-loyalty">Loyalty ${o.loyalty || 0}</span>
      ${loyaltyPickerDots(o.loyalty || 1, (val) => `event.stopPropagation();setContactLoyalty(${o.contact_id},${val})`, 'gm-only')}
      <button class="promote-remove gm-only" onclick="removeNonNpcLink(${o.contact_id})" data-tip="Remove link">x</button>
    </div>`;
  }).join('');

  const connDisplay = `
    <div class="cc-connection-gm mb-12" data-tip="${CONNECTION_TIPS[connVal] || ''}">
      <span class="cc-conn-lbl">Connection</span>
      <span class="cc-via-dots">${loyaltyDots(connVal,6)}</span>
      <span class="cc-via-num">${connVal}</span>
    </div>`;

  document.getElementById('npcModalBody').innerHTML = `
    ${orgLine}
    ${merged.description ? `<div class="npc-modal-section"><div class="npc-modal-sec-lbl">Profile</div><div class="npc-modal-text">${esc(merged.description)}</div></div>` : ''}
    ${connDisplay}
    ${ownerRows ? `<div class="npc-modal-section"><div class="npc-modal-sec-lbl">Contact Relationships</div>${ownerRows}</div>` : ''}`;

  document.getElementById('npcModalFoot').style.display = 'none';
  // Contact modal (non-NPC) is also always dark-purple
  const _nonNpcOverlay = document.getElementById('npcOverlay');
  ['oc-megacorp','oc-government','oc-syndicate','oc-gang','oc-fixer_network','oc-cult','oc-other']
    .forEach(c => _nonNpcOverlay.classList.remove(c));
  _nonNpcOverlay.classList.add('npc-overlay-default');
  document.getElementById('npcOverlay').classList.add('open');
  document.body.style.overflow = 'hidden';
}

function removeNonNpcLink(contactId) {
  wsConfirm('Remove this contact link?', async () => {
    await apiFetch(`${API}/contacts/${contactId}`, { method: 'DELETE' });
    const contactsRes = await apiFetch(`${API}/contacts/`);
    contactStore = await contactsRes.json();
    closeNpcModal();
    loadAll();
  });
}

async function toggleCharActive(charId, isActive) {
  await apiFetch(`${API}/characters/${charId}`, {
    method: 'PATCH',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({is_active: !isActive})
  });
  loadAll();
}

// Non-NPC contacts have no character record, so toggle is_active on each owner's contact row.
async function toggleContactActive(contactIds, isActive) {
  await Promise.all((contactIds || []).map(id =>
    apiFetch(`${API}/contacts/${id}`, {
      method: 'PATCH',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({is_active: !isActive})
    })
  ));
  loadAll();
}

let _myCharIds = new Set();

function getMyCharIds() {
  if (isAdminMode()) return new Set();
  return _myCharIds;
}

// Affiliation label for an NPC/PC: the org name, or the deliberate/unknown distinction when the
// character has no org (is_independent True -> "Independent", else "Unknown"). PCs default to True
// (Independent) at the data level; NPCs default False (Unknown). Returns a RAW string; callers esc().
function affiliationLabel(orgObj, isIndependent) {
  return orgObj ? orgObj.name : (isIndependent ? 'Independent' : 'Unknown');
}

function buildContactCard(merged, charMap, orgMap) {
  const org    = merged.organization_id ? orgMap[merged.organization_id] : null;
  const npc    = merged.npc_id ? charMap[merged.npc_id] : null;
  const skills = npc?.contact_skills || [];
  const profileText = merged.description || npc?.description || null;
  const race   = merged.race || npc?.race || null;
  const prof   = merged.profession || npc?.title || npc?.archetype || null;
  // Connection: from NPC character record if linked, else from contact record
  const connVal = npc ? (npc.connection ?? 1) : (merged.connection ?? 1);
  const contactIds = JSON.stringify((merged.owners || []).map(o => o.contact_id).filter(Boolean));
  const cardKey = `cc-${merged.npc_id || merged.name.replace(/\W+/g, '-')}`;

  const raceProf = [race, prof].filter(Boolean).join(' | ');
  // A contact person's availability: linked NPC's is_active, else active if ANY owner row is active.
  // Inactive contacts are hidden from runners (filtered in loadAll); admins get a toggle + overlay.
  const isActive = npc ? (npc.is_active !== false) : (merged.owners || []).some(o => o.is_active !== false);
  const toggleBtn = isAdminMode()
    ? `<button class="card-active-btn ${isActive ? '' : 'card-inactive-btn'}" onclick="event.stopPropagation();${merged.npc_id ? `toggleCharActive(${merged.npc_id},${isActive})` : `toggleContactActive(${contactIds},${isActive})`}" data-tip="${isActive ? 'Mark inactive' : 'Mark active'}">${isActive ? '* active' : 'o activate'}</button>`
    : '';
  const overlay = !isActive ? `<div class="card-inactive-overlay"><div class="card-inactive-lbl">Inactive</div></div>` : '';
  // Prefer the linked NPC's own affiliation (authoritative + can be Independent); non-NPC contacts
  // (gangs/tribes without a character record) fall back to their contact org, else "Unknown".
  const affOrg = npc ? (npc.organization_id ? orgMap[npc.organization_id] : null) : org;
  const orgDisplay = esc(affiliationLabel(affOrg, npc ? npc.is_independent : false));

  const clickHandler = merged.npc_id
    ? `onclick="openNpcModal(${merged.npc_id})" data-tip="View dossier"`
    : `onclick="openNonNpcContactModal(${merged.id})" data-tip="View contact"`;

  const ownerRows = (merged.owners || []).map(o => {
    const ownerChar = charMap[o.owner_id];
    const name = ownerChar ? esc(charName(ownerChar)) : `#${o.owner_id}`;
    return `
      <div class="cc-via-row">
        <span class="cc-via-name">${name}</span>
        <div class="cc-via-ratings">
          <span class="cc-via-lbl">Loyalty</span>
          <span class="cc-via-dots">${loyaltyDots(o.loyalty||0,6)}</span>
          <span class="cc-via-num">${o.loyalty||0}</span>
        </div>
      </div>`;
  });

  return `
    <div class="contact-card cc-clickable" ${clickHandler}>
      ${toggleBtn}
      ${overlay}
      <div class="cc-head">
        <div class="cc-name">${esc(npc ? charName(npc) : merged.name)}</div>
      </div>
      ${raceProf ? `<div style="margin-bottom:6px"><span class="cc-race-prof">${esc(raceProf)}</span></div>` : ''}
      <div class="cc-org"><span class="cc-org-lbl">Affiliation</span><span class="cc-org-sep"> // </span>${orgDisplay}</div>
      <div class="cc-connection-gm" data-tip="${CONNECTION_TIPS[connVal] || ''}">
        <span class="cc-conn-lbl">Connection</span>
        <span class="cc-via-dots">${loyaltyDots(connVal,6)}</span>
        <span class="cc-via-num">${connVal}</span>
      </div>
      <div class="cc-known-via-lbl">Known via</div>
      ${ownerRows.join('')}
      ${skills.length ? `
        <div class="cc-skills">
          <div class="cc-skills-lbl">Services</div>
          ${skills.map(s => `<div class="cc-skill">&#8250; ${esc(s)}</div>`).join('')}
        </div>` : ''}
      ${profileText ? `
        <div class="cc-profile-text desc-clamp-3" id="cc-desc-${cardKey}">${esc(profileText)}</div>
        ${profileText.length > 100 ? `<div><button class="oc-expand-btn" id="cc-xbtn-${cardKey}" onclick="event.stopPropagation();toggleContactDesc('${cardKey}')">[ expand ]</button></div>` : ''}` : ''}
    </div>`;
}

const expandedContacts = {};
function toggleContactDesc(key) {
  expandedContacts[key] = !expandedContacts[key];
  const el  = document.getElementById(`cc-desc-${key}`);
  const btn = document.getElementById(`cc-xbtn-${key}`);
  if (el)  el.classList.toggle('expanded', expandedContacts[key]);
  if (btn) btn.textContent = expandedContacts[key] ? '[ collapse ]' : '[ expand ]';
}

const expandedLocs = {};
function toggleLocDesc(id) {
  expandedLocs[id] = !expandedLocs[id];
  const el  = document.getElementById(`lc-desc-${id}`);
  const btn = document.getElementById(`lc-xbtn-${id}`);
  if (el)  el.classList.toggle('expanded', expandedLocs[id]);
  if (btn) btn.textContent = expandedLocs[id] ? '[ collapse ]' : '[ expand ]';
}

async function toggleLocActive(locId, isActive) {
  await apiFetch(`${API}/locations/${locId}`, {
    method: 'PATCH',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({is_active: !isActive})
  });
  loadAll();
}

function buildLocCard(loc, orgMap) {
  const ctrl = loc.controlling_org_id ? orgMap[loc.controlling_org_id]?.name : null;
  const longDesc = loc.description && loc.description.length > 100;
  const isActive = loc.is_active !== false;
  const toggleBtn = isAdminMode()
    ? `<button class="card-active-btn ${isActive ? '' : 'card-inactive-btn'}" onclick="event.stopPropagation();toggleLocActive(${loc.id},${isActive})" data-tip="${isActive ? 'Mark undiscovered' : 'Mark discovered'}">${isActive ? '* active' : 'o activate'}</button>`
    : '';
  const overlay = !isActive ? `<div class="card-inactive-overlay"><div class="card-inactive-lbl">Inactive</div></div>` : '';
  return `
    <div class="loc-card" onclick="openLocEditModal(${loc.id})" class="clickable" data-tip="View location">
      ${toggleBtn}
      ${overlay}
      <div class="lc-name">${esc(loc.name)}</div>
      <div class="lc-type">${esc(loc.location_type || 'unknown')}</div>
      ${ctrl ? `<div class="lc-ctrl">${esc(ctrl)}</div>` : ''}
      ${loc.description ? `<div class="desc-clamp-3" id="lc-desc-${loc.id}">${esc(loc.description)}</div>` : ''}
      ${longDesc ? `<div><button class="oc-expand-btn" id="lc-xbtn-${loc.id}" onclick="event.stopPropagation();toggleLocDesc(${loc.id})">[ expand ]</button></div>` : ''}
    </div>`;
}

let charRepStore = {};  // char_id -> {street_cred, street_cred_tier, notoriety, notoriety_tier, pa, pa_tier, ...}
const expandedNpcs = {};
function toggleNpcDesc(id) {
  expandedNpcs[id] = !expandedNpcs[id];
  const el  = document.getElementById(`npc-desc-${id}`);
  const btn = document.getElementById(`npc-xbtn-${id}`);
  if (el)  el.classList.toggle('expanded', expandedNpcs[id]);
  if (btn) btn.textContent = expandedNpcs[id] ? '[ collapse ]' : '[ expand ]';
}

const expandedPcs = {};
function togglePcDesc(id) {
  expandedPcs[id] = !expandedPcs[id];
  const el  = document.getElementById(`pc-desc-${id}`);
  const btn = document.getElementById(`pc-xbtn-${id}`);
  if (el)  el.classList.toggle('expanded', expandedPcs[id]);
  if (btn) btn.textContent = expandedPcs[id] ? '[ collapse ]' : '[ expand ]';
}

// Re-apply all in-memory expanded states after DOM is re-rendered by loadAll()
function reapplyExpanded() {
  for (const [id, v] of Object.entries(expandedOrgs)) {
    if (!v) continue;
    const el = document.getElementById(`oc-desc-${id}`); if (el) el.classList.add('expanded');
    const btn = document.getElementById(`oc-xbtn-${id}`); if (btn) btn.textContent = '[ collapse ]';
  }
  for (const [id, v] of Object.entries(expandedNpcs)) {
    if (!v) continue;
    const el = document.getElementById(`npc-desc-${id}`); if (el) el.classList.add('expanded');
    const btn = document.getElementById(`npc-xbtn-${id}`); if (btn) btn.textContent = '[ collapse ]';
  }
  for (const [id, v] of Object.entries(expandedLocs)) {
    if (!v) continue;
    const el = document.getElementById(`lc-desc-${id}`); if (el) el.classList.add('expanded');
    const btn = document.getElementById(`lc-xbtn-${id}`); if (btn) btn.textContent = '[ collapse ]';
  }
  for (const [id, v] of Object.entries(expandedPcs)) {
    if (!v) continue;
    const el = document.getElementById(`pc-desc-${id}`); if (el) el.classList.add('expanded');
    const btn = document.getElementById(`pc-xbtn-${id}`); if (btn) btn.textContent = '[ collapse ]';
  }
  for (const [key, v] of Object.entries(expandedContacts)) {
    if (!v) continue;
    const el = document.getElementById(`cc-desc-${key}`); if (el) el.classList.add('expanded');
    const btn = document.getElementById(`cc-xbtn-${key}`); if (btn) btn.textContent = '[ collapse ]';
  }
}

function buildCharCard(char, orgMap = {}) {
  const race      = char.race || null;
  const archetype = char.archetype || null;
  // PCs: archetype is displayed directly (picker saves archetype, not title)
  // NPCs: title takes precedence (e.g. "Yakuza Underboss"), falling back to archetype
  const display   = char.is_pc ? (archetype || char.title || null) : (char.title || archetype || null);
  const raceProf  = [race, display].filter(Boolean).join(' | ');
  const rep = char.is_pc ? charRepStore[char.id] : null;
  const repStr = rep
    ? `<span style="${repColorStyle(rep.street_cred)}">${esc(rep.street_cred_tier)}</span>`
    : null;
  // Notoriety is its own scale (infamy), shown beside street rep.
  const notStr = rep
    ? `<span style="${repColorStyle(-(rep.notoriety || 0))}">${esc(rep.notoriety_tier || 'None')}</span>`
    : null;
  const paStr = rep ? rep.pa_tier : null;
  const heatVal = rep ? (rep.heat || 0) : 0;
  const heatStr = rep
    ? `<span class="${heatClass(heatVal)}" style="font-size:.6rem;letter-spacing:1px;border:1px solid;padding:1px 6px">${rep.heat_label || heatLabelStr(heatVal)}</span>`
    : null;
  const longDesc = char.description && char.description.length > 120;
  const isActive = char.is_active !== false;

  const isMine = char.is_pc && _myCharIds.has(char.id);
  const isUnclaimed = char.is_pc && !char.is_claimed;

  // NPCs get an admin-only active toggle; inactive NPCs are hidden from runners (filtered in loadAll).
  const canToggle = char.is_pc ? (isAdminMode() || isMine) : isAdminMode();
  const toggleBtn = canToggle
    ? `<button class="card-active-btn ${isActive ? '' : 'card-inactive-btn'}" onclick="event.stopPropagation();toggleCharActive(${char.id},${isActive})" data-tip="${isActive ? 'Mark inactive' : 'Mark active'}">${isActive ? '* active' : 'o activate'}</button>`
    : '';
  const overlay = !isActive ? `<div class="card-inactive-overlay"><div class="card-inactive-lbl">Inactive</div></div>` : '';
  const claimBtn = char.is_pc && !isAdminMode() && isUnclaimed
    ? `<button class="btn btn-green ws-card-action" onclick="event.stopPropagation();claimChar(${char.id})">Claim</button>`
    : '';
  const ownerBadge = char.is_pc && isMine
    ? `<button class="btn ws-card-action" style="color:var(--red);border-color:var(--red)" onclick="event.stopPropagation();releaseChar(${char.id})">Release</button>`
    : '';

  // Every PC's dossier opens regardless of Active -- Active only greys the card (overlay above).
  const cardClass = `char-card ${char.is_pc ? 'is-pc ' : ''}npc-clickable`;
  const clickAttr = char.is_pc
    ? `onclick="openCharEditModal(${char.id})" data-tip="View dossier" style="cursor:pointer;position:relative"`
    : `onclick="openNpcModal(${char.id})" data-tip="View dossier"`;

  return `
    <div class="${cardClass}" ${clickAttr}>
      ${toggleBtn}
      ${overlay}
      <div class="ch-name">${esc(charName(char))}</div>
      ${char.is_pc
        ? `<div><span class="cc-race-prof ${archetypeClass(archetype)}${isAdminMode() ? ' badge-archetype-clickable' : ''}"${isAdminMode() ? ` onclick="event.stopPropagation();editCharArchetype(${char.id})" data-tip="Click to change archetype"` : ''}>${esc(raceProf || archetype || 'UNKNOWN')}${char.owner_name ? ` <span class="cc-owner" data-tip="Player">(${esc(char.owner_name)})</span>` : ''}</span></div>`
        : (raceProf ? `<div><span class="cc-race-prof">${esc(raceProf)}</span></div>` : '')}
      ${!char.is_pc ? (() => { const org = char.organization_id ? orgMap[char.organization_id] : null; return `<div class="cc-org" style="margin-bottom:4px"><span class="cc-org-lbl">Affiliation</span><span class="cc-org-sep"> // </span>${esc(affiliationLabel(org, char.is_independent))}</div>`; })() : ''}
      <div class="ch-meta">
        ${char.nationality ? `<div class="ws-nationality">${esc(char.nationality)}</div>` : ''}
        ${char.description
          ? char.is_pc
            ? `<div class="desc-clamp-3" id="pc-desc-${char.id}" style="margin-top:6px">${esc(char.description)}</div>
               ${longDesc ? `<div><button class="oc-expand-btn" id="pc-xbtn-${char.id}" onclick="event.stopPropagation();togglePcDesc(${char.id})">[ expand ]</button></div>` : ''}`
            : `<div class="desc-clamp-3" id="npc-desc-${char.id}" style="margin-top:6px">${esc(char.description)}</div>
               ${longDesc ? `<div><button class="oc-expand-btn" id="npc-xbtn-${char.id}" onclick="event.stopPropagation();toggleNpcDesc(${char.id})">[ expand ]</button></div>` : ''}`
          : ''}
        ${repStr ? `<div class="ch-finance ws-ch-stat" style="margin-top:4px"><span style="color:var(--steel-blue)">STREET REP: </span>${repStr}</div>` : ''}
        ${notStr ? `<div class="ch-finance ws-ch-stat"><span style="color:var(--steel-blue)">NOTORIETY: </span>${notStr}</div>` : ''}
        ${paStr  ? `<div class="ch-finance ws-ch-stat" style="color:var(--steel-blue)" data-tip="${PA_TIPS[paStr] || ''}">PUBLIC AWARENESS: ${paStr}</div>` : ''}
        ${heatStr && isAdminMode()
          ? `<div class="ch-finance ws-ch-stat"><span style="color:var(--steel-blue)">HEAT: </span>${heatStr} <span style="color:var(--text-dim);font-size:.58rem">(${heatVal})</span></div>`
          : heatStr && isMine
          ? `<div class="ch-finance ws-ch-stat"><span style="color:var(--steel-blue)">HEAT: </span>${heatStr}</div>`
          : ''}
      </div>
      ${claimBtn}${ownerBadge}
    </div>`;
}

function section(key, title, html, manageUrl) {
  const manageLink = manageUrl ? `<a href="${manageUrl}" class="sec-manage-link">Manage</a>` : '';
  return `
    <div class="section-head" id="sec-head-${key}">
      <span>${esc(title)}</span>
      <span class="flex-1"></span>
      ${manageLink}
    </div>
    <div id="sec-body-${key}">
      ${html}
    </div>
    <hr class="rule">`;
}

// -- Faction Reputation ----------------------------------------
const _standingsStore = {};  // charId -> standings array; populated in buildFactionRepSection
const STANDING_TIERS = [
  [-10, -7, 'hostile'],
  [ -6, -3, 'unfriendly'],
  [ -2,  2, 'neutral'],
  [  3,  6, 'friendly'],
  [  7, 10, 'allied'],
];
function standingLabel(val) {
  val = Math.max(-10, Math.min(10, val || 0));
  for (const [lo, hi, label] of STANDING_TIERS) {
    if (val >= lo && val <= hi) return label;
  }
  return 'neutral';
}
function standingClass(label) {
  const map = { hostile: 'std-hostile', unfriendly: 'std-unfriendly', neutral: 'std-neutral', friendly: 'std-friendly', allied: 'std-allied' };
  return map[label] || 'std-neutral';
}

function buildFactionRepSection(activePcs, repStore, myCharIds) {
  const admin = isAdminMode();
  const cards = [];

  for (const pc of activePcs) {
    const repData   = repStore[pc.id] || {};
    const standings = repData.standings || [];

    if (admin) {
      // Admin: all PCs, all non-zero standings, with +/- controls + edit button
      // Known standings first, hidden ones below (each group keeps the server's alphabetical order).
      const nonZero = standings.filter(s => s.standing !== 0)
        .sort((a, b) => (a.known === false) - (b.known === false));
      _standingsStore[pc.id] = standings;  // store for editor lookup
      const rows = nonZero.map(s => `
        <div class="faction-row">
          <span class="faction-org" title="${esc(s.org_name)}">${esc(s.org_name)}</span>
          <span class="${standingClass(s.label)}">${esc(s.label)}</span>
          <span class="faction-val">(${s.standing > 0 ? '+' : ''}${s.standing})</span>
          ${standingEye(s.known !== false)}
        </div>`).join('');
      cards.push(`
        <div class="faction-pc-card">
          <div class="faction-pc-name" style="display:flex;justify-content:space-between;align-items:center">
            <span>${esc(charName(pc))}</span>
            <button class="btn btn-sm" style="color:var(--cyan);border-color:#0a2a3a"
              onclick="openStandingEditor(${pc.id})">Edit</button>
          </div>
          ${nonZero.length
            ? rows
            : '<div class="dim-label">No recorded standings</div>'}
        </div>`);
    } else {
      // Runner: only my PCs, only explicitly non-neutral standings
      if (!myCharIds.has(pc.id)) continue;
      const notable = standings.filter(s => Math.abs(s.standing) > 2);
      if (!notable.length) continue;
      const rows = notable.map(s => `
        <div class="faction-row">
          <span class="faction-org" title="${esc(s.org_name)}">${esc(s.org_name)}</span>
          <span class="${standingClass(s.label)}">${esc(s.label)}</span>
        </div>`).join('');
      cards.push(`
        <div class="faction-pc-card">
          <div class="faction-pc-name">${esc(charName(pc))}</div>
          ${rows}
        </div>`);
    }
  }

  if (!cards.length) {
    return admin
      ? '<div class="empty-msg" style="margin:10px 0">No faction standings on record for any active PC.</div>'
      : '<div class="empty-msg" style="margin:10px 0">No notable faction ties on record for your runners.</div>';
  }
  return `<div class="faction-grid">${cards.join('')}</div>`;
}

// -- Standing Editor -----------------------------------------
let _seCharId   = null;
let _seCharName = null;
let _seOrgData  = [];   // [{org_id, org_name, standing_id, standing}]

function openStandingEditor(charId) {
  pausePoll();
  const pc = charMapStore[charId];
  const seName = pc ? charName(pc) : `Character #${charId}`;
  const standings = _standingsStore[charId] || [];
  _seCharId   = charId;
  _seCharName = seName;
  // Merge existing standings with all active orgs
  const standingByOrg = {};
  for (const s of standings) standingByOrg[s.org_id] = s;
  _seOrgData = Object.values(orgStore)
    .filter(o => o.is_active)
    .sort((a,b) => a.name.localeCompare(b.name))
    .map(o => ({
      org_id:     o.id,
      org_name:   o.name,
      standing_id: standingByOrg[o.id]?.id ?? null,
      standing:   standingByOrg[o.id]?.standing ?? 0,
      saved:      standingByOrg[o.id]?.standing ?? 0,   // value on the server (auto-save diff)
      known:      standingByOrg[o.id]?.known ?? true,   // false: hidden from the runner
      savedKnown: standingByOrg[o.id]?.known ?? true,
    }))
    // Known first, hidden at the bottom; alphabetical within each. Set when the editor opens, so a
    // row toggled now doesn't jump away from the pointer.
    .sort((a, b) => (!a.known) - (!b.known));
  document.getElementById('seTitle').textContent = `Faction Standings // ${seName}`;
  document.getElementById('sePcBadge').innerHTML = '';
  renderStandingEditor();
  document.getElementById('standingEditorOverlay').classList.add('open');
  standingSaver.open();
}

// Whether the runner knows a standing: a bright eye if they do, a grey one if it's hidden (GM-only).
// With an editor row index it's a toggle button; without one it's a plain marker.
const EYE_SVG = '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" '
  + 'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z"/>'
  + '<circle cx="12" cy="12" r="3"/></svg>';
function standingEye(known, idx) {
  const cls = `ws-eye ${known ? 'is-known' : 'is-hidden'}`;
  const tip = known ? 'The runner knows this standing' : 'Hidden: the runner does not know this yet';
  if (idx === undefined) return `<span class="${cls}" data-tip="${tip}" aria-label="${tip}">${EYE_SVG}</span>`;
  return `<button type="button" class="${cls}" data-tip="${tip} (click to toggle)" aria-label="${tip}"
    aria-pressed="${known}" onclick="seToggleKnown(${idx}, this)">${EYE_SVG}</button>`;
}

// Updates the button in place: the auto-saver's click listener only saves for a button that is
// still inside the modal, so re-rendering the rows here would drop the save.
function seToggleKnown(idx, btn) {
  const known = !_seOrgData[idx].known;
  _seOrgData[idx].known = known;
  const tip = known ? 'The runner knows this standing' : 'Hidden: the runner does not know this yet';
  btn.classList.toggle('is-known', known);
  btn.classList.toggle('is-hidden', !known);
  btn.setAttribute('aria-pressed', String(known));
  btn.setAttribute('aria-label', tip);
  btn.dataset.tip = `${tip} (click to toggle)`;
}

function renderStandingEditor() {
  const rows = _seOrgData.map((o, i) => {
    const val = o.standing;
    const cls = standingClass(standingLabel(val));
    return `
      <div class="faction-row ws-se-row">
        <span class="faction-org ws-se-org" title="${esc(o.org_name)}">${esc(o.org_name)}</span>
        <input type="number" class="se-val ws-se-input" data-idx="${i}"
          value="${val}" min="-10" max="10"
          oninput="seUpdateLabel(this,${i})">
        <span class="se-label ws-se-label ${cls}" id="se-lbl-${i}">${standingLabel(val)}</span>
        ${standingEye(o.known, i)}
      </div>`;
  }).join('');
  document.getElementById('seBody').innerHTML = rows ||
    '<div class="ws-empty" style="padding:16px">No active organizations found.</div>';
}

function seUpdateLabel(input, idx) {
  const val = Math.max(-10, Math.min(10, parseInt(input.value) || 0));
  input.value = val;
  _seOrgData[idx].standing = val;
  const lbl = document.getElementById(`se-lbl-${idx}`);
  if (lbl) {
    const l = standingLabel(val);
    lbl.textContent = l;
    lbl.className = `se-label ws-se-label ${standingClass(l)}`;
  }
}

function closeStandingEditor() {
  if (!wsIsOpen('standingEditorOverlay')) return;
  resumePoll();
  document.getElementById('standingEditorOverlay').classList.remove('open');
  wsReloadIfSaved();
}

// Auto-save target: write only the rows whose value or known flag changed since the last save. A
// row that goes back to 0 is deleted; a new non-zero row is created and remembers its id, so a later
// edit updates it instead of creating a duplicate.
async function saveStandingEditor() {
  const changes = _seOrgData.filter(o => o.standing !== o.saved || o.known !== o.savedKnown);
  const failed = [];
  for (const o of changes) {
    const want = o.standing;
    try {
      if (o.standing_id !== null && want === 0) {
        const r = await apiFetch(`${API}/reputation/standings/${o.standing_id}`, { method: 'DELETE' });
        if (!r.ok && r.status !== 204) await apiThrow(r);
        o.standing_id = null;
      } else if (o.standing_id !== null) {
        const r = await apiFetch(`${API}/reputation/standings/${o.standing_id}`, {
          method: 'PATCH',
          body: JSON.stringify({ standing: want, known: o.known }),
        });
        if (!r.ok) await apiThrow(r);
      } else if (want !== 0) {
        const r = await apiFetch(`${API}/reputation/standings`, {
          method: 'POST',
          body: JSON.stringify({
            character_id:    _seCharId,
            organization_id: o.org_id,
            standing:        want,
            known:           o.known,
          }),
        });
        if (!r.ok) await apiThrow(r);
        o.standing_id = (await r.json()).id ?? null;
      }
      o.saved = want;
      o.savedKnown = o.known;
      _wsSaved = true;
    } catch(e) {
      failed.push(o.org_name);
      console.warn(`Standing save failed for ${o.org_name}:`, e);
    }
  }
  if (failed.length) throw new Error(`${failed.length} standing(s) failed (${failed.join(', ')})`);
}
const standingSaver = wsSaver('standingEditorOverlay', 'standingFoot', saveStandingEditor,
  () => JSON.stringify(_seOrgData.map(o => [o.standing, o.known])));
async function requestCloseStanding() {
  if (wsIsOpen('standingEditorOverlay') && await standingSaver.flush()) closeStandingEditor();
}

async function resetPcData() {
  wsConfirm(
    'Reset ALL PC heat, reputation scores, and org standings to baseline? This cannot be undone.',
    async () => {
      try {
        const res = await apiFetch(`${API}/reputation/reset-pc-data`, {
          method: 'POST',
        });
        if (!res.ok) await apiThrow(res);
        await loadAll();
      } catch(e) {
        wsAlert(`Reset failed: ${e.message}`);
      }
    },
    'Reset All PC Data'
  );
}

// -- Org grouping config ---------------------------------------
// Maps every known org_type value -> canonical display group
const TYPE_GROUP = {
  'megacorp':              'megacorp',
  'government':            'government',
  'nation-state':          'government',
  'security contractor':   'government',
  'corporation':           'megacorp',
  'syndicate':             'syndicate',
  'crime syndicate':       'syndicate',
  'gang':                  'gang',
  'fixer_network':         'fixer_network',
  'cult':                  'cult',
  'political organization':'cult',
  'other':                 'other',
};
const ORG_ORDER  = ['megacorp','government','syndicate','gang','fixer_network','cult','other'];
const ORG_LABELS = {
  megacorp:   'Corporations & Megacorporations',
  government: 'Law Enforcement & Government',
  syndicate:  'Organized Crime -- Syndicates',
  gang:       'Street Gangs',
  fixer_network: 'Fixer Networks',
  cult:       'Cults & Fringe Groups',
  other:      'Other Organizations',
};

// -- LTG / Org-edit helpers ------------------------------------
const OE_VIS_ORDER   = { listed: 0, unlisted: 1, black: 2 };
const OE_COLOR_ORDER = { blue: 0, green: 1, orange: 2, red: 3, black: 4 };
function oeRatingSort(r) {
  if (!r) return 999;
  const [c, n] = r.toLowerCase().split('-');
  return (OE_COLOR_ORDER[c] ?? 5) * 100 + (parseInt(n) || 0);
}
const OE_VIS_OPTS = `<option value="listed">Listed</option><option value="unlisted">Unlisted</option><option value="black">Black</option>`;

// buildLTGCodeOpts / buildSecValOpts / parseSan live in shared.js

  const OE_DEFAULT_RTG = 'NA/UCAS-SEA';

let oeRTGs = [];
let oeTelecomCount = 0;
let oeHostCount = 0;
let oeDivisionCount = 0;

// Load RTGs once at startup (they rarely change)
(async function() {
  try {
    const r = await apiFetch(`${API}/rtgs/`);
    oeRTGs = r.ok ? (await r.json()).sort((a, b) => a.code.localeCompare(b.code)) : [];
  } catch(e) { console.warn('RTG load failed', e.message); }
})();

function oeBuildRTGOptions(selected) {
  return '<option value="">-- Select RTG --</option>' +
    oeRTGs.map(r => `<option value="${esc(r.code)}"${r.code===selected?' selected':''}>${esc(r.code)} -- ${esc(r.region||'')}</option>`).join('');
}

function oeGenerateLTG() {
  const existing = new Set();
  Object.values(orgStore).forEach(o => (o.ltgs||[]).forEach(l => { if (l.ltg) existing.add(l.ltg.toUpperCase()); }));
  document.querySelectorAll('#oeHostBody [data-field="ltg"]').forEach(el => { if (el.value.trim()) existing.add(el.value.trim().toUpperCase()); });
  const HEX = '0123456789ABCDEF';
  let code;
  do { code = Array.from({length:5}, () => HEX[Math.floor(Math.random()*16)]).join(''); } while (existing.has(code));
  return code;
}

function oeFormatTelecom(input) {
  const digits = input.value.replace(/\D/g,'').slice(0,10);
  if (!digits.length) { input.value=''; return; }
  if (digits.length<=3) { input.value='('+digits; return; }
  if (digits.length<=6) { input.value='('+digits.slice(0,3)+') '+digits.slice(3); return; }
  input.value='('+digits.slice(0,3)+') '+digits.slice(3,6)+'-'+digits.slice(6);
}

function oeEnforceIdCode(input) {
  input.value = input.value.replace(/[^A-Za-z0-9\-]/g,'').slice(0,8).toUpperCase();
}

function oeAddTelecom(data) {
  const tbody = document.getElementById('oeTelecomBody');
  document.getElementById('oeEmptyTelecom')?.remove();
  oeTelecomCount++;
  const id = `oe_tc_${oeTelecomCount}`;
  const tr = document.createElement('tr');
  tr.id = id;
  const selVis = OE_VIS_OPTS.replace(`value="${data?.visibility||'listed'}"`, `value="${data?.visibility||'listed'}" selected`);
  tr.innerHTML = `
    <td><input type="text" placeholder="(206) 555-0100" data-field="number" value="${esc(data?.number||'')}" inputmode="tel"></td>
    <td><input type="text" placeholder="Main switchboard..." data-field="description" value="${esc(data?.description||'')}"></td>
    <td><select data-field="visibility">${selVis}</select></td>
    <td class="gm-only" style="width:28px;text-align:center;padding:0 4px"><input type="checkbox" class="chk-reveal" data-field="revealed" ${data?.revealed ? 'checked' : ''} data-tip="Reveal to players"></td>
    <td class="gm-only"><button type="button" class="btn btn-red" onclick="oeRemoveRow('${id}','oeTelecomBody','oeEmptyTelecom',5)">x</button></td>`;
  const numInput = tr.querySelector('[data-field="number"]');
  numInput.addEventListener('input', () => oeFormatTelecom(numInput));
  tbody.appendChild(tr);
}

function oeAddHost(data) {
  const tbody = document.getElementById('oeHostBody');
  document.getElementById('oeEmptyHost')?.remove();
  oeHostCount++;
  const id = `oe_host_${oeHostCount}`;
  const tr = document.createElement('tr');
  tr.id = id;
  const ltgCode    = data?.ltg || oeGenerateLTG();
  const defaultRTG = data?.rtg ?? OE_DEFAULT_RTG;
  const selVis    = OE_VIS_OPTS.replace(`value="${data?.visibility||'listed'}"`, `value="${data?.visibility||'listed'}" selected`);
  const { code: secCode, value: secVal } = parseSan(data?.san_access_rating);
  tr.innerHTML = `
    <td><select data-field="rtg" style="min-width:115px">${oeBuildRTGOptions(defaultRTG)}</select></td>
    <td><input type="text" data-field="ltg" value="${esc(ltgCode)}" style="width:70px;color:var(--text-dim)" readonly data-tip="Auto-generated LTG code"></td>
    <td><input type="text" placeholder="ID001" data-field="id_code" value="${esc(data?.id_code||'')}" style="width:105px"></td>
    <td><input type="text" placeholder="Description..." data-field="description" value="${esc(data?.description||'')}"></td>
    <td style="white-space:nowrap"><div style="display:flex;gap:3px">
      <select data-field="san_access_code" style="width:91px">${buildLTGCodeOpts(secCode)}</select>
      <select data-field="san_access_value" style="width:54px">${buildSecValOpts(secVal)}</select>
    </div></td>
    <td><select data-field="visibility" style="width:90px">${selVis}</select></td>
    <td class="gm-only" style="width:28px;text-align:center;padding:0 4px"><input type="checkbox" class="chk-reveal" data-field="revealed" ${data?.revealed ? 'checked' : ''} data-tip="Reveal to players"></td>
    <td class="gm-only"><button type="button" class="btn btn-red" onclick="oeRemoveRow('${id}','oeHostBody','oeEmptyHost',8)">x</button></td>`;
  const idInput = tr.querySelector('[data-field="id_code"]');
  idInput.addEventListener('input', () => oeEnforceIdCode(idInput));
  tbody.appendChild(tr);
}

function oeRemoveRow(id, tbodyId, emptyId, cols) {
  document.getElementById(id)?.remove();
  const tbody = document.getElementById(tbodyId);
  if (!tbody.querySelector(`tr:not(#${emptyId})`)) {
    const tr = document.createElement('tr');
    tr.id = emptyId;
    tr.innerHTML = `<td colspan="${cols}" class="empty-msg">None defined</td>`;
    tbody.appendChild(tr);
  }
}

function oeGetTableData(tbodyId, emptyId, fields) {
  return Array.from(document.querySelectorAll(`#${tbodyId} tr:not(#${emptyId})`)).map(row => {
    const obj = {};
    fields.forEach(f => { const el = row.querySelector(`[data-field="${f}"]`); obj[f] = el ? (el.type === 'checkbox' ? el.checked : (el.value?.trim() || null)) : null; });
    return obj;
  }).filter(obj => Object.values(obj).some(v => v !== null && v !== false && v !== ''));
}

function oeGetLTGs() {
  const telecoms = oeGetTableData('oeTelecomBody', 'oeEmptyTelecom', ['number','description','visibility','revealed'])
    .map(t => ({ type:'telecom', ...t }))
    .sort((a,b) => (OE_VIS_ORDER[a.visibility]??9) - (OE_VIS_ORDER[b.visibility]??9));
  const hosts = oeGetTableData('oeHostBody', 'oeEmptyHost', ['rtg','ltg','id_code','description','san_access_code','san_access_value','visibility','revealed'])
    .map(({ san_access_code: code, san_access_value: val, ...rest }) => ({
      type: 'matrix_host',
      san_access_rating: (code && val) ? `${code}-${val}` : null,
      ...rest,
    }))
    .sort((a,b) => {
      const vd = (OE_VIS_ORDER[a.visibility]??9) - (OE_VIS_ORDER[b.visibility]??9);
      return vd !== 0 ? vd : oeRatingSort(a.san_access_rating) - oeRatingSort(b.san_access_rating);
    });
  return [...telecoms, ...hosts];
}

// -- Org Edit Modal --------------------------------------------
const PREDEFINED_ORG_TYPES = [
  'megacorp','corporation','security contractor',
  'government','nation-state',
  'crime syndicate','gang',
  'fixer_network','political organization','cult',
];

function onOeOrgTypeChange() {
  const val = document.getElementById('oe-org_type').value;
  document.getElementById('oe-org_type-custom-wrap').style.display = val === 'Custom' ? '' : 'none';
}

const OE_TIER_NAMES = {1:'Street Level',2:'Local / District',3:'City-Wide',4:'Regional',5:'National / AAA',6:'Global / AAA+'};
let oeTierVal = 1;
let oeEditingId = null;
let oeLeaderCount = 0;

function oeSetTier(n) {
  oeTierVal = n;
  document.getElementById('oeTierName').textContent = OE_TIER_NAMES[n] || '';
  document.querySelectorAll('[data-oe-tier]').forEach(d => d.classList.toggle('on', parseInt(d.dataset.oeTier) === n));
}

function oeAddLeader(data) {
  const tbody = document.getElementById('oeLeadBody');
  document.getElementById('oeEmptyLead')?.remove();
  oeLeaderCount++;
  const id = `oe_lead_${oeLeaderCount}`;
  const tr = document.createElement('tr');
  tr.id = id;
  tr._leaderData = {...(data || {})};
  // A new executive starts revealed; leaders without a visibility key predate the flag and are listed.
  const revealed = data ? isRevealedEntry(data, 'listed') : true;
  tr.innerHTML = `
    <td><input type="text" placeholder="Name..." data-field="name" value="${esc(data?.name||'')}"></td>
    <td><input type="text" placeholder="CEO, Oyabun..." data-field="title" value="${esc(data?.title||'')}"></td>
    <td><input type="text" placeholder="Notes..." data-field="notes" value="${esc(data?.notes||'')}"></td>
    <td class="gm-only text-center"><input type="checkbox" class="chk-reveal" data-field="revealed" ${revealed ? 'checked' : ''} data-tip="Reveal to players"></td>
    <td class="gm-only"><button type="button" class="btn btn-red" onclick="oeRemoveLeader('${id}')">x</button></td>`;
  tbody.appendChild(tr);
}

function oeRemoveLeader(id) {
  document.getElementById(id)?.remove();
  const tbody = document.getElementById('oeLeadBody');
  if (!tbody.querySelector('tr:not(#oeEmptyLead)')) {
    const tr = document.createElement('tr');
    tr.id = 'oeEmptyLead';
    tr.innerHTML = '<td colspan="5" class="empty-msg">No executives defined</td>';
    tbody.appendChild(tr);
  }
}

function oeGetLeadership() {
  return Array.from(document.querySelectorAll('#oeLeadBody tr:not(#oeEmptyLead)')).map(row => {
    const leader = {...(row._leaderData || {})};
    row.querySelectorAll('[data-field]').forEach(el => {
      leader[el.dataset.field] = el.type === 'checkbox' ? el.checked : (el.value.trim() || null);
    });
    return setRevealedEntry(leader, leader.revealed);
  }).filter(leader => leader.name || leader.title);
}

const OE_DIVISION_KIND_OPTS = `
  <option value="division">Division</option>
  <option value="subsidiary">Subsidiary</option>
  <option value="department">Department</option>
  <option value="unit">Unit</option>
  <option value="branch">Branch</option>`;

function oeNewDivisionId() {
  return globalThis.crypto.randomUUID();
}

function oeAddDivision(data) {
  const tbody = document.getElementById('oeDivisionBody');
  document.getElementById('oeEmptyDivision')?.remove();
  oeDivisionCount++;
  const rowId = `oe_division_${oeDivisionCount}`;
  const row = document.createElement('tr');
  row.id = rowId;
  row._divisionData = {...(data || {})};
  row.innerHTML = divisionRowHtml(data, data?.id || oeNewDivisionId(), OE_DIVISION_KIND_OPTS,
    `oeRemoveRow('${rowId}','oeDivisionBody','oeEmptyDivision',1)`);
  tbody.appendChild(row);
}

function oeGetDivisions() {
  return sortDivisions(Array.from(document.querySelectorAll('#oeDivisionBody tr:not(#oeEmptyDivision)'))
    .map(readDivisionRow).filter(division => division.name));
}

function oeGetChecked(listId) {
  return Array.from(document.querySelectorAll(`#${listId} input.rel-chk:checked`)).map(cb => parseInt(cb.value));
}

function oeGetRevealed(listId) {
  return Array.from(document.querySelectorAll(`#${listId} input.rev-chk:checked`)).map(cb => parseInt(cb.value));
}

function oeRenderRelations(currentOrgId) {
  const orgs = Object.values(orgStore).filter(o => o.id !== currentOrgId);
  const org = orgStore[currentOrgId];
  const allySet     = new Set(org?.ally_ids          || []);
  const enemySet    = new Set(org?.enemy_ids         || []);
  const revAllySet  = new Set(org?.revealed_ally_ids  || []);
  const revEnemySet = new Set(org?.revealed_enemy_ids || []);

  if (!isAdminMode()) {
    // Runner view: show only revealed relationships as read-only text
    [['oeAllyList', allySet, revAllySet], ['oeEnemyList', enemySet, revEnemySet]].forEach(([lid, set, revSet]) => {
      const visible = orgs.filter(o => set.has(o.id) && revSet.has(o.id));
      document.getElementById(lid).innerHTML = visible.length
        ? visible.map(o => `<div class="npc-skill">&#8250; ${esc(o.name)} <span class="ws-dim-tier">[T${o.tier}]</span></div>`).join('')
        : '<div class="ws-empty">None on record</div>';
    });
    return;
  }

  // Admin view: checkbox + reveal toggle per org
  [['oeAllyList', allySet, revAllySet], ['oeEnemyList', enemySet, revEnemySet]].forEach(([lid, set, revSet]) => {
    document.getElementById(lid).innerHTML = orgs.length
      ? orgs.map(o => `
        <label class="chk-item">
          <input type="checkbox" value="${o.id}" class="rel-chk chk-select" ${set.has(o.id) ? 'checked' : ''}>
          <span>${esc(o.name)} <span class="ws-dim-tier">[T${o.tier}]</span></span>
          <span style="margin-left:auto">
            <input type="checkbox" value="${o.id}" class="rev-chk chk-reveal" ${revSet.has(o.id) ? 'checked' : ''} data-tip="Reveal to players">
          </span>
        </label>`).join('')
      : '<div class="ws-empty" style="padding:8px">No other organizations</div>';
  });
}

// -- Org <-> Runner affiliation (gang/tribe only) --------------
// NONE/GANG/TRIBE segmented buttons back a hidden #oe-affiliation_contact_type input (so every reader
// still uses .value). Active = btn-green, inactive = btn-ghost.
function _oeAffSetUI(val) {
  const v = val || '';
  document.getElementById('oe-affiliation_contact_type').value = v;
  document.querySelectorAll('#oe-aff-seg .btn').forEach(b => {
    const on = b.dataset.affval === v;
    b.classList.toggle('btn-green', on);
    b.classList.toggle('btn-ghost', !on);
  });
}
function setOeAffType(val) { _oeAffSetUI(val); renderOrgAffiliations(oeEditingId); }

// Only orgs flagged Gang/Tribe (affiliation_contact_type) can have runners affiliated. Linking a
// runner spawns a contact of that type (npc_id NULL -- the gang/tribe itself, promoting a matching
// chargen contact instead of duplicating) plus a neutral faction-standing tie; that npc_id-NULL
// contact is what the backend 2x rep-weighting keys off. Admin-only.
async function renderOrgAffiliations(orgId) {
  const wrap = document.getElementById('oeAffiliatedRunners');
  if (!wrap) return;
  const affType = (document.getElementById('oe-affiliation_contact_type') || {}).value || null;
  const section = document.getElementById('oeAffiliatedSection');
  if (section) section.style.display = (orgId && affType && isAdminMode()) ? '' : 'none';
  if (!orgId || !affType || !isAdminMode()) { wrap.innerHTML = ''; return; }
  wrap.innerHTML = '<div class="dim-label">Loading...</div>';
  let pcs = [], standings = [], contacts = [];
  try {
    const [pcRes, stRes, ctRes] = await Promise.all([
      apiFetch(`${API}/characters/?is_pc=true`),
      apiFetch(`${API}/reputation/standings?organization_id=${orgId}`),
      apiFetch(`${API}/contacts/?organization_id=${orgId}`),
    ]);
    if (pcRes.ok) pcs = await pcRes.json();
    if (stRes.ok) standings = await stRes.json();
    if (ctRes.ok) contacts = await ctRes.json();
  } catch (e) { /* leave empty on failure */ }
  const pcById = {}; pcs.forEach(p => { pcById[p.id] = p; });
  const standingByChar = {}; standings.forEach(s => { standingByChar[s.character_id] = s; });
  // Affiliation = a gang/tribe contact (npc_id null) owned by a PC. Every affiliated runner is
  // listed, active or not (an inactive runner's tie and standing still exist); only active
  // runners are offered for a new link.
  const affByChar = {};
  contacts.forEach(c => { if (c.npc_id == null && pcById[c.owner_id]) affByChar[c.owner_id] = c; });
  const linked = pcs.filter(p => affByChar[p.id]);
  const available = pcs.filter(p => p.is_active !== false && !affByChar[p.id]);

  const rows = linked.map(p => {
    const s = standingByChar[p.id];
    const val = s ? s.standing : 0;
    return `<div class="promote-row">
      <span class="promote-runner">${esc(p.name)}${p.is_active === false ? ' <span style="color:#555;font-size:0.6rem">(inactive)</span>' : ''}</span>
      <span class="promote-meta">(${val > 0 ? '+' : ''}${val})</span>
      <button class="promote-remove" onclick="unlinkOrgRunner(${p.id},${orgId})" data-tip="Remove affiliation">x</button>
    </div>`;
  }).join('');

  const addForm = available.length ? `
    <div class="promote-add-form" id="orgAffAddForm" style="display:none">
      <select id="orgAffPcSel" class="promote-select">
        ${available.map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join('')}
      </select>
      <button class="btn btn-green btn-sm" onclick="linkOrgRunner(${orgId})">Link</button>
      <button class="btn btn-ghost btn-sm" onclick="document.getElementById('orgAffAddForm').style.display='none'">Cancel</button>
    </div>
    <button class="btn btn-amber btn-sm mt-6" onclick="const f=document.getElementById('orgAffAddForm');f.style.display=f.style.display==='none'?'':'none'">+ Link Runner</button>
  ` : (linked.length ? '<div class="promote-all-linked">All active runners already affiliated.</div>' : '<div class="promote-all-linked">No active PC runners found.</div>');

  wrap.innerHTML = (rows || '<div class="dim-label">No runners affiliated.</div>') + addForm;
}

async function linkOrgRunner(orgId) {
  const sel = document.getElementById('orgAffPcSel');
  if (!sel) return;
  const charId = parseInt(sel.value);
  if (!charId) return;
  // Atomic server-side: creates/promotes the gang/tribe contact + ensures a standing tie without
  // resetting an accumulated standing (see organizations.affiliate_runner).
  const r = await apiFetch(`${API}/organizations/${orgId}/affiliate`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ character_id: charId }),
  });
  if (!r.ok) { wsAlert('Failed to affiliate runner with organization.'); return; }
  renderOrgAffiliations(orgId);
  loadAll();
}

function unlinkOrgRunner(charId, orgId) {
  wsConfirm("Remove this runner's affiliation? Their gang/tribe contact is removed, but their accumulated standing is kept.", async () => {
    const r = await apiFetch(`${API}/organizations/${orgId}/affiliate/${charId}`, { method: 'DELETE' });
    if (!r.ok && r.status !== 204) { wsAlert('Failed to remove affiliation.'); return; }
    renderOrgAffiliations(orgId);
    loadAll();
  });
}

function renderOrgDossierView(org) {
  const allyIds  = (org.revealed_ally_ids  || []);
  const enemyIds = (org.revealed_enemy_ids || []);
  const allies   = allyIds.map(id => orgStore[id]).filter(Boolean);
  const enemies  = enemyIds.map(id => orgStore[id]).filter(Boolean);

  const typeLabel = (org.org_type || 'UNKNOWN').toUpperCase();
  const tier      = org.tier || 1;
  const isActive  = org.is_active !== false;
  const statusDot = isActive
    ? `<span class="text-green">&#9679; ACTIVE</span>`
    : `<span class="text-dim">&#9675; INACTIVE</span>`;

  // Leadership -- two-column grid: name | title (aligned, close together)
  const leads = (org.leadership || []);
  const leadHtml = leads.length
    ? `<div class="dossier-cmd-grid">${leads.map(l =>
        `<span style="color:var(--text-bright);font-size:.75rem">&#8250; ${esc(l.name)}</span><span class="dossier-cmd-title">${esc(l.title||'')}</span>`
      ).join('')}</div>`
    : `<div class="ws-empty">None on record</div>`;

  const divisions = org.divisions || [];
  const divisionHtml = divisions.length
    ? divisions.map(division => {
        const leaders = (division.leadership || []).map(leader =>
          `<div class="dossier-field"><span class="df-label">${esc(leader.name||'')}</span><span class="df-val">${esc(leader.title||'')}</span></div>`
        ).join('');
        return `
        <div class="npc-skill">
          <span style="color:var(--text-bright)">&#8250; ${esc(division.name)}</span>
          <span class="ws-dim-tier">[${esc((division.kind||'division').toUpperCase())}]</span>
          ${division.description ? `<div class="text-dim">${esc(division.description)}</div>` : ''}
          ${leaders}
        </div>`;
      }).join('')
    : `<div class="ws-empty">None on record</div>`;

  // Relationships
  const makeRelList = orgs => orgs.length
    ? orgs.map(o => `<div class="npc-skill">&#8250; <span style="color:var(--text-bright)">${esc(o.name)}</span> <span class="ws-dim-tier">[T${o.tier}]</span></div>`).join('')
    : `<div class="ws-empty">None on record</div>`;

  // LTG/Network
  const visLtgs = (org.ltgs || []).filter(e => e.visibility === 'listed' || e.revealed);
  const telecoms = visLtgs.filter(e => e.type === 'telecom');
  const hosts    = visLtgs.filter(e => e.type === 'matrix_host');

  const disposBadge = v => {
    if (v === 'listed')   return `<span class="disp-listed">LISTED</span>`;
    if (v === 'unlisted') return `<span class="disp-unlisted">UNLISTED</span>`;
    if (v === 'black')    return `<span class="disp-black">BLACK</span>`;
    return `<span style="color:var(--text-dim);font-size:.65rem">${esc(v||'')}</span>`;
  };

  const telecomGridHeader = `
    <span class="dim-label">IDENTIFIER</span>
    <span class="dim-label">DESCRIPTION</span>
    <span></span>
    <span style="color:var(--text-dim);font-size:.62rem;letter-spacing:.07em;text-align:right">DISPOSITION</span>`;

  const hostGridHeader = `
    <span class="dim-label">IDENTIFIER</span>
    <span class="dim-label">DESCRIPTION</span>
    <span class="dim-label">RATING</span>
    <span class="dim-label" style="text-align:right">DISPOSITION</span>`;

  const telecomHtml = telecoms.length
    ? `<div class="dossier-net-grid">${telecomGridHeader}${telecoms.map(t =>
        `<span style="color:var(--cyan)">&#8250; ${esc(t.number)}</span>
         <span class="text-dim">${esc(t.description||'')}</span>
         <span></span>
         <span class="dossier-net-disp">${disposBadge(t.visibility)}</span>`
      ).join('')}</div>`
    : `<div class="ws-empty">No public telecom listings</div>`;

  const hostHtml = hosts.length
    ? `<div class="dossier-net-grid">${hostGridHeader}${hosts.map(h =>
        `<span><span class="text-amber">&#8250; ${esc(h.rtg)}</span><span class="text-dim"> // </span><span style="color:var(--green-dim)">${esc(h.ltg)}</span>${h.id_code?`<span style="color:var(--purple);font-size:.65rem"> [${esc(h.id_code)}]</span>`:''}</span>
         <span class="text-dim">${esc(h.description||'')}</span>
         <span>${h.san_access_rating ? `<span class="ltg-rating ${ratingClass(h.san_access_rating)}">${esc(h.san_access_rating)}</span>` : `<span class="text-dim" style="font-size:.62rem;letter-spacing:.07em">UNKNOWN</span>`}</span>
         <span class="dossier-net-disp">${disposBadge(h.visibility)}</span>`
      ).join('')}</div>`
    : `<div class="ws-empty">No public matrix listings</div>`;

  return `
    <div style="padding:4px 0 12px">
      <div class="section-head mb-8">// Profile</div>
      ${org.headquarters ? `<div class="dossier-field"><span class="df-label">Headquarters</span><span class="df-val">${esc(org.headquarters)}</span></div>` : ''}
      ${org.description  ? `<div class="ws-dossier-desc">${esc(org.description)}</div>` : ''}

      <hr class="rule my-12">
      <div class="section-head mb-8">// Command Structure</div>
      <div class="mb-14">${leadHtml}</div>

      <hr class="rule my-12">
      <div class="section-head mb-8">// Divisions &amp; Sub-Organizations</div>
      <div class="mb-14">${divisionHtml}</div>

      <hr class="rule my-12">
      <div class="section-head mb-8">// Political Relationships</div>
      <div class="grid2 mb-14">
        <div>
          <div class="ws-allies-hd">ALLIED</div>
          ${makeRelList(allies)}
        </div>
        <div>
          <div class="ws-enemies-hd">HOSTILE</div>
          ${makeRelList(enemies)}
        </div>
      </div>

      <hr class="rule my-12">
      <div class="section-head mb-8">// RTG/LTG Network Directory</div>
      <div class="mb-14">
        <div class="ws-sec-hd text-cyan">&gt;&gt; TELECOM</div>
        <hr class="rule ws-rule-tight">
        ${telecomHtml}
      </div>
      <div>
        <div class="ws-sec-hd text-amber">&gt;&gt; MATRIX HOSTS</div>
        <hr class="rule ws-rule-tight">
        ${hostHtml}
      </div>
    </div>`;
}

function openOrgEditModal(orgId) {
  const org = orgStore[orgId];
  if (!org) return;
  pausePoll();
  oeEditingId = orgId;

  const adminMode = isAdminMode();
  document.getElementById('oeTitle').textContent = `Intelligence Report // ${org.name}`;

  // Populate header badge: classification - tier - status
  const typeLabel = (org.org_type || 'UNKNOWN').toUpperCase();
  const tier = org.tier || 1;
  const isActive = org.is_active !== false;
  const statusDot = isActive
    ? `<span class="text-green">&#9679; ACTIVE</span>`
    : `<span class="text-dim">&#9675; INACTIVE</span>`;
  const badge = document.getElementById('oeDossierBadge');
  if (badge) badge.innerHTML = `
    <span class="ws-tier-row">
      <span class="cc-race-prof text-amber">${esc(typeLabel)}</span>
      <span class="dim-meta">&#183;</span>
      <span class="ws-tier-badge">TIER ${tier} // ${tierLabel(tier).toUpperCase()}</span>
    </span>`;

  if (!adminMode) {
    // Runner view: show dossier, hide the edit form
    document.getElementById('orgDossierView').innerHTML = renderOrgDossierView(org);
    document.getElementById('orgDossierView').style.display = '';
    document.getElementById('orgFormContent').style.display = 'none';
    document.getElementById('orgEditFoot').style.display = 'none';
    // Theme the org modal border/title to match the org card's left-border color
    const _orgEditEl = document.getElementById('orgEditOverlay');
    ['oc-megacorp','oc-government','oc-syndicate','oc-gang','oc-fixer_network','oc-cult','oc-other']
      .forEach(c => _orgEditEl.classList.remove(c));
    _orgEditEl.classList.add(orgClass(org.org_type));
    document.getElementById('orgEditOverlay').classList.add('open');
    document.body.style.overflow = 'hidden';
    return;
  }

  // Admin view: hide dossier, show form
  document.getElementById('orgDossierView').style.display = 'none';
  document.getElementById('orgFormContent').style.display = '';

  document.getElementById('oe-name').value = org.name || '';
  const oeOrgType = org.org_type || '';
  if (!oeOrgType || PREDEFINED_ORG_TYPES.includes(oeOrgType)) {
    document.getElementById('oe-org_type').value = oeOrgType;
    document.getElementById('oe-org_type-custom').value = '';
    document.getElementById('oe-org_type-custom-wrap').style.display = 'none';
  } else {
    document.getElementById('oe-org_type').value = 'Custom';
    document.getElementById('oe-org_type-custom').value = oeOrgType;
    document.getElementById('oe-org_type-custom-wrap').style.display = '';
  }
  document.getElementById('oe-headquarters').value = org.headquarters || '';
  document.getElementById('oe-description').value = org.description || '';
  document.getElementById('oe-notes').value = org.notes || '';
  _oeAffSetUI(org.affiliation_contact_type);
  const isActiveCb = document.getElementById('oe-is_active');
  isActiveCb.checked = org.is_active !== false;
  const lbl = document.getElementById('oeStatusLbl');
  lbl.textContent = isActiveCb.checked ? 'ACTIVE' : 'INACTIVE';
  lbl.style.color  = isActiveCb.checked ? 'var(--green)' : 'var(--text-dim)';
  oeSetTier(org.tier || 1);
  document.getElementById('oeLeadBody').innerHTML = '<tr id="oeEmptyLead"><td colspan="5" class="empty-msg">No executives defined</td></tr>';
  oeLeaderCount = 0;
  (org.leadership || []).forEach(l => oeAddLeader(l));
  document.getElementById('oeDivisionBody').innerHTML = '<tr id="oeEmptyDivision"><td class="empty-msg">No divisions defined</td></tr>';
  oeDivisionCount = 0;
  sortDivisions(org.divisions || []).forEach(division => oeAddDivision(division));
  oeRenderRelations(orgId);
  renderOrgAffiliations(orgId);
  document.getElementById('oeTelecomBody').innerHTML = '<tr id="oeEmptyTelecom"><td colspan="5" class="empty-msg">No telecom numbers</td></tr>';
  document.getElementById('oeHostBody').innerHTML    = '<tr id="oeEmptyHost"><td colspan="8" class="empty-msg">No matrix hosts</td></tr>';
  oeTelecomCount = 0; oeHostCount = 0;
  (org.ltgs || []).forEach(e => {
    if (e.type === 'telecom')          oeAddTelecom(e);
    else if (e.type === 'matrix_host') oeAddHost(e);
  });
  document.getElementById('oeAlert').className = 'alert';
  document.getElementById('orgEditFoot').style.display = '';
  // Theme the org modal border/title to match the org card's left-border color
  const orgEditOverlayEl = document.getElementById('orgEditOverlay');
  ['oc-megacorp','oc-government','oc-syndicate','oc-gang','oc-fixer_network','oc-cult','oc-other']
    .forEach(c => orgEditOverlayEl.classList.remove(c));
  orgEditOverlayEl.classList.add(orgClass(org.org_type));
  document.getElementById('orgEditOverlay').classList.add('open');
  document.body.style.overflow = 'hidden';
  orgEditSaver.open();
}

function closeOrgEditModal() {
  if (!wsIsOpen('orgEditOverlay')) return;
  orgEditSaver.cancel();
  resumePoll();
  document.getElementById('orgEditOverlay').classList.remove('open');
  document.body.style.overflow = '';
  oeEditingId = null;
  wsReloadIfSaved();
}

function buildOrgEditPayload() {
  const name = document.getElementById('oe-name').value.trim();
  const payload = {
    name,
    org_type:     (() => { const v = document.getElementById('oe-org_type').value; return v === 'Custom' ? (document.getElementById('oe-org_type-custom').value.trim() || null) : (v || null); })(),
    tier:         oeTierVal,
    headquarters: document.getElementById('oe-headquarters').value.trim() || null,
    description:  document.getElementById('oe-description').value.trim() || null,
    notes:        document.getElementById('oe-notes').value.trim() || null,
    affiliation_contact_type: document.getElementById('oe-affiliation_contact_type').value || null,
    is_active:    document.getElementById('oe-is_active').checked,
    leadership:   oeGetLeadership(),
    divisions:    oeGetDivisions(),
    ally_ids:            oeGetChecked('oeAllyList'),
    enemy_ids:           oeGetChecked('oeEnemyList'),
    revealed_ally_ids:   oeGetRevealed('oeAllyList'),
    revealed_enemy_ids:  oeGetRevealed('oeEnemyList'),
    ltgs:         oeGetLTGs(),
  };  return payload;
}

// Auto-save target (GM view only). Throws on failure; the footer shows the reason.
async function saveOrgEdit() {
  if (!oeEditingId) return;
  const payload = buildOrgEditPayload();
  if (!payload.name) throw new Error('Designation is required');
  const res = await apiFetch(`${API}/organizations/${oeEditingId}`, {
    method: 'PATCH', body: JSON.stringify(payload),
  });
  if (!res.ok) await apiThrow(res);
  _wsSaved = true;
}
const orgEditSaver = wsSaver('orgEditOverlay', 'orgEditFoot', saveOrgEdit, () => JSON.stringify(buildOrgEditPayload()));
async function requestCloseOrgEdit() {
  if (wsIsOpen('orgEditOverlay') && await orgEditSaver.flush()) closeOrgEditModal();
}

// -- Location Edit Modal ---------------------------------------
let leEditingId = null;

function renderLocDossier(loc) {
  const orgName = loc.controlling_org_id ? (orgStore[loc.controlling_org_id]?.name || '') : '';
  const typeBadge = loc.location_type
    ? `<span class="cc-race-prof ws-loc-type">${esc(loc.location_type.toUpperCase())}</span>` : '';
  const orgLine = orgName
    ? `<div class="loc-org-line"><span class="cc-org-lbl">Controlling Organization ></span>&nbsp;<span class="text-amber">${esc(orgName)}</span></div>` : '';
  const fields = [
    ['City',           loc.city],
    ['District',       loc.district],
    ['Security Level', loc.security_level],
  ].filter(([,v]) => v).map(([lbl, val]) =>
    `<div class="loc-dossier-field"><span class="loc-dossier-lbl">${lbl}</span><span class="loc-dossier-val">${esc(val)}</span></div>`
  ).join('');
  const gmSection = isAdminMode() ? `
    <div class="npc-modal-gm">
      <div class="npc-modal-gm-banner">// GM EYES ONLY //</div>
      <div class="npc-modal-section">
        <div class="npc-modal-sec-lbl">Notes</div>
        <textarea id="le-dossier-notes" rows="4" class="ws-notes-ta" placeholder="GM notes...">${esc(loc.notes || '')}</textarea>
        <div id="leNotesFlash" class="ws-flash"></div>
      </div>
    </div>` : '';
  return `
    ${orgLine ? `<div class="mb-12">${orgLine}</div>` : ''}
    ${fields ? `<div class="loc-section">${fields}</div>` : ''}
    ${loc.description ? `<div class="npc-modal-section"><div class="npc-modal-sec-lbl">Intel</div><div class="npc-modal-text">${esc(loc.description)}</div></div>` : ''}
    ${gmSection}`;
}

function onLeLocTypeChange() {
  const val = document.getElementById('le-location_type').value;
  document.getElementById('le-location_type-custom-wrap').style.display = val === 'Custom' ? '' : 'none';
}

function openLocEditModal(locId) {
  const loc = locStore[locId];
  if (!loc) return;
  pausePoll();
  leEditingId = locId;
  document.getElementById('leTitle').textContent =
    isAdminMode() ? `Edit // ${loc.name}` : `Site Report // ${loc.name}`;
  // set type badge in header
  const badge = document.getElementById('leBadge');
  if (badge) badge.innerHTML = loc.location_type
    ? `<span class="cc-race-prof ws-loc-type">${esc(loc.location_type.toUpperCase())}</span>` : '';
  if (isAdminMode()) {
    document.getElementById('locDossierView').style.display = 'none';
    document.getElementById('locFormContent').style.display = '';
    document.getElementById('locEditFoot').style.display = '';
    document.getElementById('le-name').value = loc.name || '';
  // Populate type dropdown -- handle Custom values
  const leLocTypeVal = loc.location_type || '';
  const leLocTypeSel = document.getElementById('le-location_type');
  const leLocTypeOpts = Array.from(leLocTypeSel.options).map(o => o.value);
  if (!leLocTypeVal || leLocTypeOpts.includes(leLocTypeVal)) {
    leLocTypeSel.value = leLocTypeVal;
    document.getElementById('le-location_type-custom').value = '';
    document.getElementById('le-location_type-custom-wrap').style.display = 'none';
  } else {
    leLocTypeSel.value = 'Custom';
    document.getElementById('le-location_type-custom').value = leLocTypeVal;
    document.getElementById('le-location_type-custom-wrap').style.display = '';
  }
    document.getElementById('le-city').value = loc.city || '';
    document.getElementById('le-district').value = loc.district || '';
    document.getElementById('le-security_level').value = loc.security_level || '';
    document.getElementById('le-description').value = loc.description || '';
    document.getElementById('le-notes').value = loc.notes || '';
    const sel = document.getElementById('le-controlling_org_id');
    sel.innerHTML = '<option value="">-- Independent / Unknown --</option>' +
      Object.values(orgStore).map(o => `<option value="${o.id}"${o.id===loc.controlling_org_id?' selected':''}>${esc(o.name)}</option>`).join('');
    document.getElementById('leAlert').className = 'alert';
    locEditSaver.open();
  } else {
    document.getElementById('locFormContent').style.display = 'none';
    document.getElementById('locEditFoot').style.display = 'none';
    const dv = document.getElementById('locDossierView');
    dv.innerHTML = renderLocDossier(loc);
    dv.style.display = '';
    if (isAdminMode()) {
      document.getElementById('locEditFoot').innerHTML =
        `<button class="btn btn-green" onclick="saveLocNotes()" style="flex:1;justify-content:center">>> Save Notes</button>
         <button class="btn" onclick="closeLocEditModal()" style="color:var(--text-dim);border-color:#222">Cancel</button>`;
      document.getElementById('locEditFoot').style.display = '';
    }
  }
  document.getElementById('locEditOverlay').classList.add('open');
  document.body.style.overflow = 'hidden';
}

function closeLocEditModal() {
  if (!wsIsOpen('locEditOverlay')) return;
  locEditSaver.cancel();
  resumePoll();
  document.getElementById('locEditOverlay').classList.remove('open');
  document.getElementById('locDossierView').style.display = 'none';
  document.getElementById('locFormContent').style.display = '';
  document.body.style.overflow = '';
  leEditingId = null;
  wsReloadIfSaved();
}

async function saveLocNotes() {
  const notes = document.getElementById('le-dossier-notes')?.value.trim() || '';
  const flash = document.getElementById('leNotesFlash');
  try {
    const res = await apiFetch(`${API}/locations/${leEditingId}`, {
      method: 'PATCH', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ notes }),
    });
    if (!res.ok) await apiThrow(res);
    if (locStore[leEditingId]) locStore[leEditingId].notes = notes;
    if (flash) { flash.style.color = 'var(--green)'; flash.textContent = '// notes saved'; setTimeout(()=>flash.textContent='', 2500); }
  } catch(e) {
    if (flash) { flash.style.color = 'var(--red)'; flash.textContent = `>> ERROR // ${e.message}`; }
  }
}

function buildLocEditPayload() {
  const ctrlVal = document.getElementById('le-controlling_org_id').value;
  let leLocType = document.getElementById('le-location_type').value;
  if (leLocType === 'Custom') leLocType = document.getElementById('le-location_type-custom').value.trim() || null;
  return {
    name:               document.getElementById('le-name').value.trim(),
    location_type:      leLocType,
    city:               document.getElementById('le-city').value.trim() || null,
    district:           document.getElementById('le-district').value.trim() || null,
    security_level:     document.getElementById('le-security_level').value || null,
    controlling_org_id: ctrlVal ? parseInt(ctrlVal) : null,
    description:        document.getElementById('le-description').value.trim() || null,
    notes:              document.getElementById('le-notes').value.trim() || null,
  };
}

// Auto-save target (GM view only). Throws on failure; the footer shows the reason.
async function saveLocEdit() {
  if (!leEditingId) return;
  const payload = buildLocEditPayload();
  if (!payload.name) throw new Error('Name is required');
  const res = await apiFetch(`${API}/locations/${leEditingId}`, {
    method: 'PATCH', body: JSON.stringify(payload),
  });
  if (!res.ok) await apiThrow(res);
  _wsSaved = true;
}
const locEditSaver = wsSaver('locEditOverlay', 'locEditFoot', saveLocEdit, () => JSON.stringify(buildLocEditPayload()));
async function requestCloseLocEdit() {
  if (wsIsOpen('locEditOverlay') && await locEditSaver.flush()) closeLocEditModal();
}

// -- Character Edit Modal --------------------------------------
let ceEditingId  = null;
let ceFullArchHtml = null; // cached full archetype dropdown HTML, set on first openCharEditModal call

// Toggle read-only state on all dossier fields (except GM Notes, which is always editable)
function setCeDossierMode(readOnly) {
  const body = document.getElementById('charEditBody');
  if (readOnly) {
    body.classList.add('ce-view-mode');
    // Replace select fields with static text spans
    const archSel = document.getElementById('ce-archetype');
    const archVal = archSel.value === 'Custom'
      ? document.getElementById('ce-arch-custom').value
      : archSel.value;
    document.getElementById('ce-archetype-val').textContent = archVal || '--';
    document.getElementById('ce-archetype-val').style.display = 'block';
    archSel.style.display = 'none';
    document.getElementById('ce-arch-custom-wrap').style.display = 'none';
    const raceSel = document.getElementById('ce-race');
    document.getElementById('ce-race-val').textContent = raceSel.options[raceSel.selectedIndex]?.text || '--';
    document.getElementById('ce-race-val').style.display = 'block';
    raceSel.style.display = 'none';
    const orgSel = document.getElementById('ce-org_id');
    document.getElementById('ce-org_id-val').textContent = orgSel.options[orgSel.selectedIndex]?.text || '--';
    document.getElementById('ce-org_id-val').style.display = 'block';
    orgSel.style.display = 'none';
    // Hide type/active toggles (edit-only concept)
    document.getElementById('ceTypeActiveRow').style.display = 'none';
  } else {
    body.classList.remove('ce-view-mode');
    // Restore selects, hide static spans
    ['ce-archetype','ce-race','ce-org_id'].forEach(id => {
      document.getElementById(id).style.display = '';
      document.getElementById(id + '-val').style.display = 'none';
    });
    document.getElementById('ceTypeActiveRow').style.display = '';
  }
}

function onCeArchChange() {
  const sel = document.getElementById('ce-archetype');
  document.getElementById('ce-arch-custom-wrap').style.display = sel.value === 'Custom' ? '' : 'none';
}

function cePcToggle() {
  const isPC = document.getElementById('ce-is_pc').checked;
  document.getElementById('cePcLbl').textContent = isPC ? 'PC // Runner' : 'NPC';
  document.getElementById('ceNpcSection').style.display = isPC ? 'none' : '';
}

function openCharEditModal(charId) {
  const char = charMapStore[charId];
  if (!char) return;
  pausePoll();
  const archSel = document.getElementById('ce-archetype');

  // Cache the full archetype dropdown HTML the first time so we can restore it for NPC edit mode
  if (!ceFullArchHtml) ceFullArchHtml = archSel.innerHTML;

  ceEditingId = charId;

  // Populate common fields
  document.getElementById('ce-name').value             = char.name             || '';
  document.getElementById('ce-first_name').value       = char.first_name       || '';
  document.getElementById('ce-last_name').value        = char.last_name        || '';
  document.getElementById('ce-real_name_known').checked = !!char.real_name_known;
  selectKeepingValue(document.getElementById('ce-race'), char.race || 'Human');
  document.getElementById('ce-gender').value           = char.gender            || '';
  document.getElementById('ce-age').value              = char.age               || '';
  document.getElementById('ce-nationality').value      = char.nationality        || '';
  document.getElementById('ce-is_pc').checked          = char.is_pc             || false;
  document.getElementById('ce-is_active').checked      = char.is_active         !== false;
  document.getElementById('ce-description').value      = char.description        || '';
  document.getElementById('ce-background').value       = char.background         || '';
  document.getElementById('ce-notes').value            = char.notes              || '';
  document.getElementById('ce-connection').value       = char.connection         ?? 1;
  document.getElementById('ce-contact_skills').value   = (char.contact_skills || []).join('\n');

  const orgSel = document.getElementById('ce-org_id');
  const ceAffVal = char.organization_id ? String(char.organization_id) : (char.is_independent ? 'independent' : '');
  orgSel.innerHTML =
    `<option value="independent"${ceAffVal === 'independent' ? ' selected' : ''}>-- Independent --</option>` +
    `<option value=""${ceAffVal === '' ? ' selected' : ''}>-- Unknown --</option>` +
    sortByName(Object.values(orgStore)).map(o =>
      `<option value="${o.id}"${o.id === char.organization_id ? ' selected' : ''}>${esc(o.name)}</option>`
    ).join('');
  attachSelectSearch(orgSel, 'Search organizations...', 2);

  // Link to the full play sheet: the GM, or the player who owns this runner.
  const sheetLink = document.getElementById('ceSheetLink');
  const showSheet = char.is_pc && (isAdminMode() || _myCharIds.has(char.id));
  sheetLink.style.display = showSheet ? '' : 'none';
  sheetLink.href = showSheet ? `play-sheet.html?id=${char.id}` : '#';

  if (char.is_pc) {
    // -- DOSSIER MODE (PC) -------------------------------------
    document.getElementById('ceTitle').textContent = `Dossier // ${charName(char)}`;
    const ceRaceProf = [char.race, char.title || char.archetype].filter(Boolean).join(' | ');
    document.getElementById('ceBadge').innerHTML = ceRaceProf
      ? `<span class="cc-race-prof ${archetypeClass(char.archetype || '')}">${esc(ceRaceProf)}</span>` : '';

    const org = char.organization_id ? orgStore[char.organization_id] : null;
    const metaItems = [];
    if (char.gender)      metaItems.push(['Gender', char.gender]);
    if (char.age)         metaItems.push(['Age', char.age]);
    if (char.nationality) metaItems.push(['Nationality', char.nationality]);
    metaItems.push(['Affiliation', affiliationLabel(org, char.is_independent)]);

    const sep = `<span class="cc-org-sep" style="margin-bottom:2px">//</span>`;
    const metaHtml = metaItems.map(([lbl, val], i) =>
      `${i > 0 ? sep : ''}<div style="display:flex;flex-direction:column;gap:2px">` +
      `<span style="font-size:0.5rem;letter-spacing:2px;color:var(--green);text-shadow:var(--glow-green);text-transform:uppercase">${lbl}</span>` +
      `<span style="font-size:0.78rem;color:var(--text)">${esc(String(val))}</span></div>`
    ).join('');

    const adminMode = isAdminMode();
    document.getElementById('ceFormBody').style.display = 'none';
    const pcBody = document.getElementById('pcDossierBody');
    pcBody.style.display = '';
    const revealBgBtn = (char.background && adminMode)
      ? `<button class="npc-reveal-btn" onclick="togglePcReveal(${charId},'show_background',${!!char.show_background})">${char.show_background ? '\u2299 Hide from Players' : '\u25cc Reveal to Players'}</button>`
      : '';
    const bgSection = char.background
      ? `<div class="npc-modal-section">
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:4px"><div class="npc-modal-sec-lbl" style="margin-bottom:0">Background</div>${revealBgBtn}</div>
          <div class="npc-modal-text">${esc(char.background)}</div>
        </div>`
      : '';
    pcBody.innerHTML =
      `<div style="display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap;margin-bottom:16px">${metaHtml}</div>` +
      realNameRow(char, 'togglePcReveal') +
      (char.description ? `<div class="npc-modal-section"><div class="npc-modal-sec-lbl">Profile</div><div class="npc-modal-text">${esc(char.description)}</div></div>` : '') +
      ((adminMode || char.show_background) ? bgSection : '') +
      `<div class="npc-modal-gm-banner gm-only">// GM EYES ONLY //</div>` +
      `<div class="field gm-only"><textarea id="pcNotesInput" rows="4" class="ws-notes-ta">${esc(char.notes || '')}</textarea></div>`;

    document.getElementById('ceAlert').className = 'alert';
    document.getElementById('charEditOverlay').classList.add('open');
    document.body.style.overflow = 'hidden';
    if (isAdminMode()) charEditSaver.open();
    return;

  } else {
    // -- EDIT MODE (NPC) ---------------------------------------
    document.getElementById('pcDossierBody').style.display = 'none';
    document.getElementById('ceFormBody').style.display = '';
    document.getElementById('ceTitle').textContent = `Edit // ${charName(char)}`;
    document.getElementById('ceBadge').innerHTML = '';
    document.getElementById('ce-title-field').style.display = '';
    document.getElementById('ce-title').value = char.title || '';

    // Restore full archetype dropdown
    archSel.innerHTML = ceFullArchHtml;
    const arch = char.archetype || '';
    const known = Array.from(archSel.options).map(o => o.value);
    if (known.includes(arch)) {
      archSel.value = arch;
      document.getElementById('ce-arch-custom-wrap').style.display = 'none';
    } else {
      archSel.value = 'Custom';
      document.getElementById('ce-arch-custom-wrap').style.display = '';
      document.getElementById('ce-arch-custom').value = arch;
    }

    setCeDossierMode(false);
    cePcToggle();
  }

  document.getElementById('ceAlert').className = 'alert';
  document.getElementById('charEditOverlay').classList.add('open');
  document.body.style.overflow = 'hidden';
  if (isAdminMode()) charEditSaver.open();
}

function closeCharEditModal() {
  if (!wsIsOpen('charEditOverlay')) return;
  charEditSaver.cancel();
  resumePoll();
  document.getElementById('charEditOverlay').classList.remove('open');
  document.body.style.overflow = '';
  ceEditingId = null;
  wsReloadIfSaved();
}

// What the open modal would save: a PC dossier saves only its GM Notes; an NPC its whole record.
function buildCharEditPayload() {
  const char = charMapStore[ceEditingId];
  if (char?.is_pc) return { notes: document.getElementById('pcNotesInput')?.value.trim() || null };
  const name  = document.getElementById('ce-name').value.trim();
  const title = document.getElementById('ce-title').value.trim();
  const archSel = document.getElementById('ce-archetype');
  const arch = archSel.value === 'Custom'
    ? document.getElementById('ce-arch-custom').value.trim()
    : archSel.value;
  const isPC = document.getElementById('ce-is_pc').checked;
  const orgVal = document.getElementById('ce-org_id').value;
  const race = document.getElementById('ce-race').value;
  const payload = {
    name,
    first_name:      document.getElementById('ce-first_name').value.trim() || null,
    last_name:       document.getElementById('ce-last_name').value.trim() || null,
    real_name_known: document.getElementById('ce-real_name_known').checked,
    title:           title || null,
    archetype:       arch || null,
    race:            race || null,
    gender:          document.getElementById('ce-gender').value.trim() || null,
    age:             parseInt(document.getElementById('ce-age').value) || null,
    nationality:     document.getElementById('ce-nationality').value.trim() || null,
    is_pc:           isPC,
    is_active:       document.getElementById('ce-is_active').checked,
    organization_id: (orgVal && orgVal !== 'independent') ? parseInt(orgVal) : null,
    is_independent:  orgVal === 'independent',
    description:     document.getElementById('ce-description').value.trim() || null,
    background:      document.getElementById('ce-background').value.trim() || null,
    notes:           document.getElementById('ce-notes').value.trim() || null,
  };
  payload.connection     = parseInt(document.getElementById('ce-connection').value) || 1;
  payload.contact_skills = document.getElementById('ce-contact_skills').value.split('\n').map(s => s.trim()).filter(Boolean);
  return payload;
}

// Auto-save target (GM view only). Throws on failure; the footer shows the reason.
async function saveCharEdit() {
  if (!ceEditingId) return;
  const id = ceEditingId;
  const payload = buildCharEditPayload();
  if (!charMapStore[id]?.is_pc && !payload.name) throw new Error('Name is required');
  const res = await apiFetch(`${API}/characters/${id}`, {
    method: 'PATCH', body: JSON.stringify(payload),
  });
  if (!res.ok) await apiThrow(res);
  // Keep the cached record current: the PC dossier re-renders from it (e.g. after a reveal toggle).
  // The server's copy carries the recomputed display_name after a real-name edit.
  const saved = await res.json().catch(() => null);
  if (charMapStore[id]) Object.assign(charMapStore[id], saved && saved.id ? saved : payload);
  _wsSaved = true;
}
const charEditSaver = wsSaver('charEditOverlay', 'charEditFoot', saveCharEdit, () => JSON.stringify(buildCharEditPayload()));
async function requestCloseCharEdit() {
  if (wsIsOpen('charEditOverlay') && await charEditSaver.flush()) closeCharEditModal();
}

// "Full Dossier" in a PC's dossier modal: save any pending GM notes, then open the play sheet.
// A plain click only -- ctrl/middle-click still opens a new tab, leaving this modal in place.
async function openFullDossier(e) {
  if (e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;
  e.preventDefault();
  const href = e.currentTarget.getAttribute('href');
  if (await charEditSaver.flush()) location.href = href;
}

// -- Team Karma (SR2 p.191) -------------------------------------
// Shown to everyone. A GM clicks the number to type a new value (same as nuyen on the play sheet);
// runners raise it by donating from their own Karma Pool there.
let _teamKarma = null;
let _teamKarmaEditing = false;   // while the GM edits or saves, polls don't overwrite the number
function setTeamKarmaDisplay(value) {
  _teamKarma = value;
  const el = document.getElementById('sc-team-karma');
  if (!el || el.tagName === 'INPUT') return;
  if (el.textContent !== String(value)) el.textContent = value;
  if (isAdminMode() && !el.classList.contains('is-editable')) {
    el.classList.add('is-editable');
    el.tabIndex = 0; el.setAttribute('role', 'button'); el.title = 'Click to set';
    el.onclick = editTeamKarma;
    el.onkeydown = e => { if (e.key === 'Enter') editTeamKarma(); };
  }
}
function editTeamKarma() {
  const el = document.getElementById('sc-team-karma');
  if (!isAdminMode() || _teamKarma == null || !el || el.tagName === 'INPUT') return;
  _teamKarmaEditing = true;
  const input = document.createElement('input');
  input.type = 'text'; input.inputMode = 'numeric'; input.id = 'sc-team-karma';
  input.className = 'stat-num team-karma-input'; input.value = _teamKarma;
  input.setAttribute('aria-label', 'Team Karma');
  el.replaceWith(input);
  input.focus(); input.select();
  let done = false;
  const commit = async () => {
    if (done) return;
    done = true;
    const v = parseInt(String(input.value).replace(/[^\d]/g, ''), 10);
    const span = document.createElement('span');
    span.className = 'stat-num'; span.id = 'sc-team-karma';
    input.replaceWith(span);
    let value = _teamKarma;
    if (!Number.isNaN(v) && v !== _teamKarma) {
      try {
        const res = await apiFetch(`${API}/campaign/team-karma`, { method: 'PUT', body: JSON.stringify({ team_karma: v, expected: _teamKarma }) });
        if (!res.ok) await apiThrow(res);
        value = (await res.json()).team_karma;
      } catch (e) {
        wsAlert(`Team Karma not saved: ${e.message}`);
      }
    }
    _teamKarmaEditing = false;
    setTeamKarmaDisplay(value);
  };
  input.addEventListener('blur', commit);
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter') input.blur();
    if (e.key === 'Escape') { input.value = _teamKarma; input.blur(); }
  });
}

// -- Main data load --------------------------------------------
// Every loadAll gets a sequence number; a response that finishes after a newer load started (a poll
// in flight while a save calls loadAll) is dropped so it can't put pre-save data back in the stores.
let _loadAllSeq = 0;
async function loadAll() {
  const seq = ++_loadAllSeq;
  try {
    const [orgsRes, locsRes, charsRes, contactsRes, statsRes, mineRes, teamKarmaRes] = await Promise.all([
      apiFetch(`${API}/organizations/`),
      apiFetch(`${API}/locations/`),
      apiFetch(`${API}/characters/`),
      apiFetch(`${API}/contacts/`),
      apiFetch(`${API}/runs/party-stats`),
      apiFetch(`${API}/characters/mine`),
      apiFetch(`${API}/campaign/team-karma`),
    ]);
    for (const [label, res] of [['organizations', orgsRes], ['locations', locsRes], ['characters', charsRes], ['contacts', contactsRes]]) {
      if (!res.ok) throw new Error(`Failed to load ${label} (HTTP ${res.status})`);
    }
    const [orgs, locs, chars, contacts, stats, mineData, teamKarma] = await Promise.all([
      orgsRes.json(), locsRes.json(), charsRes.json(), contactsRes.json(),
      statsRes.ok ? statsRes.json() : Promise.resolve(null),
      mineRes.ok ? mineRes.json() : Promise.resolve({ids: []}),
      teamKarmaRes.ok ? teamKarmaRes.json() : Promise.resolve(null),
    ]);
    if (seq !== _loadAllSeq) return;
    if (teamKarma && !_teamKarmaEditing) setTeamKarmaDisplay(teamKarma.team_karma);
    _myCharIds = new Set(mineData.ids || []);

    // -- Wire party stats --------------------------------------
    if (stats) {
      charRepStore = stats.char_rep || {};
      const heatEl = document.getElementById('sb-heat');
      const repEl  = document.getElementById('sb-rep');
      const notEl  = document.getElementById('sb-notoriety');
      if (heatEl) {
        const heatText = isAdminMode()
          ? `${stats.heat_label || 'Neutral'} (${stats.heat ?? 0})`
          : (stats.heat_label || 'Neutral');
        if (heatEl.textContent !== heatText) heatEl.textContent = heatText;
        const heatCss = heatColorStyle(stats.heat || 0);
        if (heatEl.style.cssText !== heatCss) heatEl.style.cssText = heatCss;
      }
      if (repEl) {
        const repText = stats.team_rep_tier || 'Unknown';
        if (repEl.textContent !== repText) repEl.textContent = repText;
        const repCss = repColorStyle(stats.team_rep_score || 0);
        if (repEl.style.cssText !== repCss) repEl.style.cssText = repCss;
      }
      if (notEl) {
        const notText = stats.team_notoriety_tier || 'None';
        if (notEl.textContent !== notText) notEl.textContent = notText;
        const notCss = repColorStyle(-(stats.team_notoriety_score || 0));
        if (notEl.style.cssText !== notCss) notEl.style.cssText = notCss;
      }
    }

    const pcs        = chars.filter(c => c.is_pc);
    const activePcs  = pcs.filter(c => c.is_active !== false);
    const inactivePcs = pcs.filter(c => c.is_active === false);

    // Merge duplicate contact records (same npc_id) into single cards
    contactStore = contacts;
    // Only count contacts linked to ACTIVE PCs for categorization (inactive PCs hidden, data preserved)
    const activePcIds = new Set(pcs.filter(c => c.is_active).map(c => c.id));
    // Gang/Tribe affiliation markers (npc_id null, contact_type Gang/Tribe) are faction ties for the
    // 2x rep weighting, not people -- they get no contact card (shown under Faction Reputation instead).
    const activeContacts = contacts.filter(c =>
      activePcIds.has(c.owner_id) && !(c.npc_id == null && (c.contact_type === 'Gang' || c.contact_type === 'Tribe'))
    );
    const mergedContacts = mergeContacts(activeContacts);
    // A contact person is "inactive" when their linked NPC record (or, for non-NPC contacts, the
    // contact record itself) is flagged inactive -- e.g. kidnapped/unavailable, services offline.
    const inactiveNpcIds = new Set(chars.filter(c => !c.is_pc && c.is_active === false).map(c => c.id));
    const contactPersonActive = m => m.npc_id
      ? !inactiveNpcIds.has(m.npc_id)
      : (m.owners || []).some(o => o.is_active !== false);
    // Admins see all contacts; runners only see the active ones.
    const visibleContacts = mergedContacts.filter(m => isAdminMode() || contactPersonActive(m));
    // Build lookup for non-NPC contacts (contacts without a character record)
    nonNpcContactStore = {};
    mergedContacts.forEach(m => { if (!m.npc_id) nonNpcContactStore[m.id] = m; });
    // NPCs who are NOT listed as any contact's npc_id go in the Known Persons roster. A contact
    // whose runner is inactive is simply hidden -- it does not fall back to being a POI.
    // Admins see all POIs; runners only see the ones the GM has flagged active.
    const contactNpcIds = new Set(contacts.map(c => c.npc_id).filter(Boolean));
    const npcs         = chars.filter(c => !c.is_pc && !contactNpcIds.has(c.id)
      && (isAdminMode() || c.is_active !== false));

    document.getElementById('sc-orgs').textContent     = orgs.length;
    document.getElementById('sc-locs').textContent     = locs.length;
    document.getElementById('sc-chars').textContent          = activePcs.length;
    document.getElementById('sc-chars-inactive').textContent = inactivePcs.length;

    const orgMap  = Object.fromEntries(orgs.map(o => [o.id, o]));
    const charMap = Object.fromEntries(chars.map(c => [c.id, c]));
    orgStore     = orgMap;
    charMapStore = charMap;
    locStore     = Object.fromEntries(locs.map(l => [l.id, l]));

    // "Active Contacts" stat: count only contacts whose person is currently active.
    const activeContactCount = mergedContacts.filter(contactPersonActive).length;
    document.getElementById('sc-contacts').textContent = activeContactCount;

    let html = '';

    // -- 1. Team (expanded) ------------------------------------
    if (pcs.length)
      html += section('pcs', 'Team',
        `<div class="char-grid">${pcs.map(c => buildCharCard(c, orgMap)).join('')}</div>`
        + `<div class="gm-only" style="text-align:left;margin-top:12px"><button class="btn btn-red btn-sm" onclick="resetPcData()">&gt;&gt; RESET ALL PC DATA</button></div>`,
        'manage-characters.html');

    // -- 2. Faction Reputation ---------------------------------
    html += section('factions', 'Faction Reputation',
      buildFactionRepSection(activePcs, charRepStore, getMyCharIds()));

    // -- 3. Contacts (expanded) --------------------------------
    if (visibleContacts.length)
      html += section('contacts', 'Contacts',
        `<div class="contact-grid">${visibleContacts.map(c => buildContactCard(c, charMap, orgMap)).join('')}</div>`,
        'manage-characters.html');

    // -- 4. Persons of Interest (expanded) ---------------------
    if (npcs.length)
      html += section('npcs', 'Persons of Interest',
        `<div class="char-grid">${npcs.map(c => buildCharCard(c, orgMap)).join('')}</div>`,
        'manage-characters.html');

    // -- 5. Organizations (collapsed) -------------------------
    // Admins see all orgs (inactive ones get the toggle + overlay on their card);
    // players only ever receive active orgs from the API, but filter defensively too.
    const activeOrgs = orgs.filter(o => isAdminMode() || o.is_active);
    const byGroup = {};
    activeOrgs.forEach(o => {
      const g = TYPE_GROUP[o.org_type] || 'other';
      (byGroup[g] = byGroup[g] || []).push(o);
    });
    ORG_ORDER.forEach(group => {
      const orgsInGroup = byGroup[group];
      if (!orgsInGroup?.length) return;
      orgsInGroup.sort((a,b) => b.tier - a.tier || a.name.localeCompare(b.name));
      html += section(`org-${group}`, ORG_LABELS[group] || group,
        `<div class="org-grid">${orgsInGroup.map(o => buildOrgCard(o, orgMap)).join('')}</div>`,
        'manage-organizations.html', true);
    });

    // -- 6. Locations (collapsed) ------------------------------
    if (locs.length)
      html += section('locs', 'Known Locations',
        `<div class="loc-grid">${locs.map(l => buildLocCard(l, orgMap)).join('')}</div>`,
        'manage-locations.html', true);

    const _newWorldHtml = html || '<div class="loading">No world data found -- run the seed script.</div>';
    if (_newWorldHtml !== _lastWorldHtml) {
      _lastWorldHtml = _newWorldHtml;
      document.getElementById('worldContent').innerHTML = _newWorldHtml;
      reapplyExpanded();
    }

  } catch(e) {
    document.getElementById('worldContent').innerHTML =
      `<div class="alert alert-err show">>> CONNECTION FAILED // ${e.message}</div>`;
  }
}

async function claimChar(charId) {
  try {
    const res = await apiFetch(`${API}/characters/${charId}/claim`, {
      method: 'POST',
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(err.detail);
    }
    await loadAll();
  } catch(e) {
    wsAlert(`Claim failed: ${e.message}`);
  }
}

async function releaseChar(charId) {
  wsConfirm('Release this character? You will lose ownership but all data is preserved.', async () => {
    try {
      const res = await apiFetch(`${API}/characters/${charId}/unclaim`, {
        method: 'POST',
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: res.statusText }));
        throw new Error(err.detail);
      }
      await loadAll();
    } catch(e) {
      wsAlert(`Release failed: ${e.message}`);
    }
  }, 'Release');
}

// -- Styled dialog utilities (replace native confirm/alert) -------------------
// Named ws* so they don't shadow shared.js's showConfirm/showAlert, which have different signatures.
function wsConfirm(message, onOk, confirmLabel = 'Confirm') {
  pausePoll();
  document.getElementById('srConfirmMsg').textContent = message;
  document.getElementById('srConfirmOkBtn').textContent = '>> ' + confirmLabel;
  document.getElementById('srConfirmOverlay').classList.add('open');
  document.getElementById('srConfirmOkBtn').onclick = () => {
    resumePoll();
    document.getElementById('srConfirmOverlay').classList.remove('open');
    if (onOk) onOk();
  };
  document.getElementById('srConfirmCancelBtn').onclick = () => {
    resumePoll();
    document.getElementById('srConfirmOverlay').classList.remove('open');
  };
}

function closeAlert() {
  resumePoll();
  document.getElementById('srAlertOverlay').classList.remove('open');
}

function wsAlert(message) {
  pausePoll();
  document.getElementById('srAlertMsg').textContent = message;
  document.getElementById('srAlertOverlay').classList.add('open');
}

bootstrapAuth().then(u => { if (u) { loadAll(); startPolling(loadAll); NewsTicker.start(document.getElementById('newsTicker')); } });

// loadAll() is heavy relative to the other pages' pollers -- 6 parallel API
// calls plus rebuilding every character/org/location/contact card's HTML --
// and under real mobile CPU constraints that work can run as a 100ms+ main-
// thread task. If a poll tick lands mid-scroll, the browser can't keep up
// with scroll/paint and the page visibly stutters or fails to repaint. Pause
// polling for the duration of a scroll gesture (plus a settle window) so
// that heavy work never competes with an active touch-scroll.
(function () {
  let scrollTimer = null;
  window.addEventListener('scroll', () => {
    if (scrollTimer === null) pausePoll();
    clearTimeout(scrollTimer);
    scrollTimer = setTimeout(() => { resumePoll(); scrollTimer = null; }, 400);
  }, { passive: true });
})();

(function() {
  function pad(n) { return String(n).padStart(2, '0'); }
  let lastDateStr = new Date().toDateString();
  function tick() {
    const t = new Date();
    const srYear = t.getFullYear() + YEAR_OFFSET;
    const month  = t.toLocaleString('en-US', { month: 'long' }).toUpperCase();
    document.getElementById('srDate').textContent    = `${month} ${t.getDate()} ${srYear}`;
    document.getElementById('liveClock').textContent = `${pad(t.getHours())}:${pad(t.getMinutes())}:${pad(t.getSeconds())}`;
    // Refresh world data at midnight so heat decay is recalculated
    const newDateStr = t.toDateString();
    if (newDateStr !== lastDateStr) {
      lastDateStr = newDateStr;
      loadAll();
    }
  }
  tick();
  setInterval(tick, 1000);
})();
