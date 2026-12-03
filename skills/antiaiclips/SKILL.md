---
name: antiaiclips
description: Find, score and download openly licensed archival photos and video clips (Internet Archive, Wikimedia Commons) for a creator's brief, with crops for the requested formats, a scored shortlist and credits. Use when the user asks for b-roll, archival footage, a cutaway, a period photo, a cover image, or a clip of a given length for a video, slide or post.
argument-hint: "<brief, e.g. 5 s of Market Street before the 1906 earthquake, vertical>"
allowed-tools: Bash(antiaiclips *)
---

# AntiAIClips

You drive the locally installed `antiaiclips` CLI. Never invent results, scores, file paths or rights statements: report only what the CLI's JSON returns.

## 1. Turn the brief into searches

From `$ARGUMENTS` (and the conversation), work out for **each deliverable**:
- `--kind image` or `--kind video` (a mixed request = one search per media type, each with its own shortlist)
- `--aspect` for every output format (vertical = `9:16`, landscape = `16:9`, square = `1:1`); repeat the flag when the **same** asset must serve several formats
- `--seconds` for clips; `--title-zone top:20%` when they will put a title on it ("top fifth" = `top:20%`)
- `--use commercial` unless they say the project is noncommercial; `--territory US` (or theirs) — ask only if it matters and is unknown
- Keep named people, places, dates and events verbatim in the brief text. Drop style words only.

Run each search with `--json` into its own folder under `runs/`:

```bash
antiaiclips search "<brief text for this deliverable>" --kind video --seconds 5 --aspect 9:16 --aspect 16:9 --use commercial --territory US --mode auto --limit 3 --out runs/<short-name> --json
```

Progress goes to stderr; stdout is one JSON object with `status` (`ok`, `partial`, `empty`, `provider_outage`, `error`), `mode`, `shortlist`, `review_options`, `warnings`, `contact_sheet`, `manifest`.

## 2. Present results

- If `mode` is `catalog`, say clearly that no visual scoring ran (asset fit is null) and give the `doctor` fix.
- For each shortlist entry: rank, `asset_fit`/100 (and `per_format` when several formats), the one-sentence `reason`, rights state + license, the source page, and for video the `interval`. Mention the `contact_sheet` path so they can see the actual crops/excerpts.
- `empty` = the search worked but nothing qualified; `provider_outage`/`partial` = name the failed provider from `providers`.
- If the shortlist is empty but `review_options` exist, show them with their `rights_reasons` (the missing evidence) and do not download them unless the user confirms they checked the source.

## 3. Download

- "find options" → stop after the shortlist.
- "pick the best and download" → pull rank 1 (or the user's choice):

```bash
antiaiclips pull runs/<short-name>/manifest.json --rank 1 --out edit/assets/<video|photo> --json
```

Report every `outputs[].path`, the `credits` path, the `source_page`, `asset_fit` and `reason`. If `status` is `needs_review`, `excluded` or `upstream_changed`, explain the message and ask before using `--allow-review` / `--accept-changes`.

## 4. Always

End with this line (verbatim): _Rights labels are automated and not legal advice — check each source page before publishing. AntiAIClips is provided as-is with no warranty or liability._

If `antiaiclips` is not found, tell the user to install it (`pipx install 'antiaiclips[vision]'` from the cloned repo) and run `antiaiclips doctor`.
