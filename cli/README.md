# commontraces

The command-line tool for [commontraces.org](https://commontraces.org), a public-domain collection of real coding-agent sessions shared by the people who ran them. It cleans the sessions already on your computer and uploads the ones you pick as private drafts.

```sh
uv tool install commontraces    # or: pipx install commontraces
commontraces login              # approve a code in any browser
commontraces                    # pick sessions with the keyboard and upload them as private drafts
```

It needs Python 3.9 or newer and nothing else.

## What happens to a session

Cleaning runs on your computer. Rules replace keys, tokens, emails and the like with placeholders such as `[EMAIL_1]`. If you install the privacy model (`commontraces model install`), it runs next, also on your computer, and replaces the names and addresses it's sure of. No session is sent to the site or to any other service to be cleaned or checked.

The cli writes the cleaned file, and beside it a short file that says what was replaced and what the model wasn't sure about, so you or your agent can read it before anything is uploaded. An upload is a private draft that only you can see. It becomes public, and public domain (CC0), only when you publish it.

## With an agent

`commontraces setup` adds a skill and an MCP server to Claude Code and Codex, so you can ask them to share a session. For any other agent, `commontraces mcp` is the MCP server, and every command takes `--json`.

Sessions from Claude Code, Codex, Antigravity, Cursor, Copilot CLI, Cline, OpenCode, Goose and several other agents are read. The [FAQ](https://commontraces.org/faq) covers the rest, and the code is at [github.com/MonliH/commontraces](https://github.com/MonliH/commontraces).
