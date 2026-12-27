<div align="center">

# LocalLLM Panel

**A friendly control panel for running AI models on your own computer with [Ollama](https://ollama.com).**

Browse and download models, see what fits your GPU, load and unload with one click,
and test models side by side, all from your browser. Everything stays on your machine.

![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)
![No dependencies](https://img.shields.io/badge/dependencies-none-success)
![Runs locally](https://img.shields.io/badge/runs-locally-informational)
![Status: beta](https://img.shields.io/badge/status-beta-orange)

![The Marketplace: browse the Ollama library and check which versions fit your GPU](docs/screenshots/marketplace.png)

</div>

## Why use it?

Ollama is great at running models but works mostly from the command line. LocalLLM Panel puts a
clear, visual layer on top:

- 🛒 **Find models without guessing.** Browse the whole Ollama library (about 280 models), start from
  *Everyday chat*, *Coding* or *Vision*, and see right away which versions fit your graphics card.
- ⚡ **Load and unload in one click.** Each installed model shows whether it's loaded, and one
  button does the right thing.
- 📥 **Downloads that don't give up.** A queue that retries dropped connections, survives restarts
  and keeps your PC from sleeping mid-download.
- 📊 **See your GPU at a glance.** Memory, use and temperature in the header, plus how much of each
  loaded model runs on the GPU versus the CPU.
- 💬 **Try models side by side.** Chat with a model and see its speed in tokens per second, or
  compare two models on the same prompt.
- 🧰 **Set up Ollama for you.** If Ollama isn't running, the panel offers to start it. On Windows it
  can also download and open the official installer.
- 🔒 **Private by design.** It only listens on your own computer. No accounts, no API keys, no
  installs beyond Python.

## Screenshots

| Your installed models | Downloads with history |
| --- | --- |
| ![Installed models with GPU-fit badges, load status and one-click Load/Unload](docs/screenshots/models.png) | ![Download queue showing completed, failed and cancelled downloads with Resume and Retry](docs/screenshots/downloads.png) |

**Guided Ollama setup:** if Ollama is missing or stopped, the panel helps you install, start or connect it.

![Set up Ollama panel with Install, Edit connection and Copy diagnostics](docs/screenshots/setup.png)

## Get started

1. **Install [Python 3.12 or later](https://www.python.org/downloads/)** if you don't have it.
2. **Download this project:** click **Code → Download ZIP** above and extract it, or run
   `git clone https://github.com/Emadeldin95/localllm-panel.git`.
3. **Start the panel:** on Windows, double-click `run_panel.bat`. On any system you can run:

   ```bash
   python localllm_panel.py
   ```

The panel opens in your browser at <http://127.0.0.1:8788/>. It works even when Ollama isn't
installed or running yet: the page offers **Start Ollama**, or **Install Ollama** on Windows, and
links to the official guide for macOS and Linux.

<details>
<summary><b>Command-line options</b></summary>

| Option | Default | What it does |
| --- | --- | --- |
| `--port N` | `8788` | Port the panel listens on |
| `--ollama URL` | Saved address or `http://127.0.0.1:11434` | Ollama server to manage (overrides the saved address) |
| `--no-browser` | off | Don't open a browser tab on start |
| `--models-dir DIR` | `OLLAMA_MODELS` or `~/.ollama/models` | Ollama models folder |
| `--data-dir DIR` | `./data` | Where the panel keeps its own settings and history |

To use an Ollama server at another address, choose **Edit connection** in the page. The panel
checks the address works before saving it.

</details>

## A quick tour

| Tab | What you can do |
| --- | --- |
| **Models** | See installed models with their size, quantization, context length, a *fits GPU* badge and a live **Loaded / Not loaded** status. Load or unload with one button, plus Re-pull, Details and Delete. **Running now** shows each loaded model's GPU/CPU share and when it will unload. |
| **Marketplace** | Search, sort and filter the Ollama library by size, capability (tools, vision, thinking…) and *fits my GPU*. Pick a model to see every version with its size, context and GPU fit, then download it. |
| **Downloads** | Follow progress, speed and time left. Resume or retry from recent history, add a model by name, and clean up leftover partial files. |
| **Chat / Compare** | Send a prompt and watch the answer stream in, with tokens/s and load time. Compare mode runs model A, then model B, never both at once. Nothing is saved. |
| **Advanced** | **Presets** (save a model with your own context size, temperature and system prompt), **Usage notes** (copy-ready curl, Python and OpenAI-compatible code), **Schedules** (warn before using the GPU while another app needs it), and **Activity** (the last 100 actions). |

Every table sorts by clicking its column headers, and the panel refreshes its status every
3 seconds.

## Good to know

<details>
<summary><b>How the "fits GPU" estimate works</b></summary>

The panel adds about 1.5 GiB (roughly 8k of context) to the model's size and compares that with
your graphics card's total memory (VRAM):

| Badge | Meaning |
| --- | --- |
| 🟢 fits | uses up to 90% of VRAM |
| 🟡 tight | uses 90–100% of VRAM |
| 🔴 spills to CPU | needs more than your VRAM, so part runs on the slower CPU |

It's an estimate: a longer context, image input or other loaded models change the real number.
In the Marketplace, where only parameter counts are published, it estimates
`billions of parameters × 0.6 + 1.5` GiB. If GPU memory can't be read, the fit shows as unknown.

</details>

<details>
<summary><b>What keeps downloads safe</b></summary>

- **Saved queue and history.** Queued and running downloads are saved in `data/downloads.json` and
  picked up again when the panel restarts. Ollama continues from the part already on disk. The last
  20 finished, failed or cancelled downloads stay listed so you can reopen or retry them.
- **Automatic retries.** Dropped connections and similar errors are retried after 15, 30, 60, 120
  and 240 seconds. Problems a retry can't fix, such as an unknown model or a full disk, are not
  retried.
- **No sleep mid-download (Windows).** While a download runs, the panel asks Windows not to sleep
  when idle. Closing the lid or choosing Sleep still stops it, and the queue resumes next time.
- **`OLLAMA_NOPRUNE` warning.** Without this setting, Ollama deletes unfinished downloads each time
  it starts. The Downloads tab warns you when it's off.

> [!TIP]
> To keep partial downloads across Ollama restarts, run `setx OLLAMA_NOPRUNE 1`, then quit Ollama
> from the tray icon and start it again. Leftover files then build up until you delete them under
> **Leftovers and disk cleanup**.

</details>

<details>
<summary><b>Leftovers and how deletion stays safe</b></summary>

**Leftovers and disk cleanup** on the Downloads tab lists:

- **Partial downloads:** `blobs/sha256-<64 hex>-partial` and `-partial-<n>` files, grouped per download.
- **Orphan files:** complete `sha256-<64 hex>` files that no installed model uses.

Each shows the model name (when this panel downloaded it, from `data/pulls.json`), size and last
change. You can resume a partial download, delete one item, or delete all leftovers after a
confirmation that shows the space you'll free.

Deletion is strict:

- Only regular files directly inside `blobs/` with matching names are deleted. Symlinks and
  anything outside `blobs/` are refused.
- A file used by any installed model is never deleted. Model manifests are re-read right before
  each delete, and an unreadable manifest turns orphan cleanup off.
- Nothing is deleted while a download is active or queued, or if a partial file changed in the
  last 2 minutes, in case another tool is downloading.
- Every delete is written to the Activity log.

The partial-file naming follows Ollama's `server/download.go`. If a future Ollama renames these
files, update `PART_RE` in `localllm_panel.py`.

</details>

<details>
<summary><b>Security and privacy</b></summary>

- The panel listens on `127.0.0.1` only, and rejects requests with an unexpected `Host` header,
  which blocks DNS-rebinding attacks.
- Every action that changes something must be a `POST` with a JSON body and the header
  `X-Panel: 1`. Requests from other websites are rejected.
- No accounts, no API keys, no tracking. The only outside traffic is reading public ollama.com pages
  for the Marketplace (cached for 30 minutes), and the Ollama installer download if you ask for it.
  On Windows the installer's Ollama Inc. signature is checked before it opens.

> [!WARNING]
> Loading a model or chatting can push other models out of GPU memory, and deleting a model is
> permanent. Schedule warnings only ask for confirmation in this page. They can't stop other apps.

</details>

<details>
<summary><b>How the Marketplace gets its data</b></summary>

Ollama has no public search API, so the Marketplace reads the public HTML of Ollama's search,
library and model version pages, and caches results for 30 minutes. If a refresh fails, the last
results stay visible, marked as cached. If ollama.com changes its layout, the rest of the panel
keeps working, and you can still add a model by name under **Downloads**. The parsers to update are
`parse_search` and `parse_tags` in `localllm_panel.py`.

</details>

## For developers

```text
localllm_panel.py         Server, Ollama and ollama.com clients, JSON API under /api/panel/...
static/index.html         The whole interface (inline CSS and vanilla JavaScript)
run_panel.bat             Windows launcher
tests/                    Offline unit tests
scripts/build_release.py  Builds a versioned release ZIP under output/releases
data/                     Your local settings and history (not in git)
```

- **Run the tests:** `python -m unittest discover -s tests`
- **Build a release ZIP:** `python scripts/build_release.py`. The ZIP holds the panel and its docs,
  never your models, queue or settings.
- **Local data** in `data/`: `presets.json`, `schedules.json`, `settings.json`, `connection.json`
  (the saved Ollama address), `activity.jsonl`, `pulls.json` and `downloads.json`.

## Disclaimer

LocalLLM Panel is an independent project. It is not affiliated with, endorsed by or sponsored by
Ollama. "Ollama" is used here only to say which software this panel works with.
