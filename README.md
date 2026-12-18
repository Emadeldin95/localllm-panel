# LocalLLM Panel

**A local web control panel for [Ollama](https://ollama.com).** Manage your models, watch the GPU,
browse and download from the Ollama library, build per-app presets, test models side by side, and
stay out of the way of other apps that use the GPU on a schedule.

![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)
![No dependencies](https://img.shields.io/badge/dependencies-none-success)
![Local only](https://img.shields.io/badge/binds-127.0.0.1-informational)

- **One file, no installs.** Python standard library only: no pip, no CDN, no API keys.
- **Local only.** Listens on `127.0.0.1`, with DNS-rebinding and cross-site request guards.
- **Downloads that survive.** A saved queue, automatic retries and resume after a restart.

---

## Quick start

You need Python 3.12 or later and a running Ollama server (default `http://127.0.0.1:11434`).

```bash
python localllm_panel.py
```

The panel opens at <http://127.0.0.1:8788/>. On Windows you can also double-click `run_panel.bat`.

If Ollama isn't running, the page asks whether to start it, and the red banner keeps a
**Start Ollama** button. The panel starts it the way the Start menu does (the Ollama tray app on
Windows, otherwise `ollama serve`). Ollama runs separately from the panel, so it keeps running
after you close the panel. This only works when Ollama is on the same PC.

| Option | Default | What it does |
| --- | --- | --- |
| `--port N` | `8788` | Port the panel listens on |
| `--ollama URL` | `http://127.0.0.1:11434` | Ollama server to manage |
| `--no-browser` | off | Don't open a browser tab on start |
| `--models-dir DIR` | `OLLAMA_MODELS` or `~/.ollama/models` | Ollama models folder |
| `--data-dir DIR` | `./data` | Where the panel keeps its own state |

---

## What's inside

The **header** shows the Ollama version and whether it's reachable (with a red banner and Retry
when it's down), the models folder, GPU memory, use and temperature (from `nvidia-smi`), and the
disk space used by models and still free. Below it, **Running now** lists the loaded models with
their size, the share on GPU versus CPU, the context length, a countdown to unload, and an Unload
button. Status refreshes every 3 seconds.

| Tab | What it's for |
| --- | --- |
| **Models** | Installed models with family, parameter count, quantization, size, context length, a *fits GPU* badge and a live **Loaded / Not loaded** status. One button loads or unloads a model, whichever applies. Also Re-pull, Details and Delete (type the name to confirm). |
| **Download** | A queue that runs one download at a time, with progress, speed, ETA and Cancel. Cancel never deletes anything: the downloaded part stays under **Leftovers** so you can resume or delete it. |
| **Marketplace** | The whole ollama.com library (about 280 models). Sort it and filter by text, capability, size range, installed or not, and *fits my GPU*. Click a model to see its tags and download one. |
| **Presets** | Make a derived model (`num_ctx`, `temperature`, `top_p`, `num_predict`, system prompt) so an app only has to call the preset name. |
| **Chat / Compare** | Stream an answer and see tokens/s, prompt tokens and load time. Compare runs model A, then model B, never at the same time. Nothing is stored. |
| **Usage notes** | Ready-to-copy snippets for any model or preset: curl, Python (`urllib` and `requests`) and the OpenAI-compatible `/v1` API. |
| **Schedules** | Apps that use the GPU at a set minute every hour (default: ATLAS at :05, ±10 min). Inside that window an amber banner appears, and loading, chatting or pulling asks you to confirm first. |
| **Activity** | The last 100 panel actions. |

Every table sorts when you click a column header: ascending, descending, then back to the
default order. Sorting compares real values such as sizes, dates and durations, and your choice
is remembered in the browser.

### The *fits GPU* estimate

The estimate is the model's weights plus 1.5 GiB (about 8k context), compared with your total VRAM:

| Badge | Meaning |
| --- | --- |
| 🟢 fits | up to 90% of VRAM |
| 🟡 tight | 90–100% of VRAM |
| 🔴 spills to CPU | over 100% of VRAM |

It is only an estimate: a bigger `num_ctx`, vision, or other loaded models change the real number.
The Marketplace has parameter counts rather than file sizes, so it estimates the size as
`params_billion × 0.6 + 1.5` GB (Q4 weights plus context).

---

## Download stability

A pull is an HTTP stream from the panel to Ollama, so Ollama stops the pull if the panel stops.
The panel handles that in four ways:

- **Saved queue.** Queued and running downloads are saved in `data/downloads.json`. When the panel
  starts again it queues them back, and Ollama continues from the part already on disk.
- **Retries.** A dropped connection, a stream that ends early, an unreachable Ollama or an Ollama
  download error is retried after 15, 30, 60, 120 and 240 s. A try that made progress resets the
  count. Errors a retry can't fix, such as an unknown model, a full disk or no permission, are not
  retried.
- **No idle sleep (Windows).** While a download is queued or running, the panel asks Windows not to
  sleep when idle. Closing the lid or choosing Sleep still stops it, and the saved queue resumes it
  next time.
- **`OLLAMA_NOPRUNE` warning.** Without this setting, Ollama deletes unfinished downloads and unused
  files every time it starts, so a download interrupted by an Ollama restart is lost. The Download
  tab warns you when it's off.

> [!TIP]
> To keep partial downloads across Ollama restarts, run `setx OLLAMA_NOPRUNE 1`, then quit Ollama
> from the tray icon and start it again. Leftover files then build up until you delete them under
> **Leftovers**.

<details>
<summary><b>Leftovers: what they are and how deletion is kept safe</b></summary>

The Leftovers list on the Download tab shows two kinds of files:

- **Partial downloads**: `blobs/sha256-<64 hex>-partial` and `-partial-<n>`, grouped per digest.
- **Orphan blobs**: complete `sha256-<64 hex>` files that no manifest under `manifests/` uses.

For each one the list shows the model name, short digest, kind, size and last change. The name
comes from the digests this panel saw in its own pulls (`data/pulls.json`). Anything else shows as
"unknown (not from this panel)". You can Resume a partial whose name is known, which queues a normal
pull that continues from it. You can also Delete one item, or Delete all leftovers, after a
confirmation that shows how much space you'll free.

Deletion is strict:

- Only regular files directly inside `blobs/` whose names match the patterns above are deleted.
  Symlinks and anything that resolves outside `blobs/` are refused.
- A blob used by any manifest is never deleted. Manifests are read again right before each orphan
  is removed, and an unreadable manifest turns orphan handling off.
- Deleting is refused while a download is active or queued, or if a partial file changed in the
  last 120 s, in case something else such as the `ollama` CLI is downloading.
- Each delete goes to the Activity log with the space freed.

The partial-file naming follows Ollama's `server/download.go` as recalled. It couldn't be checked
against the source offline, so if a future Ollama renames these files, update `PART_RE`.

</details>

---

## Security

- Listens on `127.0.0.1` only. Requests whose `Host` header isn't `127.0.0.1:<port>` or
  `localhost:<port>` are rejected, which blocks DNS rebinding.
- Every call that changes something must be a `POST` with a JSON body and the header `X-Panel: 1`.
  Requests from another origin are rejected.
- No accounts and no API keys. The only outside traffic is the Marketplace reading ollama.com
  pages (User-Agent `localllm-panel/0.1`, cached for 30 minutes).

> [!WARNING]
> Loading, chatting and comparing push out whatever is already on the GPU, and deleting a model is
> permanent. The schedule guard is only a confirmation in this page: it doesn't stop other apps,
> and it can't stop something else from loading a model.

---

## Marketplace scraping

Ollama has no public search API, so the Marketplace reads the HTML of `ollama.com/search?q=…`,
`ollama.com/library?sort=popular|newest` and `ollama.com/library/<name>/tags`. The parsers use
regular expressions written against the site as it looked on 2026-12-16. If ollama.com changes its
layout, the Marketplace shows "could not parse" with a link to the page, and the rest of the panel
keeps working. To fix it, update `parse_search` and `parse_tags` in `localllm_panel.py`. You can
always type a model name directly on the Download tab.

---

## Project layout

```text
localllm_panel.py   Server, Ollama and ollama.com clients, JSON API under /api/panel/...
static/index.html   The page (inline CSS and vanilla JS)
run_panel.bat       Windows launcher
data/               Local state, git-ignored:
  presets.json        presets made in the panel
  schedules.json      app GPU schedules
  settings.json       panel settings (default keep_alive)
  activity.jsonl      action log
  pulls.json          digests seen per pulled model, for naming leftovers
  downloads.json      queued and running downloads, restored on start
```

---

## Disclaimer

LocalLLM Panel is an independent project. It is not affiliated with, endorsed by or sponsored by
Ollama. "Ollama" is used here only to say which software this panel works with.
