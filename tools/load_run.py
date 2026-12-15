"""Load a run write-up (a filled-in copy of tools/run_template.toml) into the site.

    $env:SR_ADMIN_TOKEN = '<admin token>'
    python tools/load_run.py runs-private/silver-angel.toml              # local preview, port 8766
    python tools/load_run.py runs-private/silver-angel.toml --dry-run    # check names, write nothing
    python tools/load_run.py runs-private/silver-angel.toml --base https://<your-server> --live

It checks every name first, then: applies renames, creates the NPCs and locations the run
introduces (skipping any that already exist by name), logs the run with its GM notes, applies the
reputation and standing changes, awards Karma through the run (PUT /runs/{id}/karma), puts the
headlines at the front of the ticker, and prints a one-line summary for Discord. Anything other
than localhost needs --live. The token comes from SR_ADMIN_TOKEN, never the command line.
See docs/run-writeup-guide.md.
"""
from __future__ import annotations

import argparse
import os
import sys
import tomllib
from urllib.parse import urlparse

import httpx

CHANGE_TYPES = {"street_cred", "notoriety", "public_awareness", "org_standing", "heat"}
OUTCOMES = {"success", "partial_success", "failure", "critical_failure", "abandoned", "incidental"}
TICKER_MAX = 20


class LoadError(Exception):
    pass


def _norm(name: str) -> str:
    return " ".join(name.split()).casefold()


def _lookup(index: dict[str, dict], name: str, what: str) -> dict:
    hit = index.get(_norm(name))
    if hit is None:
        raise LoadError(f"Unknown {what}: {name!r}")
    return hit


# -- Building the payloads (no network) ---------------------------------------------------------

def build_changes(cfg: dict, pcs: dict[str, dict], orgs: dict[str, dict]) -> list[dict]:
    """[[change]] entries -> apply-changes items. ``runners`` may list several names."""
    out = []
    for entry in cfg.get("change", []):
        kind = entry["type"]
        if kind not in CHANGE_TYPES:
            raise LoadError(f"Unknown change type {kind!r}; use one of {sorted(CHANGE_TYPES)}")
        if kind == "org_standing" and not entry.get("org"):
            raise LoadError('An org_standing change needs org = "<organization name>"')
        org = _lookup(orgs, entry["org"], "organization") if kind == "org_standing" else None
        for name in entry["runners"]:
            pc = _lookup(pcs, name, "runner")
            item = {"type": kind, "character_id": pc["id"], "character_name": pc["name"],
                    "delta": int(entry["delta"]), "org_id": org["id"] if org else None,
                    "reason": entry.get("reason", "")}
            if org:
                item["org_name"] = org["name"]
                if entry.get("hidden"):
                    item["hidden"] = True
            out.append(item)
    return out


def knock_ons(changes: list[dict], orgs_by_id: dict[int, dict]) -> list[dict]:
    """The ally/rival standing ripples the server would propose for these changes, marked rejected."""
    out = []
    for ch in changes:
        if ch["type"] != "org_standing":
            continue
        src = orgs_by_id[ch["org_id"]]
        sign = 1 if ch["delta"] > 0 else -1
        for ids, direction, rel in ((src.get("ally_ids") or [], sign, "ally"),
                                    (src.get("enemy_ids") or [], -sign, "rival")):
            for org_id in ids:
                if org_id in orgs_by_id:
                    out.append({"type": "org_standing", "character_id": ch["character_id"],
                                "character_name": ch["character_name"], "delta": direction,
                                "org_id": org_id, "org_name": orgs_by_id[org_id]["name"], "ripple": True,
                                "reason": f"GM ruling: no knock-on change from {src['name']}'s {rel}."})
    return out


def build_gm_notes(cfg: dict, karma: dict[str, int]) -> str:
    notes = cfg.get("gm_notes", {})
    parts = []
    for label, key in (("SECRET", "secrets"), ("BACKGROUND", "background"), ("RECOVERED", "recovered")):
        parts += [f"{label} -- {text.strip()}" for text in notes.get(key, [])]
    # The tracked threads are stored on the run too, but no page shows that field: list them here.
    parts += [f"TRACKED -- {text.strip()}" for text in cfg.get("run", {}).get("tracked_consequences", [])]
    if karma:
        parts.append("KARMA -- " + ", ".join(f"{n} {k}" for n, k in karma.items())
                     + ". Applied to each Dossier through the run.")
    hidden = [c for c in cfg.get("change", []) if c.get("type") == "org_standing" and c.get("hidden")]
    if hidden:
        parts.append("HIDDEN STANDINGS -- " + "; ".join(
            f"{c['org']} {int(c['delta']):+} for {', '.join(c['runners'])}" for c in hidden)
            + ". The runners don't know yet; tick 'known' in World State > Edit when they find out.")
    if any(c.get("type") == "org_standing" for c in cfg.get("change", [])) and \
            not cfg.get("options", {}).get("record_rejected_knock_ons", False):
        parts.append("KNOCK-ONS -- The automatic ally/rival standing changes were not applied.")
    summary = notes.get("summary_as_submitted", "").strip()
    if summary:
        parts.append("--- GM RUN SUMMARY AS SUBMITTED ---\n\n" + summary)
    clar = notes.get("clarifications", [])
    if clar:
        parts.append("GM clarifications:\n" + "\n".join(f"- {c.strip()}" for c in clar))
    return "\n\n".join(parts)


