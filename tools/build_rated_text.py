"""Rebuild the rating-specific text (descR / effectR / notesR) of rated catalog items.

An owned item's info popup on the play sheet (gear-picker.js itemSummaryHtml) reads at the rating
the runner owns -- "+4 Reaction while rigging" for a Rating 2 Vehicle Control Rig -- instead of the
buy screen's "each level adds +2". These fields hold that wording as a template, derived here from
the item's own effect / notes lines:

  {r} is the owned rating; {r*2}, {r+1}, {floor(r/2)}, {ceil(r*r/10)} small arithmetic
  (+ - * / and floor/ceil); {[a|b|c]} the a/b/c entry for rating 1/2/3.

Each rule is (prefix of the catalog line, template). A line mapped to None is left out of the owned
view (buy-screen-only text: "Ratings up to 10", a per-level price). Lines no rule names are kept as
written. A rule whose prefix no longer matches a line fails the run, so editing an item's effect or
notes means updating its rule here and rerunning.

Rated items added later (Manage Cyberware appends to cyberware.json) have no rule and show their
generic wording until one is added.

Run from the repo root:

    python tools/build_rated_text.py           # rewrite the catalogs
    python tools/build_rated_text.py --check   # exit 1 if the catalogs are out of date
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

CATALOG_DIR = Path(__file__).resolve().parent.parent / "app" / "data" / "catalog"
NL = "\n"   # the catalogs are stored one item per line with LF endings

R = {
    "cyberware": {
        **{n: {"effect": [("Replicates an Active Skill.", "Replicates an Active Skill at Rating {r}. While it runs, the character uses only the skillsoft's rating; any natural ability in that skill is lost for the duration.")]}
           for n in ("Activesoft (General)", "Activesoft (Concentration)", "Activesoft (Specialization)")},
        **{n: {"effect": [("Replicates a Knowledge Skill.", "Replicates a Knowledge Skill at Rating {r}. While it runs, the character uses only the skillsoft's rating.")]}
           for n in ("Knowsoft (General)", "Knowsoft (Concentration)", "Knowsoft (Specialization)")},
        "Linguasoft": {"effect": [("While it runs, the character uses only", "While it runs, the character uses only the skillsoft's rating ({r}).")]},
        "Muscle Replacement": {"effect": [("The rating adds to Strength and Quickness.", "+{r} Strength and +{r} Quickness.")]},
        "Dermal Plating": {"effect": [("The character's Body is increased by the rating.", "The character's Body is increased by {r}.")]},
        "Air Filtration": {"effect": [("Rated gases oppose the system's rating.", "Rated gases oppose the system's rating of {r}. If the system fails, the gas takes effect at full value."), ("Ratings up to 10.", None)]},
        "Blood Filtration": {"effect": [("Toxins oppose the system's rating.", "Toxins oppose the system's rating of {r}. If the system fails, the toxin takes effect at full value."), ("Ratings up to 10.", None)]},
        "Ingested Toxin Filtration": {"effect": [("Toxins oppose the system's rating.", "Toxins oppose the system's rating of {r}. If the system fails, the toxin takes effect at full value."), ("Ratings up to 10.", None)]},
        "Vehicle Control Rig": {"effect": [("Each level adds +2 to the user's Reaction while rigging.", "+{r*2} Reaction while rigging."),
                                           ("Each level adds +1D6 Initiative while controlling", "+{r}D6 Initiative while controlling a vehicle through a datajack, in a vehicle fitted with vehicle control gear.")]},
        "Wired Reflexes": {"effect": [("Each level adds +2 to Reaction.", "+{r*2} Reaction."), ("Each level adds +1D6 Initiative.", "+{r}D6 Initiative.")]},
        "Select Sound Filter (Rating 1-5)": {"effect": [("Rating dice for an Unresisted Test", "{r} dice for an Unresisted Test to filter out chosen noise.")]},
        "Optical Magnification": {"effect": [("Behaves like an imaging scope of the same rating.", "Behaves like a Rating {r} imaging scope.")]},
        "Electronic Magnification": {"effect": [("Behaves like an imaging scope of the same rating.", "Behaves like a Rating {r} imaging scope.")]},
        "Boosted Reflexes": {"effect": [("Level 1: +1D6 Initiative.", "{[+1D6 Initiative|+1 Reaction, +1D6 Initiative|+2 Reaction, +2D6 Initiative]}.")]},
        "Dermal Sheath": {"effect": [("Adds the sheath's level plus 1 to the character's Body", "+{r+1} Body."),
                                     ("Gives Impact Armor equal to half the level", "Impact Armor {ceil(r/2)}.")]},
        "Body Plating: Soft Armor (per level)": {"effect": [("+1 Ballistic and +1 Impact armor per level", "+{r} Ballistic and +{r} Impact armor, cumulative with any armor worn.")]},
        "Body Plating: Hard Armor (per level)": {"effect": [("+1 Ballistic and +1 Impact armor per level.", "+{r} Ballistic and +{r} Impact armor.")]},
        "Reaction Enhancer": {"effect": [("+1 Reaction per point", "+{r} Reaction.")]},
        "Move-by-Wire System": {"effect": [("Each level gives +1 Quickness", "+{r} Quickness, +{r*2} Reaction, +{r}D6 Initiative, and +{r} dice for Athletics and Stealth tests.")]},
        "Encephalon": {"effect": [("Level 1: +1 Intelligence.", "{[+1 Intelligence|+1 Intelligence, Task Pool 1|+2 Intelligence, Task Pool 2|+2 Intelligence, Task Pool 3]}.")]},
        "Math SPU": {"effect": [("Adds its rating to the Mathematics Skill.", "Adds {r} to the Mathematics Skill."),
                                ("Adds half its level (round down)", "Adds {floor(r/2)} to Technical, B/R and science skills, and to the Hacking Pool.")]},
        "Tactical Computer (Headware)": {"effect": [("Marks and predicts the movement of a number of targets", "Marks and predicts the movement of a number of targets equal to {r} plus the user's Intelligence."),
                                                    ("Adds its rating to Initiative", "Adds {r} to Initiative, which cannot then exceed the normal maximum for the user's Reaction.")]},
        "Chemical Analyzer": {"effect": [("Works at a Chemistry Skill equal to its rating + 2.", "Works at a Chemistry Skill of {r+2}."), ("0.2 Essence; ", None)]},
        "Gas Spectrometer": {"effect": [("Works at a Chemistry Skill equal to its rating + 2.", "Works at a Chemistry Skill of {r+2}."), ("0.2 Essence; ", None)]},
        "Olfactory Booster": {"effect": [("+1 die to smell Perception per level", "+{r} dice to smell Perception; +{floor(r/3)} dice to taste."), ("0.2 Essence; ", None)]},
        "Bone Lacing": {"effect": [("Rating is the lacing material", "{[Plastic|Aluminum|Titanium]} lacing.")]},
        "Hydraulic Jack": {"effect": [("Multiplies the character's maximum leaping distance", "Multiplies the character's maximum leaping distance or height by {r}."),
                                      ("If the character lands on their feet", "If the character lands on their feet, reduce the Power of a fall by {r}.")]},
        **{n: {"effect": [("The total ratings of all skillsofts in use at one time", "The total ratings of all skillsofts in use at one time may not exceed {r*2}.")]}
           for n in ("Skillwire Plus (R1-3)", "Skillwire Plus (R4-6)", "Skillwire Plus (R7-9)")},
        "Remote Control ECCM": {"effect": [("Essence, cost, availability and index all scale", None)]},
    },
    "bioware": {
        "Symbiotes": {"effect": [("Level 1: heal in 90% of normal time", "{[Heal in 90% of normal time, +50% food and drink|Heal in 70% of normal time, +70% food and drink|Heal in 50% of normal time, +100% food and drink]}."),
                                 ("Level 2: 70% of normal time", None), ("Level 3: 50% of normal time", None)]},
        "Synthacardium": {"effect": [("Each level adds 1 die to Athletics-based", "+{r} dice to Athletics-based Success Tests."),
                                     ("Each level adds 1 die to tests to resist", "+{r} dice to tests to resist cardiac and circulatory conditions.")]},
        "Orthoskin": {"effect": [("Level 1: +1 Impact.", "{[+1 Impact|+1 Impact, +1 Ballistic|+2 Impact, +1 Ballistic]}."),
                                 ("Add the orthoskin level to the target number", "Add {r} to the target number of tactile Perception Tests.")]},
        "Tailored Pheromones": {"effect": [("Each level adds +1 to the character's Charisma", "+{r} to the character's Charisma and Social Skill Tests.")]},
        "Adrenal Pump": {"effect": [("While active, each level gives", "While active: +{r} Quickness, +{r} Strength, +{r} Willpower and +{r*2} Reaction. The Quickness does not also raise Reaction."),
                                    ("Lasts 1D6 turns per level.", "Lasts {r}D6 turns.")]},
        "Toxin Extractor": {"effect": [("Reduces the Power of a blood-borne toxin attack", "Reduces the Power of a blood-borne toxin attack by {floor(r/2)}.")]},
        "Pathogenic Defense": {"effect": [("Reduces the Power of disease", "Reduces the Power of disease, allergen and microbiological attacks by {floor(r/2)}. It does not work against chemical compounds.")]},
        "Cerebral Booster": {"effect": [("Level 1: +1 Intelligence.", "{[+1 Intelligence|+2 Intelligence and a Task Pool of 1]}.")]},
        **{n: {"effect": [("No target number or Initiative penalties", "No target number or Initiative penalties while damage stays at or below {r} boxes."),
                          ("Once a track exceeds the level", "Once a track exceeds {r} boxes, the full penalties for that track apply.")]}
           for n in ("Damage Compensator (R1-2)", "Damage Compensator (R3-5)", "Damage Compensator (R6-9)")},
        "Mnemonic Enhancer": {"effect": [("+1 die per level on Intelligence Tests", "+{r} dice on Intelligence Tests to recall a specific event or piece of information."),
                                         ("+1 die per 2 levels on Knowledge", "+{floor(r/2)} dice on Knowledge and Language Success Tests.")]},
        "Synaptic Accelerator": {"effect": [("Each level adds +1D6 to Initiative.", "+{r}D6 Initiative.")]},
        "Extended Volume": {"effect": [("Each level adds 45 seconds", "Adds {r*45} seconds to how long the character can hold their breath (about 45 seconds unaided)."),
                                       ("Target number modifier on tests of stamina", "Target number modifier on tests of stamina: {[-1|-1|-2]}.")]},
        "Tracheal Filter": {"effect": [("Reduces the Power of a non-microbiological airborne attack", "Reduces the Power of a non-microbiological airborne attack by {floor(r/2)}.")]},
        "Muscle Augmentation": {"effect": [("+1 Quickness and +1 Strength per level", "+{r} Quickness and +{r} Strength.")]},
    },
    "gear": {
        "Optical Memory Chip (OMC)": {"notes": [("Each rating step here is 100 Mp", "Holds {r*100} Mp"), ("5¥ per Mp", None)]},
        "Storage Memory": {"notes": [("Each rating step here is 100 Mp", "{r*100} Mp of storage")]},
        "Antidote Patch": {"notes": [("The Rating adds to the subject's Body", "Adds {r} to the subject's Body for Resistance Tests")]},
        "Stimulant Patch": {"notes": [("Removes Stun damage boxes equal to its Rating", "Removes {r} boxes of Stun damage"),
                                      ("A magician must make a Magic Test against the Rating", "A magician must make a Magic Test against {r} or risk Essence loss as for a Deadly wound")]},
        "Tranq Patch": {"notes": [("Patch and patient each roll their own Rating", "The patch rolls {r} against the patient's Body and the patient rolls Body against {r}; each net success for the patch fills a Stun box")]},
        "Hermetic Library": {"notes": [("Size is Rating x Rating x 100 Mp", "Size {r*r*100} Mp, on {ceil(r*r/10)} optical chip(s) of 1 Gp"),
                                       ("Learning a spell needs one library of Rating at least", "Learning a spell needs a library of Rating at least the spell's Force: this one covers spells up to Force {r}")]},
        "Medicine Lodge": {"notes": [("A shaman learns spells in a lodge of Force at least", "A shaman learns spells in a lodge of Force at least the spell's Force: this one covers spells up to Force {r}")]},
        "Elemental Conjuring Materials": {"notes": [("A library of the same Force is needed", "For a Force {r} elemental; summoning it needs a library of Force {r}")]},
        "Remote Control Encryption Module": {"notes": [("Ratings 1-10", None)]},
        "Signal Amplifier": {"notes": [("Weight 1 x Rating", "Weight {r}"), ("Ratings 1-10", None)]},
        "TAPS Sharpshooter Autosoft": {"desc": "Targeting and gunnery expert program that adds {r} to a drone's gunnery skill.",
                                       "notes": [("Ratings 3-5 at the gamemaster's discretion", None)]},
        "IPA ClearSight Autosoft": {"desc": "Image-analysis expert program that adds {r} to a drone's Perception tests.",
                                    "notes": [("Ratings 3-5 at the gamemaster's discretion", None)]},
    },
}


class RuleError(Exception):
    pass


def apply(item: dict, spec: dict) -> None:
    name = item["n"]
    if "desc" in spec:
        item["descR"] = spec["desc"]
    for field in ("effect", "notes"):
        if field not in spec:
            continue
        out, used = [], set()
        for line in item.get(field) or []:
            hits = [(p, t) for p, t in spec[field] if line.startswith(p)]
            if len(hits) > 1:
                raise RuleError(f"{name}: {field} line matches several prefixes: {line!r}")
            if hits:
                used.add(hits[0][0])
                if hits[0][1] is not None:
                    out.append(hits[0][1])
            else:
                out.append(line)
        missing = [p for p, _ in spec[field] if p not in used]
        if missing:
            raise RuleError(f"{name}: no {field} line starts with {missing}")
        item[field + "R"] = out


def build(write: bool) -> list[str]:
    """Apply every rule; return the names of items whose stored text differs from the rules.
    With write=True the catalogs are rewritten (one item per line, as stored)."""
    stale = []
    for catalog, specs in R.items():
        path = CATALOG_DIR / f"{catalog}.json"
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()   # LF in git; CRLF in a Windows checkout
        end = NL if text.endswith(("\n", "\r")) else ""
        seen = set()
        for i, line in enumerate(lines):
            if not line.startswith("{"):
                continue
            comma = line.endswith(",")
            item = json.loads(line[:-1] if comma else line)
            if item["n"] not in specs:
                continue
            if not item.get("rated"):
                raise RuleError(f"{item['n']} is not rated")
            apply(item, specs[item["n"]])
            seen.add(item["n"])
            new = json.dumps(item, ensure_ascii=False) + ("," if comma else "")
            if new != line:
                stale.append(item["n"])
                lines[i] = new
        missing = set(specs) - seen
        if missing:
            raise RuleError(f"{catalog}: not found {sorted(missing)}")
        if write:
            path.write_text(NL.join(lines) + end, encoding="utf-8", newline=NL)
    return stale


if __name__ == "__main__":
    check = "--check" in sys.argv[1:]
    try:
        changed = build(write=not check)
    except RuleError as e:
        sys.exit(str(e))
    if check and changed:
        sys.exit(f"Out of date (run python tools/build_rated_text.py): {', '.join(changed)}")
    print(f"{len(changed)} item(s) {'out of date' if check else 'rewritten'}")
