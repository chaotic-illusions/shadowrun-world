# Logging a run: write-up, preview, go live

The GM fills in one file per run, previews it on a local copy of the live database, and loads the
same file onto the live site once it looks right. Nothing touches the live site until step 5.

| Piece | What it is |
|---|---|
| `tools/run_template.toml` | The blank write-up. Every field is commented. |
| `runs-private/` | Where filled-in write-ups live. Git-ignored and Docker-ignored: they hold GM secrets. |
| `tools/preview-prod-copy.ps1` | Copies the live database from `S:\var\shadowrun-world\data` and runs this checkout on it at http://127.0.0.1:8766/ui/. |
| `tools/load_run.py` | Loads a write-up into a site. Local preview by default; the live site needs `--live`. |

## 1. Write it up

Copy the template and fill it in:

```
Copy-Item tools\run_template.toml runs-private\<run-name>.toml
```

What goes where:

- **`[run]`**: what players see on the Runs page (objective, result, casualties, tags), plus the
  runner list and session date. Write `result` as the story the runners lived. Paragraph breaks
  show on the page. Nothing secret belongs here.
- **`[gm_notes]`**: secrets, background, recovered gear, your raw summary, and clarifications.
  Only the GM sees these.
- **`[[npc]]` / `[[location]]`**: new people and places the run introduced. `description` is what
  players see; `notes` is GM-only. Anything already on the site with the same name is left alone.
- **`[[change]]`**: street cred, notoriety, public awareness, heat, org standing. One entry can list
  several runners. Automatic ally/rival knock-on standings are *not* applied. An org standing with
  `hidden = true` counts like any other, but only the GM sees it until you tick "known" for it in
  World State > Edit (a Johnson's real backer, a corp that has the runners' faces).
- **`[karma]`**: each runner's award. It goes straight onto their Dossier (every 10th point earned
  lands in Karma Pool), and the run records it, so a corrected number later moves only the change.
- **`[[headline]]`**: news for the World State ticker. Outlets must exist in Tools > News. New
  headlines go to the front; the ticker holds 20.

Claude can draft the whole file from a rough session summary. Review it before going on.

## 2. Start the preview

In a PowerShell window (S: must be connected):

```
.\tools\preview-prod-copy.ps1
```

It copies the live database fresh each time, so re-running it throws away the previous preview.
Leave the window open; Ctrl+C stops it.

## 3. Load the write-up into the preview

In a second PowerShell window:

```
$env:SR_ADMIN_TOKEN = '<your admin token>'
.\.venv\Scripts\python.exe tools\load_run.py runs-private\<run-name>.toml --dry-run
.\.venv\Scripts\python.exe tools\load_run.py runs-private\<run-name>.toml
```

`--dry-run` checks every runner, org, location and outlet name and lists the writes without making
them. Every name is checked before anything is written, so a typo stops it cleanly. It refuses to
load a run whose title already exists.

## 4. Look it over

Browse http://127.0.0.1:8766/ui/ and log in with your normal admin token (the copy has the same
tokens). Check Runs (and Switch to Runner View to see exactly what players see), World State and the
ticker, the new NPCs and locations, and the Dossiers' Karma.

To change something: edit the `.toml`, re-run step 2 for a fresh copy, then step 3 again.

## 5. Go live

```
.\.venv\Scripts\python.exe tools\load_run.py runs-private\<run-name>.toml --base https://<your-server> --live
```

It prints a one-line **Discord** summary (nuyen and Karma) at the end. Post that.

## Notes

- Nuyen and gear aren't tracked by the app: the payout and RECOVERED lines are records; players
  adjust their own sheets.
- The preview runs *this checkout's* code. If the live server is behind (not yet pulled and
  rebuilt), something that works in the preview may not exist live yet -- deploy first.
- The copy is a plain file copy of a live database. It's reliable when nobody is mid-edit on the
  site; if a preview looks odd, take a fresh copy.
