# Health Guardian

**[По-русски](README.ru.md)** · [Install](#install) · [Changes](CHANGELOG.md) · [Personal use](LICENSE)

**Claude Code or Codex · 0.1.1** · One client with model access is enough.

Organize checkups, review lab reports, assess inherited risk and follow a health issue until the agreed outcome. Ask a single question or keep a private journal on your computer.

**Fictional request** — “I completed a test yesterday. Two questions depend on the pending report. Should I book again?”

The assistant records one completed test and two pending questions. When the report arrives, it checks both questions against that report without duplicating the appointment.

## Install

Copy one request into the client you use. A ZIP cannot track updates. If you installed a local edition, see [migration](#move-from-a-local-copy) first.

### Codex

```text
Install Health Guardian in Codex using the GitHub marketplace vladblad1/vladblad-mods-public on the default branch without a pinned revision. If the marketplace is already connected, compare its origin with the requested source. If different, stop and show both. Otherwise refresh it. Add only health-guardian@vladblad-mods-public. Preserve other settings. Verify the Git source, loaded version and seven skills. Do not access personal files.
```

Codex builds supporting automatic Git marketplace updates check on startup. Restart Codex and open a fresh chat.

### Claude Code

Auto-update applies to every installed plugin from this marketplace. If you agree, send this request.

```text
Install Health Guardian in Claude Code from the GitHub marketplace vladblad1/vladblad-mods-public on the default branch without pinning a version. If already connected, compare its origin with the requested source. If different, stop and show both. Otherwise refresh it. Install only health-guardian@vladblad-mods-public. Enable and verify auto-update for this marketplace. Preserve all other settings. Check the loaded version and seven skills. Do not access personal files.
```

Open `/plugin` → **Marketplaces** → **vladblad-mods-public**. Turn on **Auto-update** once if needed. Claude Code [starts checking within ten minutes](https://code.claude.com/docs/en/plugins/loading#when-auto-update-runs) of the first message in an interactive session. Open a new chat or use `/reload-plugins` after the download.

<details>
<summary>Manual installation commands</summary>

Skip these if already installed. Skip the first command for a connected GitHub marketplace.

In a terminal for Codex

```sh
codex plugin marketplace add vladblad1/vladblad-mods-public
codex plugin add health-guardian@vladblad-mods-public
```

In a Claude Code chat, one command at a time

```text
/plugin marketplace add vladblad1/vladblad-mods-public
/plugin install health-guardian@vladblad-mods-public
```

Enable Auto-update in Claude Code as described above.

</details>

## First conversation

1. Ask “Health Guardian, which version and seven skills are loaded?” Try the fictional example above.
2. Ask “Build a checkup plan. Start with age, country, family history and prior results.”
3. To track an ongoing issue, ask for a baseline, goal, next step and criterion for completion.

The assistant distinguishes plans from actual medication use, looks up articles in PubMed and compares studies. It can make mistakes and cannot issue prescriptions or call emergency services.

For recurring reviews choose a private scheduler, time, timezone and destination in your client. Ask it to verify the schedule. Weekly reviews cover changes and the next 14 days. A full review runs once a month within that schedule. Without one, reviews are on demand.

## Data and cost

Every person starts with an empty history. Local records and lab reconciliation require Python 3.9+ with SQLite. Choose a private folder on an encrypted disk outside repositories, cloud sync and the plugin. The SQLite journal has no built-in encryption. Save the folder path and profile ID in private notes. The ID helps catch mix-ups. It is not a password. Keep separate folders and private chats for different people.

The model provider receives material you choose to share. Check retention settings. Keep medical data out of GitHub issues. A second reader needs authorized access to the original. Without independent verification results stay provisional. Matching errors can still go undetected. Literature searches require a network connection. Lookups and independent readings may incur additional usage. No subscription is included or cost savings measured.

## Move from a local copy

Back up your journal outside both installations. The directory edition `health-guardian@guardian-local` cannot follow GitHub. Install from GitHub as described above. Verify the new version, then disable the old copy in Claude Code or run `codex plugin remove health-guardian@guardian-local` for the old Codex copy. In a fresh chat confirm only one copy is active and the original journal is intact.

## If a version is stale

Compare the active version with the [changelog](CHANGELOG.md). Check connectivity and the unpinned Git source. In Claude Code update the marketplace and plugin in `/plugin`. In Codex run

```sh
codex plugin marketplace upgrade vladblad-mods-public
codex plugin add health-guardian@vladblad-mods-public
```

The optional PubMed and literature method review checks upstream sources separately. It never installs software. For recovery, disable the plugin, preserve the journal and temporarily use a previous trusted local version.

## Disable or remove

Cancel the linked schedule and revoke access to personal sources. Use `/plugin` to disable in Claude Code or run `/plugin uninstall health-guardian@vladblad-mods-public`. For Codex use `codex plugin remove health-guardian@vladblad-mods-public`. Private journals, backups and conversation history remain separate.
