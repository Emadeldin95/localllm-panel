# Ollama Panel

A local web control panel for Ollama: manage models, watch the GPU, download from the
Ollama library, make per-app presets, test models, and avoid colliding with other apps
(such as a scheduled job) that use the GPU on a schedule.

Python standard library only. No installs, no CDN, no keys.

## Run

    python ollama_panel.py            (opens http://127.0.0.1:8788/)
    python ollama_panel.py --no-browser --port 8788 --ollama http://127.0.0.1:11434

Or double-click `run_panel.bat`. Needs Python 3.12+. Ollama must be running
(default http://127.0.0.1:11434). The panel polls status every 3 seconds.

## Features

- **Header**: Ollama version and reachability (red banner and Retry when down), models
  folder (`OLLAMA_MODELS` or `%USERPROFILE%\.ollama\models`), link to ollama.com/library,
  GPU memory/utilisation/temperature (nvidia-smi), disk used by models and free space.
- **Running now** (`/api/ps`): size, % on GPU vs CPU (warns if not 100% GPU), context,
  countdown to unload, Unload button.
- **Models tab**: name, family, parameters, quantisation, disk size, modified date,
  context length, a "fits GPU" badge, and Load / Unload / Re-pull / Details / Delete
  (delete needs the exact name typed). Load uses the default keep_alive shown above the table.
- **Download tab**: a queue (one download at a time) with progress, speed, ETA and a Cancel
  button. Cancelling keeps partial data; pulling again resumes.
- **Marketplace tab**: opens with the full ollama.com library (about 280 models; one page each for
  `library?sort=popular` and `library?sort=newest`, cached 30 minutes). Everything after that is
  client-side over the loaded list (DOM built once, rows hidden/reordered):
  - Sort (plus an asc/desc button): Popular and Newest (ollama.com order), Name A-Z, Most pulls,
    Recently updated ("2 weeks ago" text turned into an approximate age), Smallest / Largest size
    (by the smallest listed parameter size). Models with no value go last.
  - Filters, combined with AND: text (name + description), capability chips (all selected must
    match), size chips Tiny <4b, Small 4-9b, Medium 10-16b, Large 17-40b, Huge >40b (any listed size
    in a selected bucket), Installed / Not installed (from local `/api/tags`, matched on the model
    name without the tag), and "fits my GPU".
  - "fits my GPU" keeps models with at least one size that fits. Listed sizes are parameter counts,
    so GB is estimated as `params_billion * 0.6 + 1.5` (Q4 weights + context) and must be within 90%
    of total VRAM (same rule as the GPU fit badge). Hover the toggle for the same note.
  - "Clear filters" resets them; the header shows "N models (showing M)"; the last sort and filters
    are remembered in the browser (localStorage). Enter, or the Search ollama.com button, runs a
    server search when nothing matches.
  - Click a model to open its tags (size, context, input type, fits badge, Download button which
    feeds the queue).
- **Presets tab**: creates a derived model with `POST /api/create` (`from` the base, with
  `num_ctx`, `temperature`, `top_p`, `num_predict`, optional system prompt) so apps just call
  the preset name. Recorded in `data/presets.json`.
- **Chat / Compare tab**: streams an answer and shows tokens/s, prompt tokens and load time.
  Compare runs model A and then model B, never at once. Nothing is stored.
- **Usage notes tab**: copy-ready model name, base URL, curl, Python (urllib and requests)
  and OpenAI-compatible (`/v1`) snippets for any model or preset.
- **Schedules tab**: apps that use the GPU at a fixed minute each hour. Default
  `{"name": "MyApp", "minute": 5, "window_min": 10}`. From `window_min` minutes before to
  `window_min` minutes after that minute an amber banner shows and Load / Chat / Compare /
  Pull ask for confirmation. Stored in `data/schedules.json`.
- **Activity tab**: last 100 panel actions (memory plus `data/activity.jsonl`).

### Fits-GPU estimate

weights size + 1.5 GiB (about 8k context) against total VRAM: green "fits" up to 90%,
amber "tight" up to 100%, red "spills to CPU" above that. It is an estimate only: a bigger
`num_ctx`, vision, or other loaded models change the real number. For marketplace tags the
size comes from the listing (decimal GB, converted).

## Safety notes

- Binds 127.0.0.1 only. Requests whose Host header is not `127.0.0.1:<port>` or
  `localhost:<port>` are rejected (DNS-rebinding guard).
- Every state-changing call (load, unload, delete, pull, cancel, presets, settings,
  schedules, chat) must be a POST with a JSON body and the header `X-Panel: 1`; a foreign
  Origin is rejected.
- The schedule guard is a confirmation prompt in this page only. It does not stop other
  apps, and it cannot stop a model being loaded by something else.
- Loading, chatting and comparing evict whatever is on the GPU (12 GB holds one 14B model
  comfortably). Deleting a model is permanent.
- Local only: no accounts, no API keys. The only outside traffic is the ollama.com page
  fetch for the Marketplace (User-Agent `ollama-panel/0.1`), cached 30 minutes in memory.

## Marketplace scraping caveat

Ollama has no public search API, so the Marketplace reads the HTML of
`https://ollama.com/search?q=...`, `https://ollama.com/library?sort=popular|newest` and `https://ollama.com/library/<name>/tags`.
The parser is regex based and written against the layout seen on 2026-12-16. If ollama.com
changes its markup the panel shows "could not parse" with a link to open the page in the
browser; the rest of the panel is unaffected. Fix the parsers `parse_search` and
`parse_tags` in `ollama_panel.py`. You can always type a model name on the Download tab.

## Files

- `ollama_panel.py` - server, Ollama and ollama.com clients, JSON API (`/api/panel/...`)
- `static/index.html` - the page (inline CSS and vanilla JS)
- `run_panel.bat` - launcher
- `data/` - local state (git-ignored): `presets.json`, `schedules.json`, `settings.json`,
  `activity.jsonl`
