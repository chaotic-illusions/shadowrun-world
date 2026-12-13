// Reusable SR2 gear catalog browser, mounted inside the play-sheet's Buy Gear modal
// (frontend/play-sheet.html) and chargen's Asset Manifest step (frontend/character-builder.html).
// Each item buys immediately from its own inspector -- no separate shopping-cart/checkout step.
// State is a module-level singleton (not per-call locals) so reopening the modal within the same
// page session redraws instantly from already-loaded catalog data instead of refetching. Depends on
// shared.js (esc/apiFetch/parseNum/makeGearLine) and catalog-taxonomy.js (grouping helpers) already
// being loaded on the page.
const initGearPicker = (function () {
  const CATS = [
    { k: "weapons",   label: "Weapons" },
    { k: "armor",     label: "Armor" },
    { k: "cyberware", label: "Cyberware" },
    { k: "bioware",   label: "Bioware" },
    { k: "gear",      label: "Gear",   src: "gear", pick: it => it.cat !== "deck" },
    { k: "matrix",    label: "Matrix", src: "gear", pick: it => it.cat === "deck" },
    { k: "foci",      label: "Foci",   src: "foci" },
    { k: "vehicles",  label: "Vehicles" },
  ];
  const FOCI_GROUP_ORDER = ["Spell Foci", "Spirit Foci", "Power Foci", "Weapon Foci"];
  const DOT = " \u00b7 ";

  let root = null;
  let onPurchase = null;
  let DATA = {};                 // cat key -> [items]
  let dataLoaded = false;
  let curCat = "weapons";
  let filter = "";
  let selected = null;           // {cat, item}
  let selRating = 1;             // chosen rating for a rated selected item
  let selOpts = [];              // chosen add-on option names for the selected item
  let selGrade = "Standard";     // chosen cyberware grade for the selected item
  let selAddon = false;          // whether the host-offered purchase-time modification is toggled on
  let itemAddon = null;          // opts.itemAddon(item, cat) -> {id,label,note,costMult} | null
  let VEHICLE_CLASSES = {};      // name -> {skill, conc}; GM overlay for vehicle piloting groups
  // Host page supplies these (play-sheet.html) so this shared component doesn't hardcode a
  // grade table or sourcebook-gating policy -- see gradedCyberEssence/gradedCyberCost in shared.js.
  let gradeTable = null;         // {GradeName: {ess, nuyen, book}} or null if the host doesn't offer grade choice
  let pickerEnabledBooks = new Set();
  let maxQtyFn = null;            // opts.maxQty(item, cat) -- how many more of this the host would actually let through
  let excludedCats = new Set();   // opts.excludeCategories -- tabs this host doesn't want to expose at all
  let presetData = null;          // opts.data -- {src: [items]} the host already has loaded; skips a refetch per src
  let presetVehicleClasses = null; // opts.vehicleClasses -- skips the /catalog/vehicle-classes refetch
  let searchTimer = null;         // debounce handle for the item-list search box

  function qs(sel) { return root.querySelector(sel); }
  function activeCats() { return CATS.filter(c => !excludedCats.has(c.k)); }
  // Cyberware only (bioware has no grade concept); skillsoft-style "other" cyberware items are
  // ungraded too (matches makeGearLine's item.cat === 'other' -> noGrade rule in shared.js).
  function isGradeable(it, cat) { return !!gradeTable && cat === "cyberware" && it && it.cat !== "other"; }
  // Defaults to unlimited for hosts that don't supply opts.maxQty (chargen, which has no ownership
  // caps at all). play-sheet.html supplies one so a max-1 item (most cyberware/bioware/armor) can't
  // have an obviously-wrong quantity typed into it.
  function maxQtyFor(it, cat) { return maxQtyFn ? Math.max(0, maxQtyFn(it, cat)) : Infinity; }
  // money() lives in shared.js now.

  // Cost of one unit of an item at a given rating (uses costTbl for rated items) plus any selected options.
  function unitCost(item, rating, opts) {
    let base = (item.rated && Array.isArray(item.costTbl) && item.costTbl[(rating || 1) - 1] != null)
      ? parseNum(item.costTbl[(rating || 1) - 1]) : parseNum(item.cost);
    if (Array.isArray(item.options) && Array.isArray(opts))
      item.options.forEach(o => { if (opts.includes(o.n)) base += parseNum(o.cost); });
    return base;
  }
  // Bonding Karma of one unit of a focus at a given rating (0 for non-magical items).
  function unitKarma(item, rating) {
    if (!item) return 0;
    if (item.rated && Array.isArray(item.karmaTbl) && item.karmaTbl[(rating || 1) - 1] != null)
      return parseNum(item.karmaTbl[(rating || 1) - 1]);
    return parseNum(item.karma);
  }
  function catDef(k) { return CATS.find(c => c.k === k) || { k, label: k }; }
  function catSrc(k) { const d = catDef(k); return d.src || d.k; }
  function findItem(cat, n) { return (DATA[catSrc(cat)] || []).find(x => x.n === n); }

  /* ---------- grouping helpers (shared taxonomy lives in catalog-taxonomy.js) ---------- */
  function gcItemRow(it) {
    const sel = selected && selected.item.n === it.n && selected.cat === curCat;
    const cost = it.rated ? "rated" : (it.cost != null ? money(parseNum(it.cost)) : "--");
    return `<div class="gc-item ${sel ? "is-sel" : ""}" data-pick="${esc(it.n)}"><span>${esc(it.n)}</span><span class="gc-item__c">${esc(cost)}</span></div>`;
  }
  // {numeric:true} makes localeCompare treat an embedded digit run as one number instead of
  // comparing it character-by-character -- without it, "Level 1-4" / "5-7" / "8-9" / "10" (banded
  // items like Crypto Circuit HD, Scramble Breaker HD, Skillwire Plus, Damage Compensator) sort as
  // "1-4, 10, 5-7, 8-9" since "1" < "5" < "8" as the first character but "10" also starts with "1".
  function sortItems(list, byPrice) {
    return list.slice().sort(byPrice
      ? (a, b) => parseNum(a.cost) - parseNum(b.cost)
      : (a, b) => (a.n || "").localeCompare(b.n || "", undefined, { numeric: true }));
  }
  // order=[] degenerates to "every group sorted, nothing pinned first" -- the same result a
  // dedicated labelSections(items, labelFn) used to compute via a near-identical copy of this loop.
  function orderedSections(items, labelFn, order) {
    const groups = {};
    items.forEach(it => { const g = labelFn(it); (groups[g] = groups[g] || []).push(it); });
    const extra = Object.keys(groups).filter(g => !order.includes(g)).sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
    return [...order, ...extra].map(g => ({ label: g, items: groups[g] || [] }));
  }
  function sectionsFor(def, items) {
    const k = def.k;
    if (k === "weapons") return orderedSections(items, weaponGroupLabel, WEAPON_GROUP_ORDER);
    if (k === "armor") return orderedSections(items, armorGroupLabel, ARMOR_GROUP_ORDER);
    if (k === "gear") return orderedSections(items, gearGroupLabel, []);
    if (k === "foci") return orderedSections(items, it => it.sub || "Foci", FOCI_GROUP_ORDER);
    if (k === "matrix") {
      const isComp = it => it.sub === "Cyberdeck Component";
      return [{ label: "Cyberdecks", items: items.filter(it => !isComp(it)) },
              { label: "Cyberdeck Components", items: items.filter(isComp) }];
    }
    if (k === "cyberware") return orderedSections(items, cyberGroupLabel, CYBER_GROUP_ORDER);
    return [{ label: null, items }];
  }
  function renderVehicleGroups(items) {
    const groups = {};
    items.forEach(v => { const t = vehicleSkillCategory(v); (groups[t] = groups[t] || []).push(v); });
    return VEHICLE_SKILL_ORDER.map(t => {
      const list = groups[t] || [];
      if (!list.length) return "";
      const subs = {};
      list.forEach(v => { const s = v.sub || "Other"; (subs[s] = subs[s] || []).push(v); });
      const inner = Object.keys(subs).sort((a, b) => a.localeCompare(b, undefined, { numeric: true })).map(s =>
        `<div class="gc-subcat">${esc(s)}</div>${sortItems(subs[s], true).map(gcItemRow).join("")}`).join("");
      return `<div class="gc-cat">${esc(t)}</div>${inner}`;
    }).join("");
  }

  /* ---------- tabs / list ---------- */
  function renderTabs() {
    qs("#gcTabs").innerHTML = activeCats().map(c =>
      `<button type="button" class="tab ${curCat === c.k ? "is-active" : ""}" data-cat="${c.k}">${esc(c.label)}</button>`).join("");
    root.querySelectorAll("[data-cat]").forEach(b => b.onclick = () => {
      curCat = b.dataset.cat; selected = null; renderTabs(); renderList(); renderInspector();
    });
  }

  function renderList() {
    const def = catDef(curCat);
    const base = (DATA[def.src || def.k] || []).filter(def.pick || (() => true));
    const items = base
      // Attach-only items (Smartgun System, Gel-Pack Armor, ...) fold into an already-owned
      // weapon/armor line instead of being a standalone purchase -- they're bought from a control
      // on that owned line (Manage Weapons/Manage Armor), not browsed here.
      .filter(it => !it.attachToWeapon && !it.attachToArmor)
      .filter(it => { const q = filter.toLowerCase(); return !q || (it.n || "").toLowerCase().includes(q) || (it.sub || "").toLowerCase().includes(q); });
    qs("#gcCount").textContent = `${items.length} item${items.length === 1 ? "" : "s"}`;
    const byPrice = (curCat === "vehicles" || curCat === "matrix");
    let html;
    if (curCat === "vehicles") {
      html = renderVehicleGroups(items);
    } else {
      html = sectionsFor(catDef(curCat), items).map(sec => {
        const rows = sortItems(sec.items, byPrice).map(gcItemRow).join("");
        if (!rows) return "";
        return (sec.label ? `<div class="gc-cat">${esc(sec.label)}</div>` : "") + rows;
      }).join("");
    }
    html = html || `<p class="empty-state">No matches.</p>`;
    const list = qs("#gcList");
    list.innerHTML = html;
    list.querySelectorAll("[data-pick]").forEach(el => el.onclick = () => {
      const it = findItem(curCat, el.dataset.pick);
      selected = { cat: curCat, item: it };
      selRating = 1;
      selOpts = [];
      selGrade = "Standard";
      selAddon = false;
      renderList(); renderInspector();
    });
  }

  /* ---------- inspector ---------- */
  const HIDE_KEYS = new Set(["n", "cat", "sub", "desc", "notes", "effect", "stats", "options", "descR", "effectR", "notesR"]);

  // Rated catalog items carry descR/effectR/notesR: their own wording with the rating left as a
  // template, filled in for an owned item at the rating it has. {r} is the rating; {r*2}, {r+1},
  // {floor(r/2)}, {ceil(r*r/10)} small arithmetic (+ - * / and floor/ceil, parsed here, never
  // eval'd); {[a|b|c]} the a/b/c entry for rating 1/2/3.
  function fillRated(text, r) {
    return String(text).replace(/\{([^{}]+)\}/g, (whole, ex) => {
      ex = ex.trim();
      if (ex[0] === "[" && ex[ex.length - 1] === "]") {
        const opts = ex.slice(1, -1).split("|");
        return opts[Math.min(opts.length, Math.max(1, r)) - 1];
      }
      const v = evalRatingExpr(ex, r);
      return v == null ? whole : v.toLocaleString("en-US");
    });
  }
  function evalRatingExpr(src, r) {
    const toks = src.match(/\d+|floor|ceil|r|[+\-*\/()]|\S/g) || [];
    let i = 0;
    const peek = () => toks[i];
    function factor() {
      const t = toks[i++];
      if (t === "r") return r;
      if (/^\d+$/.test(t)) return Number(t);
      if (t === "floor" || t === "ceil") {
        if (toks[i++] !== "(") throw 0;
        const v = expr();
        if (toks[i++] !== ")") throw 0;
        return Math[t](v);
      }
      if (t === "(") { const v = expr(); if (toks[i++] !== ")") throw 0; return v; }
      throw 0;
    }
    function term() {
      let v = factor();
      while (peek() === "*" || peek() === "/") v = toks[i++] === "*" ? v * factor() : v / factor();
      return v;
    }
    function expr() {
      let v = term();
      while (peek() === "+" || peek() === "-") v = toks[i++] === "+" ? v + term() : v - term();
      return v;
    }
    try { const v = expr(); return i === toks.length && Number.isFinite(v) ? v : null; } catch (e) { return null; }
  }
  // Owned items don't show prices: lines that ARE a price -- "Cost is 1,000 x Rating", "Base cost
  // ...", "Materials cost Force x 500 nuyen", an option's "adds +200 nuyen", the weapon foci's
  // "Reach 0 (Small): 100,000 + Rating x 90,000" table -- are left out of the owned view. A rule
  // that only mentions a cost ("a tailored diet at triple normal food cost", "0.5 Essence Cost
  // capacity", "new drugs cost 50") stays. Rated items drop other price lines in their own
  // effectR/notesR (tools/build_rated_text.py).
  const PRICE_LINE = /^(?:base |customization |materials )?costs?\b|^per-year cost$|\badds \+?[\d,]+\u00a5|Rating x [\d,]{4,}/i;
  const OWNED_RAW_SKIP = new Set(["rated", "maxRating", "minRating", "costUnit", "rateLabels", "bio", "mods", "modsPer"]);

  function statLine(it) {
    if (Array.isArray(it.stats) && it.stats.length)
      return it.stats.map(s => Array.isArray(s) ? `${esc(String(s[0]))} ${esc(String(s[1]))}` : esc(String(s))).join(DOT);
    const parts = [];
    const add = (k, v) => { if (v !== undefined && v !== null && v !== "") parts.push(`${k} ${esc(String(v))}`); };
    const isNA = v => v === null || v === "" || ["NA", "N/A", "-"].includes(String(v).toUpperCase());
    const addNA = (k, key) => {   // weapons/armor: always show the chip when the key is present; a dash means none / NA
      if (!(key in it)) return;
      const v = it[key];
      parts.push(`${k} ${isNA(v) ? "\u2014" : esc(String(v))}`);
    };
    addNA("Conceal", "conceal");
    addNA("Reach", "reach");
    add("Dmg", it.dmg); add("Mode", it.mode); add("Ammo", it.ammo);
    add("Ballistic", it.ballistic); add("Impact", it.impact);
    return parts.join(DOT);
  }
  function fmtVal(v) {
    if (v === undefined) return "";
    if (v === null || v === "") return "\u2014";   // present but N/A, e.g. Reach on a firearm -- match statLine()
    if (typeof v === "object") return esc(JSON.stringify(v));
    return esc(String(v));
  }
  // The read-only half of an item's stat block -- stat line, Cost/Essence/Avail/Index/Source,
  // description, requirements, effect, notes and the raw catalog fields -- at a given configuration
  // (cfg: {rating, grade, opts, costFactor, gradeTable}). The inspector wraps it with its own option
  // checkboxes and Grade/Rating/Qty/Buy row; itemSummaryHtml (below) shows it alone for an item a
  // runner already owns.
  function summaryParts(it, cat, cfg) {
    const rating = cfg.rating || 1, opts = cfg.opts || [], costFactor = cfg.costFactor || 1;
    const gt = cfg.gradeTable || null;
    const meta = [];
    const essLabel = cat === "bioware" ? "Body Index" : "Essence";
    const gradeable = !!gt && cat === "cyberware" && it.cat !== "other";
    const gMult = gradeable ? (gt[cfg.grade] || gt.Standard) : null;
    const showCost = !cfg.owned;   // an owned item's popup is about what it does, not its price
    if (it.rated) {
      const baseCost = unitCost(it, rating);
      if (showCost) meta.push(`<span><b>Cost</b> ${money((gradeable ? gradeNuyenCost(baseCost, gMult.nuyen) : baseCost) * costFactor)}</span>`);
      if (Array.isArray(it.essTbl) && it.essTbl[rating - 1] != null) {
        const baseEss = Number(it.essTbl[rating - 1]);
        meta.push(`<span><b>${essLabel}</b> ${esc(String(gradeable ? gradeEssenceCost(baseEss, gMult.ess) : baseEss))}</span>`);
      }
    } else {
      if (it.cost != null && showCost) {
        const baseCost = unitCost(it, rating, opts);
        meta.push(`<span><b>Cost</b> ${money((gradeable ? gradeNuyenCost(baseCost, gMult.nuyen) : baseCost) * costFactor)}</span>`);
      }
      if (it.ess != null) {
        const optEss = Array.isArray(it.options) ? it.options.reduce((a, o) => a + (opts.includes(o.n) ? (Number(o.ess) || 0) : 0), 0) : 0;
        const totEss = Math.round(((Number(it.ess) || 0) + optEss) * 100) / 100;
        meta.push(`<span><b>${essLabel}</b> ${esc(String(gradeable ? gradeEssenceCost(totEss, gMult.ess) : totEss))}</span>`);
      }
    }
    const kv = unitKarma(it, rating);
    if (kv) meta.push(`<span><b>Bonding</b> <span class="text-amber">${kv} Karma</span></span>`);
    // Some rated items are harder to find at higher levels (Wired Reflexes 3, Move-by-Wire): the
    // catalog's availTbl / indexTbl hold the per-level values, falling back to the flat ones.
    const perLevel = (tbl, flat) => (it.rated && Array.isArray(tbl) && tbl[rating - 1] != null) ? tbl[rating - 1] : flat;
    const avail = perLevel(it.availTbl, it.avail), index = perLevel(it.indexTbl, it.index);
    // Availability and Street Index are about buying one too, so an owned item leaves them out.
    if (avail && showCost) meta.push(`<span><b>Avail</b> ${esc(String(avail))}</span>`);
    if (index != null && showCost) meta.push(`<span><b>Index</b> ${esc(String(index))}</span>`);
    if (it.legal) meta.push(`<span><b>Legal</b> ${esc(String(it.legal))}</span>`);
    if (it.src) meta.push(`<span><b>Source</b> ${esc(String(it.src))}${it.pg ? " p." + esc(String(it.pg)) : ""}</span>`);

    const list = (title, xs) => `<div class="gc-blk"><h5>${title}</h5><ul>${xs.map(x => `<li>${esc(String(x))}</li>`).join("")}</ul></div>`;
    const reqNotes = gearRequirementNotes(it);
    // Full data dump so nothing needed for the sheet is hidden. An owned item (cfg.owned) drops the
    // per-rating tables and bonus encodings -- its rating is already chosen and Effect says what
    // the bonus does.
    const ownedNoise = k => cfg.owned && (/Tbl$/.test(k) || OWNED_RAW_SKIP.has(k));
    const rawRows = Object.keys(it).filter(k => !HIDE_KEYS.has(k) && !ownedNoise(k) && !["cost", "ess", "avail", "index", "availTbl", "indexTbl", "legal", "src", "pg"].includes(k))
      .map(k => `<tr><td>${esc(k)}</td><td>${fmtVal(it[k])}</td></tr>`).join("");
    const sl = statLine(it);
    // An owned rated item reads at its own rating (descR/effectR/notesR, fillRated) instead of the
    // buy screen's "per level" wording, and without price lines. "+Rating dice" (the foci) needs no
    // template of its own.
    const ownedText = (base, rated) => {
      if (!cfg.owned) return base;
      const r = Number(rating) || 1;
      const fill = s => fillRated(s, r).replace(/\+Rating dice/g, `+${r} dice`);
      if (Array.isArray(base) || Array.isArray(rated))
        return (it.rated && Array.isArray(rated) ? rated : base || []).map(it.rated ? fill : String).filter(x => !PRICE_LINE.test(x));
      return base == null && rated == null ? base : (it.rated ? fill(rated != null ? rated : base) : base);
    };
    const desc = ownedText(it.desc, it.descR), effect = ownedText(it.effect, it.effectR), notes = ownedText(it.notes, it.notesR);
    return {
      sub: `<div class="gc-insp__sub">${esc(it.cat || "")}${it.sub ? " " + DOT + " " + esc(it.sub) : ""}</div>`,
      stat: sl ? `<div class="gc-stat">${sl}</div>` : "",
      meta: `<div class="gc-meta">${meta.join("")}</div>`,
      desc: desc ? `<div class="gc-desc">${esc(desc)}</div>` : "",
      requires: reqNotes.length ? list("Requirements", reqNotes) : "",
      effect: Array.isArray(effect) && effect.length ? list("Effect", effect) : "",
      notes: Array.isArray(notes) && notes.length ? list("Notes", notes) : "",
      raw: rawRows ? `<div class="gc-raw"><table>${rawRows}</table></div>` : "",
    };
  }
  // An owned item's stat block for an info popup (play-sheet.html): the catalog entry at the
  // rating/grade/options the runner bought it with, plus any lines the host adds (cfg.extra, plain
  // text -- e.g. "Equipped", "Mounted on Ares Predator").
  function itemSummaryHtml(it, cat, cfg) {
    cfg = Object.assign({}, cfg, { owned: true });
    const p = summaryParts(it, cat, cfg);
    const owned = (cfg.opts || []).length ? `<div class="gc-blk"><h5>Options</h5><ul>${cfg.opts.map(o => `<li>${esc(String(o))}</li>`).join("")}</ul></div>` : "";
    const extra = (cfg.extra || []).length ? `<div class="gc-blk"><h5>This one</h5><ul>${cfg.extra.map(x => `<li>${esc(String(x))}</li>`).join("")}</ul></div>` : "";
    return p.sub + p.stat + p.meta + p.desc + extra + p.requires + p.effect + owned + p.notes + p.raw;
  }

  function renderInspector() {
    qs("#gcGrid").classList.toggle("is-inspecting", !!selected);
    const box = qs("#gcInsp");
    if (!selected) { box.innerHTML = `<p class="empty-state">Select an item to see its full stat block.</p>`; return; }
    const it = selected.item, itCat = selected.cat;
    const gradeable = isGradeable(it, itCat);
    // Optional host-offered purchase-time modification (e.g. armor gel-packs): a single toggle that
    // scales the price by addon.costMult and is folded into the bought line by the host's onPurchase.
    const addon = itemAddon ? itemAddon(it, selected.cat) : null;
    if (!addon) selAddon = false;
    const costFactor = (addon && selAddon && addon.costMult) ? addon.costMult : 1;
    const p = summaryParts(it, selected.cat, { rating: selRating, grade: selGrade, opts: selOpts, costFactor, gradeTable });
    const optionsBlk = Array.isArray(it.options) && it.options.length
      ? `<div class="gc-blk"><h5>Options</h5><div class="gc-opts">${it.options.map(o => {
          const on = selOpts.includes(o.n);
          const bits = [money(parseNum(o.cost))];
          if (o.ess != null) bits.push(esc(String(o.ess)) + " Ess");
          if (o.index != null) bits.push("Index " + esc(String(o.index)));
          if (o.avail) bits.push("Avail " + esc(String(o.avail)));
          return `<label class="gc-opt"><input type="checkbox" class="chk-reveal" data-opt="${esc(o.n)}"${on ? " checked" : ""}>
            <span class="gc-opt__b"><span class="gc-opt__n">${esc(o.n)} <span class="gc-opt__c">${bits.join(DOT)}</span></span>
            ${o.desc ? `<span class="gc-opt__d">${esc(o.desc)}</span>` : ""}</span></label>`;
        }).join("")}</div></div>` : "";
    const addonBlk = addon
      ? `<div class="gc-blk"><h5>Modification</h5><div class="gc-opts">
          <label class="gc-opt"><input type="checkbox" class="chk-reveal" id="gcAddon"${selAddon ? " checked" : ""}>
            <span class="gc-opt__b"><span class="gc-opt__n">${esc(addon.label)}${addon.note ? ` <span class="gc-opt__c">${esc(addon.note)}</span>` : ""}</span>
            ${addon.desc ? `<span class="gc-opt__d">${esc(addon.desc)}</span>` : ""}</span></label>
        </div></div>` : "";

    // Grade / Rating / Qty / Buy sit together as one action row -- whichever of the first three
    // doesn't apply to this item shows a greyed "-" instead of a live control.
    const gradeCtrl = gradeable
      ? (() => {
          const gopts = Object.keys(gradeTable).map(g => {
            const book = gradeTable[g].book;
            const locked = book && !pickerEnabledBooks.has(book);
            return `<option value="${esc(g)}" ${g === selGrade ? "selected" : ""} ${locked ? "disabled" : ""}>${esc(g)}${locked ? ` (needs ${esc(book)})` : ""}</option>`;
          }).join("");
          return `<select id="gcGrade" class="gc-rsel">${gopts}</select>`;
        })()
      : `<span class="gc-dash">&mdash;</span>`;
    const ratingCtrl = it.rated
      ? `<select id="gcRating" class="gc-rsel">${Array.from({ length: Math.max(1, Number(it.maxRating) || 1) }, (_, i) => i + 1)
          // rateLabels name what a rating step means (Optical Memory Chip "R3 (300 Mp)", a focus "Force 3").
          .map(r => `<option value="${r}" ${r === selRating ? "selected" : ""}>${Array.isArray(it.rateLabels) && it.rateLabels[r - 1] ? esc(String(it.rateLabels[r - 1])) : r}</option>`).join("")}</select>`
      : `<span class="gc-dash">&mdash;</span>`;
    const qtyCap = maxQtyFor(it, selected.cat);
    const qtyCtrl = qtyCap > 1
      ? `<input type="number" id="gcQty" min="1" max="${qtyCap}" value="1" style="width:56px">`
      : `<span class="gc-dash">&mdash;</span>`;

    box.innerHTML = `
      <div class="gc-insp__n">${esc(it.n)}</div>
      ${p.sub}${p.stat}${p.meta}${p.desc}
      ${p.requires}${p.effect}${optionsBlk}${addonBlk}${p.notes}
      <div class="gc-add">
        <span class="gc-add__f"><b>Grade</b> ${gradeCtrl}</span>
        <span class="gc-add__f"><b>Rating</b> ${ratingCtrl}</span>
        <span class="gc-add__f"><b>Qty</b> ${qtyCtrl}</span>
        ${onPurchase && qtyCap < 1
          ? `<button type="button" class="btn btn-cyan btn-sm gc-owned" id="gcBuy" disabled>Owned</button>`
          : `<button type="button" class="btn btn-green btn-sm" id="gcBuy" ${onPurchase ? "" : "disabled"}>Buy</button>`}
        <span class="gc-buy-msg" id="gcBuyMsg"></span>
      </div>
      ${p.raw}`;
    const rsel = qs("#gcRating");
    if (rsel) rsel.onchange = () => { selRating = Number(rsel.value) || 1; renderInspector(); };
    const gsel = qs("#gcGrade");
    if (gsel) gsel.onchange = () => { selGrade = gsel.value; renderInspector(); };
    box.querySelectorAll("[data-opt]").forEach(cb => cb.onchange = () => {
      const nm = cb.dataset.opt;
      if (cb.checked) { if (!selOpts.includes(nm)) selOpts.push(nm); }
      else selOpts = selOpts.filter(x => x !== nm);
      renderInspector();
    });
    const addonCb = qs("#gcAddon");
    if (addonCb) addonCb.onchange = () => { selAddon = addonCb.checked; renderInspector(); };
    const buyBtn = qs("#gcBuy");
    if (buyBtn && onPurchase) buyBtn.onclick = async () => {
      const qtyEl = qs("#gcQty");
      const qty = qtyEl ? Math.max(1, Math.min(qtyCap, Number(qtyEl.value) || 1)) : 1;
      const rating = it.rated ? selRating : null;
      const opts = selOpts.slice();
      const grade = isGradeable(it, selected.cat) ? selGrade : undefined;
      buyBtn.disabled = true; buyBtn.textContent = "Buying\u2026";
      try {
        // onPurchase returns a message string when the host has something the player needs to see
        // (a full block -- ownership cap, prerequisite, Essence/Body Index, "already own this exact
        // configuration" -- or a partial skip within a multi-unit buy). It's rendered right here in
        // the modal instead of the page-level #alert, which sits behind the modal overlay and was
        // going unseen. Anything else (undefined, for a clean success or a host like chargen's that
        // never blocks) shows the normal "Purchased!" confirmation.
        const result = await onPurchase([{ cat: selected.cat, n: it.n, rating, qty, opts, grade, addon: (addon && selAddon) ? addon.id : null, item: it }]);
        const msg = qs("#gcBuyMsg");
        if (msg) {
          const blocked = typeof result === "string" && result;
          msg.textContent = blocked || "Purchased!";
          msg.classList.remove("is-show", "is-err");
          void msg.offsetWidth;   // restart the fade animation on a repeat buy
          msg.classList.add("is-show");
          if (blocked) msg.classList.add("is-err");
        }
      } catch (e) {
        const msg = qs("#gcBuyMsg");
        if (msg) {
          msg.textContent = `Purchase failed // ${e.message}`;
          msg.classList.remove("is-show");
          void msg.offsetWidth;
          msg.classList.add("is-show", "is-err");
        }
      } finally {
        // The host has updated its owned lines by now: buying the last allowed copy turns the
        // button into "Owned" (as renderInspector would), keeping the message above on screen.
        if (maxQtyFor(it, itCat) < 1) {
          buyBtn.className = "btn btn-cyan btn-sm gc-owned"; buyBtn.textContent = "Owned";
        } else {
          buyBtn.disabled = false; buyBtn.textContent = "Buy";
        }
      }
    };
  }

  /* ---------- boot ---------- */
  // Both hosts (play-sheet.html, character-builder.html) already fetch weapons/armor/cyberware/
  // bioware/gear/vehicles for their own page before ever opening this picker -- opts.data lets them
  // hand that over so this only fetches the src(s) the host didn't already have (typically just
  // "foci", which neither host preloads).
  async function loadAll() {
    try {
      const srcs = [...new Set(activeCats().map(c => c.src || c.k))];
      const missing = srcs.filter(s => !(presetData && presetData[s]));
      const fetched = {};
      if (missing.length) {
        const results = await Promise.all(missing.map(s =>
          apiFetch("/catalog/" + s).then(r => r.ok ? r.json() : { items: [] }).catch(() => ({ items: [] }))));
        missing.forEach((s, i) => { fetched[s] = (results[i] && results[i].items) || []; });
      }
      srcs.forEach(s => { DATA[s] = (presetData && presetData[s]) || fetched[s] || []; });
      if (presetVehicleClasses) {
        VEHICLE_CLASSES = presetVehicleClasses;
      } else {
        const vc = await apiFetch("/catalog/vehicle-classes").then(r => r.ok ? r.json() : null).catch(() => null);
        VEHICLE_CLASSES = (vc && vc.classes) || {};
      }
      dataLoaded = true;
      renderTabs(); renderList(); renderInspector();
    } catch (e) {
      // In-modal like every other message here now -- the page-level #alert sits behind the modal
      // overlay and would go unseen.
      qs("#gcList").innerHTML = `<p class="empty-state" style="color:var(--red,#ff3333)">Load failed // ${esc(e.message)}</p>`;
    }
  }

  // rootEl: container to mount into (its innerHTML is fully owned/replaced by this module).
  // opts.onPurchase(entries): async callback invoked with a single-item array
  // [{cat,n,rating,qty,opts,grade,addon,item}] the moment "Buy" is clicked -- there's no cart/checkout
  // step. opts.itemAddon(item, cat): optional host hook returning {id,label,note,costMult} to offer a
  // single purchase-time modification toggle (e.g. armor gel-packs) on that item, or null for none --
  // when toggled on, the displayed cost is scaled by costMult and addon=id is passed through onPurchase.
  // opts.gradeTable: {GradeName: {ess,nuyen,book}} -- omit to hide grade choice entirely (bioware-only
  // hosts, or a host that doesn't want grade selection). opts.enabledBooks: Set of sourcebook keys,
  // used only to grey out a book-gated grade (e.g. Alpha needs SSC), same as every other catalog item.
  // opts.maxQty(item, cat): returns how many more of this item can actually be bought right now: 0
  // turns the Buy button into a disabled "Owned" (bought up to its cap), 1 collapses the Qty control to a
  // dash (nothing to choose), >1 makes it an editable number capped at that value. Omit for unlimited.
  // Purchase-result messages (blocked, failed, "Purchased!") render inline in the modal itself
  // (#gcBuyMsg) rather than through any page-level alert element, which can sit behind the modal.
  // opts.excludeCategories: array of CATS keys to hide entirely -- e.g. chargen excludes "foci"
  // because it has its own dedicated Foci step (Magic Rating cap, Adept-only weapon-focus gating,
  // bonding karma) that a bare picker purchase would silently bypass and then lose at commit time.
  // opts.data: {src: [items]} of catalogs the host already fetched for its own page -- skips this
  // module's own fetch for any src present. opts.vehicleClasses: same idea for /catalog/vehicle-classes.
  // initGearPicker.itemSummaryHtml(item, cat, cfg) -- an owned item's read-only stat block (above),
  // usable without ever opening the picker; cfg.gradeTable is passed in for the same reason.
  initGearPicker.itemSummaryHtml = itemSummaryHtml;
  return initGearPicker;
  function initGearPicker(rootEl, opts) {
    root = rootEl;
    onPurchase = (opts && opts.onPurchase) || null;
    gradeTable = (opts && opts.gradeTable) || null;
    pickerEnabledBooks = (opts && opts.enabledBooks) || new Set();
    itemAddon = (opts && opts.itemAddon) || null;
    maxQtyFn = (opts && opts.maxQty) || null;
    excludedCats = new Set((opts && opts.excludeCategories) || []);
    presetData = (opts && opts.data) || null;
    presetVehicleClasses = (opts && opts.vehicleClasses) || null;
    if (opts && opts.initialCat && CATS.some(c => c.k === opts.initialCat) && !excludedCats.has(opts.initialCat)) {
      // A Manage-X panel's "Buy X" shortcut always names its own tab explicitly -- if that's a
      // *different* tab than whatever was last active, a leftover search term from browsing a
      // different category would be confusing (e.g. searched "vehicle" while buying Cyberware, then
      // opened the picker again from Manage Vehicles and landed on an empty-looking list).
      if (opts.initialCat !== curCat) filter = "";
      curCat = opts.initialCat;
      selected = null;
    }
    if (excludedCats.has(curCat)) { curCat = activeCats()[0].k; selected = null; }
    root.innerHTML = `
      <div class="tabs tabs--green" id="gcTabs"></div>
      <div class="gc-toolbar">
        <input type="text" id="gcSearch" placeholder="Search this category..." autocomplete="off">
        <span class="gc-count" id="gcCount"></span>
      </div>
      <div class="gc-grid gc-grid--2col" id="gcGrid">
        <div class="gc-panel" id="gcListPanel">
          <h5 class="gc-panel__h">Items</h5>
          <div class="gc-list" id="gcList"><div class="loading">Loading catalog</div></div>
        </div>
        <div class="gc-panel" id="gcInspPanel">
          <h5 class="gc-panel__h"><button type="button" class="gc-back" id="gcBack">&larr; Back to list</button>Inspector</h5>
          <div id="gcInsp"><p class="empty-state">Select an item to see its full stat block, then Buy.</p></div>
        </div>
      </div>`;
    // Mobile only (see .gc-grid--2col media rules in style.css) -- the desktop side-by-side layout
    // gives list and inspector each their own independent scroll region, which only works with both
    // columns visible at once. Once that collapses to one column on a narrow screen there's no room
    // for both at natural height, so instead only one panel shows at a time (list vs inspector) and
    // the modal scrolls normally again. #gcGrid's is-inspecting class (set in renderInspector() below,
    // whenever something is selected) drives which one -- inert on desktop, where both always show.
    qs("#gcBack").onclick = () => { selected = null; renderList(); renderInspector(); };
    qs("#gcSearch").value = filter;
    // Debounced ~180ms so a full filter/sort/rebuild pass doesn't run on every keystroke.
    qs("#gcSearch").addEventListener("input", (e) => {
      const val = e.target.value;
      if (searchTimer) clearTimeout(searchTimer);
      searchTimer = setTimeout(() => { filter = val; renderList(); }, 180);
    });
    if (dataLoaded) { renderTabs(); renderList(); renderInspector(); }
    else { loadAll(); }
  }
})();
