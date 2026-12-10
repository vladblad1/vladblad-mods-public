---
name: token-saving
description: "Save tokens before command batches, browser work, polling, large reads or session changes. Use for context or quota concerns."
---

# Save tokens

Keep the user's reply language, including progress updates.

- Continue the same task in one session through compaction. Start another only for unrelated work or on request. Keep the session note at the path the hook provides. Record reply language, goal, decisions in the user's words, limits, progress and next step. Update decisions and next steps as they change.
- Batch status checks. Combine three or more related commands in a script or chain dependent commands with `&&`. Use one bounded background wait, e.g. `timeout 2h bash -c 'until [ -f result ]; do sleep 15; done'`. Without timeout, use a deadline or a counter with an exit.
- Try page text first (`read_page`, `find`, `get_page_text`). For visual details zoom into a region or take a screenshot at scale ≤ 0.5.
- Reuse unchanged reads. Search or read ranges of large files and logs with grep or tail. Recheck a file edited by a person before writing.
- For delegation or model choice use `subagent-models`.