def discord_line(run: dict, karma: dict[str, int]) -> str:
    rest = []
    if run.get("payout"):
        rest.append(f"Nuyen: {run['payout'].strip().rstrip('.')}.")
    if karma:
        rest.append("Karma (already on your Dossier): " + ", ".join(f"{n} {k}" for n, k in karma.items()) + ".")
    return f"**{run['title']}**" + (" -- " + " ".join(rest) if rest else "")


# -- Talking to the site ----------------------------------------------------------------------

class Site:
    def __init__(self, base: str, token: str, dry_run: bool):
        self.dry_run = dry_run
        self.client = httpx.Client(base_url=base, timeout=60, headers={"X-Admin-Token": token})

    def _check(self, r: httpx.Response):
        if r.status_code >= 400:
            raise LoadError(f"{r.request.method} {r.request.url.path} -> {r.status_code}: {r.text[:400]}")
        return r.json() if r.content else None

    def get(self, path):
        return self._check(self.client.get(path))

    def write(self, method, path, body=None, *, fake=None):
        if self.dry_run:
            print(f"  [dry run] {method} {path}")
            return fake
        return self._check(self.client.request(method, path, json=body))


def load(cfg: dict, site: Site) -> None:
    run_cfg = cfg["run"]
    opts = cfg.get("options", {})
    if run_cfg.get("outcome") and run_cfg["outcome"] not in OUTCOMES:
        raise LoadError(f"outcome must be one of {sorted(OUTCOMES)}")
    if any(_norm(r["title"]) == _norm(run_cfg["title"]) for r in site.get("/runs/")):
        raise LoadError(f"A run titled {run_cfg['title']!r} already exists; nothing was changed")

    # -- Check every name before writing anything -------------------------------------------
    chars = site.get("/characters/")
    char_index = {_norm(c["name"]): c for c in chars}
    renames = [(_lookup(char_index, r["character"], "character"), r["to"]) for r in cfg.get("rename", [])]
    pcs = {_norm(c["name"]): c for c in chars if c.get("is_pc")}
    for ch, new in renames:  # later lookups use the new names
        if ch.get("is_pc"):
            pcs.pop(_norm(ch["name"]), None)
            pcs[_norm(new)] = {**ch, "name": new}
    orgs_list = site.get("/organizations/")
    orgs = {_norm(o["name"]): o for o in orgs_list}
    orgs_by_id = {o["id"]: o for o in orgs_list}
    locs = {_norm(loc["name"]): loc for loc in site.get("/locations/")}
    new_locs = [loc for loc in cfg.get("location", []) if _norm(loc["name"]) not in locs]
    new_loc_names = {_norm(loc["name"]) for loc in new_locs}
    for name in run_cfg.get("locations", []):
        if _norm(name) not in locs and _norm(name) not in new_loc_names:
            raise LoadError(f"Unknown location: {name!r} (add it under [[location]] to create it)")
    runners = [_lookup(pcs, n, "runner") for n in run_cfg["runners"]]
    on_run = {r["id"] for r in runners}
    changes = build_changes(cfg, pcs, orgs)
    for ch in changes:
        if ch["character_id"] not in on_run:
            raise LoadError(f"Change for {ch['character_name']}, who isn't in run.runners")
    karma = {}
    for n, k in cfg.get("karma", {}).items():
        pc = _lookup(pcs, n, "runner")
        if pc["id"] not in on_run:
            raise LoadError(f"Karma for {pc['name']}, who isn't in run.runners")
        karma[pc["name"]] = int(k)
    org_ids = [_lookup(orgs, n, "organization")["id"] for n in run_cfg.get("organizations", [])]
    news = cfg.get("headline", [])
    existing_news = []
    if news:
        outlets = {_norm(o["name"]) for o in site.get("/news/outlets")}
        for h in news:
            if _norm(h["outlet"]) not in outlets:
                raise LoadError(f"Outlet {h['outlet']!r} isn't in the outlet list (Tools > News)")
        existing_news = site.get("/news/")
        if len(existing_news) + len(news) > TICKER_MAX:
            raise LoadError(f"The ticker holds {TICKER_MAX} headlines; {len(existing_news)} are there now and "
                            f"this adds {len(news)}. Delete some in Tools > News first.")
    excluded = knock_ons(changes, orgs_by_id) if opts.get("record_rejected_knock_ons") else []
    print("All names check out.")

    # -- Writes -----------------------------------------------------------------------------
    for ch, new in renames:
        site.write("PATCH", f"/characters/{ch['id']}", {"name": new})
        print(f"Renamed {ch['name']!r} -> {new!r}")
    source = run_cfg.get("source_adventure") or run_cfg["title"]
    for npc in cfg.get("npc", []):
        if _norm(npc["name"]) in char_index:
            print(f"NPC exists, left as is: {npc['name']}")
            continue
        body = {"is_pc": False, "source_adventure": source, **npc}
        body["is_active"] = body.pop("active", True)
        site.write("POST", "/characters/", body)
        print(f"NPC created: {npc['name']}")
    for loc in cfg.get("location", []):
        if _norm(loc["name"]) not in new_loc_names:
            print(f"Location exists, left as is: {loc['name']}")
            continue
        body = {"source_adventure": source, **loc}
        body["is_active"] = body.pop("active", True)
        locs[_norm(loc["name"])] = site.write("POST", "/locations/", body, fake={"id": 0, **body})
        print(f"Location created: {loc['name']}")

    payload = {
        "title": run_cfg["title"], "session_date": run_cfg["session_date"],
        "outcome": run_cfg.get("outcome"), "employer": run_cfg.get("employer") or None,
        "objective": run_cfg["objective"].strip(), "result": run_cfg["result"].strip(),
        "payout": run_cfg.get("payout") or None,
        "casualties": (run_cfg.get("casualties") or "").strip() or None,
        "outcome_tags": run_cfg.get("tags", []),
        "consequences_active": run_cfg.get("tracked_consequences", []),
        "gm_notes": build_gm_notes(cfg, karma),
        "changes_applied": changes, "changes_excluded": excluded,
        "participant_ids": [r["id"] for r in runners],
        "location_ids": [locs[_norm(n)]["id"] for n in run_cfg.get("locations", [])],
        "org_ids": org_ids,
    }
    run = site.write("POST", "/runs/", payload, fake={"id": 0, "run_number": "?"})
    print(f"Run #{run['run_number']} logged: {run_cfg['title']}")
    # The run now exists, so a rerun would stop at the title check: if a later step fails, say what
    # reached the site and what is left to do by hand.
    try:
        _after_run(site, run, changes, karma, pcs, news, existing_news)
    except LoadError as exc:
        raise LoadError(f"{exc}\nThe run itself WAS logged (run #{run['run_number']}, id {run['id']}), with any "
                        "renames, NPCs and locations above. Finish the remaining steps by hand (reputation "
                        "changes, Karma on the run page, headlines in Tools > News); rerunning this file "
                        "will stop at the title check.") from exc
    print("\nDiscord:\n" + discord_line(run_cfg, karma))


