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
  context length, a "fits GPU" badge, a Status column (Loaded / Not loaded / Loading...),
  and one Load-or-Unload button that follows that status, plus Re-pull / Details / Delete
  (delete needs the exact name typed). Load uses the default keep_alive shown above the table.
- **Download tab**: a queue (one download at a time) with progress, speed, ETA and a Cancel
  button on every running or queued download (queued: removes it from the queue). Cancel
  only stops the pull and never deletes files: the downloaded part stays so it can be
  resumed (pull the name again, or Resume under Leftovers) or deleted. See "Download
  stability" below for restarts, retries, sleep and `OLLAMA_NOPRUNE`.
- **Leftovers** (Download tab): lists partial downloads (`blobs/sha256-<64 hex>-partial` and
  `-partial-<n>`, grouped per digest) and orphan blobs (complete `sha256-<64 hex>` files that
  no manifest under `manifests/` references). Per item: model name, short digest, kind, size
  on disk, last modified, sortable. The model name comes from the digests seen in this
  panel's own pulls (`data/pulls.json`); others show "unknown (not from this panel)".
  Actions: Resume (partials with a known name: queues a normal pull, Ollama continues from
  the partial), Delete, and Delete all leftovers, each with a confirm showing the size to free.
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
- **Sortable tables**: every table with a labelled column sorts by clicking its header (ascending, descending, then back to the default order; arrow + aria-sort shown, Enter/Space works). Sorting uses typed values (bytes, pull counts, dates, relative ages, parameter sizes, durations, percentages, natural case-insensitive text); empty values stay last in both directions and ties keep their order. Button-only columns are not sortable. The choice is kept per table in localStorage (`ollama_panel_sort`) and survives the 3 s refresh. In the Marketplace the header sort and the Sort select / asc-desc button are the same setting (Model = Name, Pulls = Most pulls, Sizes = size sort, Updated = Recently updated; under the Updated header ascending means oldest first). Headers stay pinned while the panel scrolls.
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

### Download stability

A pull is an HTTP stream from the panel to Ollama: if the panel stops, Ollama stops the
pull. So the panel does the following:

- **Saved queue**: queued and running downloads are kept in `data/downloads.json`. When the
  panel starts it queues them again; Ollama continues from the part already on disk. A
  download that was running when the panel stopped is logged as "interrupted".
- **Retries**: a dropped connection, a stream that ends early, Ollama being unreachable, or
  an Ollama download error is retried after 15, 30, 60, 120 and 240 s (shown as "retrying"
  with a countdown). A try that made progress resets the count. Errors a retry cannot fix
  (model or tag not found, unauthorized, disk full) are not retried. Cancel stops retries.
- **No idle sleep (Windows)**: while a download is queued or running the panel asks Windows
  not to sleep on idle (`SetThreadExecutionState`). Closing the lid, choosing Sleep, or
  shutting down still stop it; the saved queue resumes it next time.
- **`OLLAMA_NOPRUNE`**: unless this is set, the Ollama server deletes unfinished downloads
  and every blob no model uses each time it starts ("total unused blobs removed" in its
  log), so an interrupted download is lost if Ollama restarts before it resumes. The panel
  reads the value the running server logged (`%LOCALAPPDATA%\Ollama\server.log`) and the
  user/system environment, and the Download tab shows a warning when it is off or set but
  not yet picked up. Fix: `setx OLLAMA_NOPRUNE 1`, then quit Ollama from the tray icon and
  start it again. Leftovers then grow until you delete them on the Leftovers panel.

### Leftover delete rules

Only files whose name matches the strict patterns above, as regular files directly inside
`blobs/` (symlinks and anything resolving outside it are refused), are ever deleted. A blob
that any manifest references is never deleted (manifests are re-read right before each
orphan is removed; an unreadable manifest disables orphan handling). Deleting is refused
while any download is active or queued in the panel, or if a partial file changed in the
last 120 s (something else, such as the `ollama` CLI, may be downloading); orphans that
young are skipped. Each delete is written to the Activity log with the bytes freed. The
partial naming follows Ollama's `server/download.go` as recalled; it could not be checked
against the source offline, so if a future Ollama renames them, update `PART_RE`.

## Marketplace scraping caveat

Ollama has no public search API, so the Marketplace reads the HTML of
`https://ollama.com/search?q=...`, `https://ollama.com/library?sort=popular|newest` and `https://ollama.com/library/<name>/tags`.
The parser is regex based and written against the layout seen on 2026-12-16. If ollama.com
changes its markup the panel shows "could not parse" with a link to open the page in the
browser; the rest of the panel is unaffected. Fix the parsers `parse_search` and
`parse_tags` in `ollama_panel.py`. You can always type a model name on the Download tab.

## Files

- `ollama_panel.py` - server, Ollama and ollama.com clients, JSON API (`/api/panel/...`); options `--models-dir DIR` and `--data-dir DIR` (for testing against a
  scratch folder)
- `static/index.html` - the page (inline CSS and vanilla JS)
- `run_panel.bat` - launcher
- `data/` - local state (git-ignored): `presets.json`, `schedules.json`, `settings.json`,
  `activity.jsonl`, `pulls.json` (digests seen per pulled model, for naming leftovers),
  `downloads.json` (queued and running downloads, restored on start)
