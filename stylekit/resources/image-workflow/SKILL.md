---
name: stylefork-project
description: Create and review images in StyleFork using immutable saved styles, isolated working sessions, turn folders, and explicit style forks. Use for this kit's image creation and style-saving requests, not unrelated image editing or real-world art advice.
---

# Image workflow

Use `python .agents/stylefork.py <command...>` from this creation project. The helper selects this project and locates the shared kit through `.stylefork/config.json`. First run `doctor`, then inspect `style list` and the explicit session associated with this chat. Use command `--help` for arguments. The shared kit's AGENTS.md is for development and is not required for image creation.

Keep images in `output/<concept>/<turn>/`, saved styles in `styles/`, and settings, sessions, turns, runs, workflows and reviews under `.stylefork/`. A fresh project requires no legacy history, media index, path aliases or migration records. Never use global active-session state.

## Choose a base and isolate work

Use the saved style the user selected. If none is clear, inspect the UI's session or ask for a style preference. Start a separate session for a new chat. Never copy a previous chat's most recent working recipe, prompt, negative prompt, global active research track or tool hints into a fresh session by default.

Keep subject, scene, costume, props and one-off exclusions in `requirements` / `negative_extra`. Translate the user's brief into model-appropriate prompt tokens when needed. Put only intentional changes to line, paint, palette, atmosphere and technical recipe settings into this session's `adjustments`. `session update --patch <file>` requires the current revision. It rebuilds the working recipe from the pinned base.

## Generate and show

Create one `turn --session <id> --title <short_title> --theme <concept>` per image-generating exchange. Reuse that turn ID for all batches in the exchange. `generate --session <id> --turn <id>` invokes the configured ComfyUI server only when explicitly called and automatically releases ComfyUI prompt history and intermediate VRAM/RAM cache after each run (`free` can also be run manually). Ensure the model and required nodes exist; do not silently switch models or strip unsupported settings.

If using another generator or an external workflow, record the actual image and workflow with `record`, and keep the session recipe aligned with the settings actually used. Treat incomplete external provenance as incomplete, rather than claiming exact reproduction. Model files and reference art are not kit assets.

Create a numbered review with `review create --lan --turn <id> --reference <past_run_or_experiment_ids...>`, using `--labels` (JSON file path, inline JSON, or positional label strings) for short human-readable names. Include the references needed for the comparison. `review create` also unloads ComfyUI models/cache so the PC stays responsive during review. Present the returned `markdown_link` for the host PC and `lan_markdown_link` when available for a phone or tablet on the same trusted Wi-Fi. Keep the links clickable and the LAN link within the current chat. For a PC-only review, omit `--lan`.

Start the returned `wait_command` in the background before sharing the links. Then finish the generation turn so the app can send its normal completion notification. A LAN link is active while the waiter serves its review.

- In Codex Desktop, `wait_command` includes `--notify-codex` when created from a Codex chat. Launch it from that same chat so it inherits `CODEX_THREAD_ID`. Let the shell call return with the process still running and finish the turn. On submission, `codex queue` sends the follow-up to that chat. A successful queue operation records delivery to the queue, and the desktop app can pick it up even when the CLI prints a direct-resume warning.
- In Antigravity, use `--notify-conversation <conversation_id>` when a Conversation ID is available and start the waiter with `WaitMsBeforeAsync: 500`, `IsDaemon: true`. On submission, the waiter wakes that conversation through `agentapi send-message`. With neither integration available, run the waiter in the background and use the review receipt to continue manually.

For reviews away from the same Wi-Fi, run `review export --id <id> --output <path.html>`. The file contains the images and reviewer, so provide it as a downloadable artifact where supported or via a file transfer channel the user has authorized. A host-local path identifies the file on the PC. In a browser that runs local HTML with JavaScript, the user can open the file, choose **評価を確定してコピー**, and paste the request into the same Codex chat. When they do, save the embedded feedback JSON temporarily and run `review import --id <id> --input <json-file>` before analyzing. If the revision has changed, show the conflicting feedback and keep both copies until the user resolves the difference.

## Read feedback and fork only on request

When `review wait --id <id>` finishes or the user reports finishing, inspect the submitted feedback (`review show --id <id> --feedback`). A null result means there is no submitted feedback yet; do not treat a draft as a final judgment. Keep the review ID scoped to the chat. General ratings are not permission to save or modify a style.

By default, after reading submitted review feedback, do NOT automatically start generating the next batch (`generate`). Instead, analyze the ratings and notes, summarize your findings and proposed adjustments or fork plan, and wait for the user's instructions. However, if the user explicitly requests generating the next images (in the review's `overall_note`, an item `note`, or their chat message), immediately apply the session adjustments and start the next generation without waiting for an extra confirmation turn.

When the user explicitly asks to save an atmosphere/style, select the relevant session or run. Explain which reusable changes are being saved and which requirements remain specific to the image. Use `session fork` with a new style ID, name and the user's actual request as `--save-intent`. For a particular image, include `--run <run_id>` so later adjustments cannot replace its source recipe.

Never edit saved style JSON, overwrite a style ID, recompute a hash to hide edits, or change another session's base. Saving a fork does not automatically select it elsewhere. A positive review, a favorite image or a successful generation alone does not create a fork.

## Project customization

`init` creates a standard project `AGENTS.md` and this skill if they do not exist, and preserves them on subsequent runs. Projects may customize `AGENTS.md`, add project-specific skills or scripts under `.agents/`, or place an optional local hook at `.stylefork/hooks/on_review_submit.py` (invoked with JSON on stdin when a review submission is saved) while keeping saved styles immutable and session work isolated.
