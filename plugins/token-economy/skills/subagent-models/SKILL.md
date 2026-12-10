---
name: subagent-models
description: "Choose models for delegation, bulk work, claude -p and cost tradeoffs."
---

# Choose a model

Use the user's language. Keep planning, diagnosis, strategy, synthesis and communication with the session model. When authorized, specify the Agent or Workflow model explicitly.

- Script counting, search, numeric and link checks across authorized data.
- Use Sonnet for source checks and structured extraction. For 10+ items, define fields on two examples first, then batch.
- Use Haiku for sorting, classification, summaries, reconciliation and renaming.
- Verify with a pass/fail script or the session model. Batch reads and writes. Synthesize once.

For isolated subscription tasks, `claude -p --safe-mode` skips shared instructions, skills, hooks and integrations. Supply role, inputs, format, language and constraints. Disable unused tools with `--tools ""`. Avoid `--bare` (API key required).
