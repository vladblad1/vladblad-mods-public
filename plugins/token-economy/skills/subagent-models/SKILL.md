---
name: subagent-models
description: "Choose models before delegating, processing files in bulk or running claude -p. Use for Sonnet, Haiku, Opus or cost tradeoffs."
---

# Choose a model

Keep the user's reply language. Use the session model for planning, diagnosis, strategy, final synthesis and user or team communication.

When delegation is allowed, set `model` explicitly in Agent and Workflow to avoid inheriting the session model.

- Use a script for counting, search, numeric checks and link checks. Run local checks over the entire dataset when authorized.
- Use `sonnet` for source checks and structured extraction across similar files. For ten or more, delegate in batches. First define missing fields with the session model on two or three examples.
- Use `haiku` for sorting, classification, summaries, reconciliation and renaming.
- Verify cheaper models' results with a pass/fail script. If unavailable, use the session model. Read and write in batches. Synthesize once at the end.

For a self-contained subscription task, use `claude -p --safe-mode` to skip shared instructions, skills, hooks and integrations. Include role, inputs, output format, language and all required constraints. Disable unneeded tools with `--tools ""`. Avoid `--bare` because it requires an API key.
