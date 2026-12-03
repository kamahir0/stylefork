# StyleFork

**Try a new direction. Keep the style you started with.**

StyleFork is a local workspace for creating images with an AI coding agent, comparing the results, and saving an atmosphere as a new, reusable style.

[日本語](README.ja.md) · [Tutorial](docs/TUTORIAL.md) · [Architecture](docs/ARCHITECTURE.md) · [Releases](https://github.com/kamahir0/stylefork/releases)

![StyleFork style library with synthetic demo recipes](docs/images/stylefork-overview.jpg)

## How it works

1. **Choose a saved style.** Start a separate working session from it.
2. **Add this session's requirements.** Explore subjects, lighting, expressions and other changes with your agent.
3. **Review the images.** Current candidates and past references share short numbers in one viewer. Enlarge them, compare side by side, or use fullscreen with arrow keys and an automatically hiding filmstrip.
4. **Save a fork when you decide.** A new style retains its parent and recipe. The original style and other sessions stay unchanged.

Generation, praise and review ratings do not update saved styles. Scene requirements and one-off exclusions are recorded separately from the reusable recipe.

The human judges the appearance and decides when to save a new style. The agent operates the tools, prepares generation settings, organizes outputs and reads submitted feedback. The app does not run an AI agent or send chat messages by itself.

## Start locally

You need **Python 3.10+** and a desktop browser. The UI has no Python runtime dependencies, npm installation, cloud account or API key requirement.

Download a [release ZIP](https://github.com/kamahir0/stylefork/releases) and extract it into a shared tool directory, for example `D:\Tools\StyleFork`. Alternatively, clone the source:

```powershell
git clone https://github.com/kamahir0/stylefork.git D:\Tools\StyleFork
python D:\Tools\StyleFork\run.py --workspace D:\Projects\Illustration init
```

Open **the creation project** (`D:\Projects\Illustration`) in your coding agent. Ask it to read that project's AGENTS.md and `.agents/skills/stylefork-project/SKILL.md`. The kit's AGENTS.md is for kit development.

From the creation project:

```sh
python .agents/stylefork.py doctor
python .agents/stylefork.py serve
```

The UI is at **http://127.0.0.1:8767**. Launchers also require an explicit project path: `start.bat "D:\Projects\Illustration"` or `sh /path/to/StyleFork/start.sh /path/to/project`. They initialize the specified project and start its UI; there is no implicit kit-local workspace.

For generation, separately install and start ComfyUI with your own models and required custom nodes. Set its endpoint using `init --comfy-url <url>` and optionally record its location using `--comfy-home <path>`. Python, ComfyUI and models are not bundled; there is no all-in-one installer. A wheel installation can use `stylefork --workspace <project> init`; the same self-contained project skill is included.

Register a style in the UI, then choose **この絵柄で新しく始める**. The current UI is in Japanese; the CLI and these docs also support English-speaking agents. The [tutorial](docs/TUTORIAL.md) explains each step.

## Image generation

The included generator connects to an existing **ComfyUI** server. Supply your own checkpoints and LoRAs. The built-in recipe assembler currently targets standard **SD/SDXL-style checkpoint + CLIP + KSampler workflows**, with optional model upscale and detector/detailer nodes. Required custom nodes must already be installed in ComfyUI.

Arbitrary architectures and arbitrary uploaded workflow graphs are not universally supported. Your agent can prepare generation outside the built-in adapter and register images with their workflow, but it must record the actual settings. The viewer works without ComfyUI.

Project instructions (`AGENTS.md`) and `.agents/skills/stylefork-project/SKILL.md` are created as standard templates on first initialization and preserved on subsequent `init` runs, so each project can customize its own agent rules, extra skills, or optional local `.stylefork/hooks/on_review_submit.py` hook.

## Data stays separate

```text
my-art/
  AGENTS.md       # project-bound instructions
  .agents/        # launcher and project skill
  output/         # images only, grouped by concept/turn
  styles/         # immutable reusable style records
  .stylefork/     # hidden settings, workflows, sessions, reviews and history
```

The shared kit and ComfyUI can live outside every creation project. Each project stores `kit_home`, optional `comfy_home`, and `comfy_url` in its hidden configuration. To launch the kit from a project, use `python .agents/stylefork.py serve`. Workflows stay under `.stylefork/workflows/` rather than beside the visible images.

Use a single turn folder for all batches generated in one exchange. Existing research workspaces with `.research/state.json` can be imported and reviewed without publishing their contents. See [migration](docs/MIGRATION.md).

## Development

```sh
python -m unittest discover -s tests
python scripts/release.py
```

The release script uses an explicit source allowlist and excludes user workspaces, images, models, credentials and generated outputs. See [releasing](docs/RELEASING.md) before publishing.

This is an initial release. Recipe provenance improves reproducibility but does not guarantee identical pixels across hardware or changed model files. Exact existing images are preserved as snapshots.

Inspired by the human/agent collaboration approach of [Charakuru](https://github.com/nanocle/Charakuru). This is an independent project; no Charakuru code or assets are included.

## Portable reviews (phone or another PC)

From the creation project's root:

```console
python .agents/stylefork.py review export --id <review-id> --out <new-file.html>
python .agents/stylefork.py review import-feedback --file <feedback.json>
```

Keep the HTML outside source control: it contains the actual review images and the
draft. Open the file in a browser with scripts enabled. It uses the same review
screen as the local app: wide windows compare side by side, while narrow windows
toggle A/B at the same zoom and position. Use **評価を確定** to prepare a handoff,
then copy the text or save the feedback JSON. Import it on the original PC to
submit it; the HTML never sends data back by itself. If the review changed since
export, export a fresh copy before importing.

Export never resizes or modifies originals. With optional Pillow available,
eligible RGB PNGs are encoded at the same dimensions in JPEG quality 95 (4:4:4)
only when at least 10% smaller and within conservative pixel-difference bounds.
Those checks do not guarantee perceptual equivalence. Use `--image-mode original`
for pixel-critical work or exact source bytes. Without Pillow the original
formats are used.

## License

[MIT](LICENSE). Models, LoRAs, generated images and external services have their own applicable terms and are not included in the kit.
