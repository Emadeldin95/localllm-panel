"""Build a Windows-ready zip without including local models or panel state."""

import argparse
import pathlib
import re
import zipfile


ROOT = pathlib.Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=pathlib.Path, default=ROOT / "output" / "releases")
    parser.add_argument("--preview", action="store_true", help="Build a local preview even if a license is pending")
    args = parser.parse_args()

    source = (ROOT / "localllm_panel.py").read_text(encoding="utf-8")
    version = re.search(r'^VERSION = "([0-9]+\.[0-9]+\.[0-9]+)"$', source, re.M)
    if not version:
        parser.error("The panel version must be in major.minor.patch format.")

    files = ["localllm_panel.py", "static/index.html", "run_panel.bat", "README.md"]
    if (ROOT / "LICENSE").is_file():
        files.append("LICENSE")
    elif not args.preview:
        parser.error("A LICENSE file is required for a public release. Use --preview for local verification.")

    label = "-preview" if args.preview else ""
    name = f"LocalLLM-Panel-{version[1]}{label}"
    args.output.mkdir(parents=True, exist_ok=True)
    archive = args.output / f"{name}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as artifact:
        for filename in files:
            artifact.write(ROOT / filename, f"{name}/{filename}")
    print(archive.resolve())


if __name__ == "__main__":
    main()
