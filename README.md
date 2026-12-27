# LocalLLM Panel

**A local web control panel for [Ollama](https://ollama.com).** Manage your models, watch the GPU,
browse and download from the Ollama library, build per-app presets, test models side by side, and
stay out of the way of other apps that use the GPU on a schedule.

![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)
![No dependencies](https://img.shields.io/badge/dependencies-none-success)
![Local only](https://img.shields.io/badge/binds-127.0.0.1-informational)

- **No extra packages.** The panel uses the Python standard library and serves its interface locally.
- **Local only.** Listens on `127.0.0.1`, with DNS-rebinding and cross-site request guards.
- **Downloads that survive.** A saved queue, automatic retries and resume after a restart.

---

## Quick start

You need Python 3.12 or later. The panel opens even when Ollama is missing or stopped.

```bash
python localllm_panel.py
```

The panel opens at <http://127.0.0.1:8788/>. On Windows you can also double-click `run_panel.bat`.

The panel checks for Ollama at `http://127.0.0.1:11434` by default. If it detects an installed copy
on this PC, use **Start Ollama**. On Windows, **Install Ollama** asks for confirmation, downloads the
official Windows installer, verifies the Ollama Inc. signature and opens the installer for you to
finish setup. The installer alone is about 2 GB. On macOS and Linux, use the official installation
guide. The panel rechecks the connection periodically and keeps your selected Marketplace model so
you can return to it after setup. You choose when to start a model download.

For an existing server at a different address, use **Edit connection**. The panel verifies the
endpoint before saving it for future launches. To report a setup problem, use **Copy diagnostics**.

| Option | Default | What it does |
| --- | --- | --- |
| `--port N` | `8788` | Port the panel listens on |
| `--ollama URL` | Saved address or `http://127.0.0.1:11434` | Ollama server to manage, overriding the saved address on launch |
| `--no-browser` | off | Don't open a browser tab on start |
| `--models-dir DIR` | `OLLAMA_MODELS` or `~/.ollama/models` | Ollama models folder |
| `--data-dir DIR` | `./data` | Where the panel keeps its own state |

---

## What's inside

The **header** shows the Ollama connection, version, GPU memory, use and temperature (from
`nvidia-smi`), and model storage. Expand **Connection details** to find the model directory.
Under **Models**, **Running now** lists the loaded models with
their size, the share on GPU versus CPU, the context length, a countdown to unload, and an Unload
button. Status refreshes every 3 seconds.

| Tab | What it's for |
| --- | --- |
| **Models** | Installed models with family, parameter count, quantization, size, context length, a *fits GPU* badge and a live **Loaded / Not loaded** status. One button loads or unloads a model, whichever applies. Also Re-pull, Details and Delete (type the name to confirm). |
| **Downloads** | Follow active pulls and retry delays, resume or retry from recent history across restarts, and open a completed model. Enter a model and tag directly or manage partial files under **Leftovers and disk cleanup**. |
| **Marketplace** | Start with Everyday chat, Coding or Vision, or search and refine the Ollama library. Compare published sizes and estimated GPU fit alongside free disk space. Cloud versions link to Ollama for details. |
| **Presets** | Make a derived model (`num_ctx`, `temperature`, `top_p`, `num_predict`, system prompt) so an app only has to call the preset name. |
| **Chat / Compare** | Stream an answer and see tokens/s, prompt tokens and load time. Compare runs model A, then model B, never at the same time. Nothing is stored. |
| **Usage notes** | Ready-to-copy snippets for any model or preset: curl, Python (`urllib` and `requests`) and the OpenAI-compatible `/v1` API. |
| **Schedules** | Start with an empty list and add recurring GPU windows for apps on your device. During a window, you can dismiss its banner. Loading, chatting, and pulling still ask you to confirm first. |
| **Activity** | The last 100 panel actions. |

Schedules are saved in `data/schedules.json` in the panel's local data directory. Use `--data-dir`
to choose a different directory on the running machine. Release archives exclude this file.
Dismiss alerts with their **×** button. A polling refresh keeps the current alert dismissed.
Use **Show Ollama setup** in the header to reopen the connection panel.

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
The Marketplace filters model families using their published parameter counts and a rough estimate
of `params_billion × 0.6 + 1.5` GiB for Q4 weights plus context. Version badges compare the upper end
of a published size range with total VRAM and flag when the model may need memory currently in use.
If GPU memory is unavailable, the panel shows an unknown fit.

---

## Download stability

A pull is an HTTP stream from the panel to Ollama, so Ollama stops the pull if the panel stops.
The panel handles that in four ways:

- **Saved queue and history.** Queued and running downloads are saved in `data/downloads.json`. When
  the panel starts again it queues them back, and Ollama continues from the part already on disk.
  Up to 20 recent completed, failed or cancelled downloads remain visible for reopening or retrying.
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

The Marketplace reads the public HTML for Ollama's search, library and model version pages. It
caches successful results for 30 minutes in the running panel. If a refresh fails, the last
available results are labelled as cached and the next request can retry. On a cold start without
results, the interface shows the error and links to Ollama. You can still enter a model and tag
directly under **Downloads**. If an Ollama layout change breaks parsing, see `parse_search` and
`parse_tags` in `localllm_panel.py`.

Run the offline catalog and queue regression tests with `python -m unittest discover -s tests`.

## Build a beta archive

From a source checkout, run `python scripts/build_release.py` to create a versioned ZIP under `output/releases`. On Windows,
extract the archive and run `run_panel.bat` with Python 3.12 or later installed. The archive contains
the panel and its documentation. Local model files, queues, and settings are excluded.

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
  connection.json     Ollama address saved through Edit connection
  activity.jsonl      action log
  pulls.json          digests seen per pulled model, for naming leftovers
  downloads.json      current queue and recent download history
```

---

## Disclaimer

LocalLLM Panel is an independent project. It is not affiliated with, endorsed by or sponsored by
Ollama. "Ollama" is used here only to say which software this panel works with.
