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

## Review on another device

- **Same trusted Wi-Fi.** Create the review with `review create --lan --turn <turn-id>`, run the returned `wait_command`, and open the returned `lan_markdown_link` on the phone or tablet. The layout adapts to its screen. If automatic interface selection picks the wrong address, pass `--lan-host <private-ipv4>` to `review create`. The device needs access to the host's TCP port (8767 by default).
- **Away from that network.** Use **オフライン用 HTML を保存** in the review, or run `python .agents/stylefork.py review export --id <review-id> --output review.html`. Transfer the file to the other device and open it in a browser that runs local HTML with JavaScript. **評価を確定してコピー** prepares the request to paste into Codex. The agent imports the included feedback JSON with `review import --id <review-id> --input <file>`.

## Data stays separate

```text
my-art/
  AGENTS.md       # project-bound instructions
  .gitignore      # ignores images/caches/logs; keeps text & JSON trackable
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

This is an initial release. Recipe provenance improves reproducibility but does not guarantee identical pixels across hardware or changed model files. Recorded runs store SHA-256 digests alongside output image files.

Inspired by the human/agent collaboration approach of [Charakuru](https://github.com/nanocle/Charakuru). This is an independent project; no Charakuru code or assets are included.

## License

[MIT](LICENSE). Models, LoRAs, generated images and external services have their own applicable terms and are not included in the kit.