def _after_run(site: Site, run: dict, changes: list, karma: dict, pcs: dict, news: list,
               existing_news: list) -> None:
    if changes:
        res = site.write("POST", "/runs/apply-changes", {"changes": changes},
                         fake={"applied": changes, "errors": []})
        print(f"Applied {len(res['applied'])} reputation/standing changes"
              + (f"; ERRORS: {res['errors']}" if res["errors"] else ""))
    if karma:
        site.write("PUT", f"/runs/{run['id']}/karma",
                   {"awards": {str(pcs[_norm(n)]["id"]): k for n, k in karma.items()}})
        print("Karma awarded: " + ", ".join(f"{n} {k}" for n, k in karma.items()))
    if news:
        # The new run's headlines lead the ticker; existing ones follow in their current order.
        for i, h in enumerate(news, 1):
            site.write("POST", "/news/", {"outlet": h["outlet"], "headline": h["headline"].strip(),
                                          "is_published": h.get("published", True), "sort_order": i * 10})
        for j, old in enumerate(existing_news, len(news) + 1):
            if old["sort_order"] != j * 10:
                site.write("PATCH", f"/news/{old['id']}", {"sort_order": j * 10})
        print(f"Headlines added: {len(news)} (the ticker leads with them)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("writeup", help="the filled-in .toml")
    ap.add_argument("--base", default="http://127.0.0.1:8766", help="site to load into (default: local preview)")
    ap.add_argument("--live", action="store_true", help="required for anything other than localhost")
    ap.add_argument("--dry-run", action="store_true", help="check every name and show the writes, change nothing")
    args = ap.parse_args()

    host = urlparse(args.base).hostname or ""
    if host not in ("127.0.0.1", "localhost") and not args.live:
        print(f"{args.base} is not local. Add --live to write to it.", file=sys.stderr)
        return 2
    token = os.environ.get("SR_ADMIN_TOKEN", "").strip()
    if not token:
        print("Set SR_ADMIN_TOKEN to an admin token first.", file=sys.stderr)
        return 2
    with open(args.writeup, "rb") as f:
        cfg = tomllib.load(f)
    print(f"Target: {args.base}{'  [DRY RUN]' if args.dry_run else ''}")
    try:
        load(cfg, Site(args.base, token, args.dry_run))
    except LoadError as exc:
        print(f"\nStopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
