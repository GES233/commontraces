# commontraces

Find your coding-agent sessions, scrub them on your own machine, and share them on [commontraces](https://commontraces.org), a public-domain dataset of agent traces.

```sh
curl -fsSL https://commontraces.org/install.sh | sh     # or: irm https://commontraces.org/install.ps1 | iex
commontraces login                                      # approve a code in any browser; works over ssh
commontraces                                            # pick sessions, see their privacy check, upload drafts
```

Scripts and agents: `commontraces list --json`, `commontraces upload 3 --yes --title "..." --json`, or `commontraces mcp` for the MCP server. `commontraces setup` adds the skill and MCP server to Claude Code and Codex.

Uploads convert the session to [Hugging Face's trace format](https://huggingface.co/docs/hub/en/session-traces-format), drop metadata like your working directory, and replace keys, tokens, emails, phone numbers and your username with placeholders like `[EMAIL_1]`. Add `--model` to also look for names and addresses with [openai/privacy-filter](https://huggingface.co/openai/privacy-filter) (`pip install "commontraces[model]"`). A privacy check rates each session low, medium or high for company and personal information, and `include` / `exclude` limit which folders' sessions are shared. An upload is only a private draft until you publish it.

Your login is saved in `~/.config/commontraces/config.json` (`%APPDATA%\\commontraces` on Windows), readable only by you. `COMMONTRACES_TOKEN` and `COMMONTRACES_SITE` override it.
