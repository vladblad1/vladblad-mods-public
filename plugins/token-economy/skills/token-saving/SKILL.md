---
name: token-saving
description: "Save tokens during commands, browsing, polling, large reads and session changes."
---

# Save tokens

Follow the user's language, including progress.

- Continue through compaction. Switch sessions only for unrelated work or on request. Update the hook's note with language, goal, decisions verbatim, limits, progress and next step.
- Batch checks. Combine three or more related commands in a script or chain dependent ones with `&&`. Bound polling by deadline or attempts with exit.
- Prefer page text. For visuals, crop or use scale ≤ 0.5.
- Reuse unchanged reads. Search logs, then read matching ranges. Recheck externally edited files before writing.
- Consult `subagent-models` before delegation.
