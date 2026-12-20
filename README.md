# commontraces

A public commons for coding-agent traces.

Share the full log of a Claude Code, Codex or Gemini CLI session, say where it went right or wrong, and it goes into a public-domain dataset that anyone can train on. Traces are scrubbed on your own machine before anything is sent, and they're never shown with your name.

```sh
curl -fsSL https://commontraces.org/install.sh | sh      # macOS, Linux
irm https://commontraces.org/install.ps1 | iex           # Windows PowerShell
commontraces login     # approve a code in any browser; works over ssh
commontraces           # pick sessions with the keyboard and upload them as private drafts
```

The installer uses [uv](https://docs.astral.sh/uv/) if you have it, and plain Python 3.9+ otherwise. With uv you can also run it without installing: `uvx --from https://commontraces.org/dl/commontraces-0.3.0-py3-none-any.whl commontraces`. You can also skip the cli and upload a file in the browser.

## Let your agent do it

Paste this into Claude Code, Codex or any other agent:

```text
Share my recent coding-agent sessions on https://commontraces.org, a public dataset of agent traces.

1. If the `commontraces` command is missing, install it: `curl -fsSL https://commontraces.org/install.sh | sh` (Windows PowerShell: `irm https://commontraces.org/install.ps1 | iex`).
2. Run `commontraces whoami --json`. If I'm not logged in, run `commontraces login --json`, show me the link and the code, and wait until I say I've approved it.
3. Run `commontraces list --privacy low --since 7d --json`. It lists my sessions from the last 7 days that the privacy check rates low.
4. For each one, run `commontraces prep <n> --json` with its number and read the cleaned file it writes. Replace anything private the rules missed (people's names, company or customer names, internal hostnames, private repo names) with placeholders like [NAME_1]. Skip a session that is mostly about something private.
5. Upload each cleaned file as a private draft: `commontraces upload <file> --yes --json --title "<what I asked for>" --notes "<did it work, and where it went wrong>"`.
6. Don't publish anything. Give me the draft links, and tell me what you replaced or skipped.
```

It saves private drafts for you to read and publishes nothing. Change `7d` to go further back, or drop `--privacy low` to take every session.

`commontraces setup` gives Claude Code and Codex the same steps as a skill, plus an MCP server, so you can just ask them to share a session.

## Commands

| | |
|---|---|
| `commontraces` | browse sessions, see each one's privacy check and what gets replaced, upload with `u` |
| `commontraces list` | sessions on this machine, newest first, with folder and privacy check |
| `commontraces check 3` | why session 3 looks private, or doesn't, and each value that gets replaced |
| `commontraces prep 3` | write session 3's cleaned file without uploading, to read or edit |
| `commontraces upload 3` | clean, check and upload session 3 as a private draft |
| `commontraces upload --since 7d` | upload several at once, by date, folder, agent or rating |
| `commontraces publish 12` | make draft 12 public |
| `commontraces include ~/oss` | only share sessions from these folders |
| `commontraces exclude ~/work` | never share sessions from these folders |
| `commontraces setup` | add the skill and MCP server to Claude Code and Codex |
| `commontraces mcp` | the MCP server, for any other agent (stdio) |

Every command that agents use takes `--json` and then never prompts. `upload` stops without uploading when a secret is left or the trace is over 10 MB. It also stops when the session's folder is excluded or the privacy check says high, unless you pass `--force`.

## Several at once

```sh
commontraces upload 3-8 12                         # sessions 3 to 8 and 12 from the list
commontraces upload --since 7d                     # everything from the last 7 days
commontraces upload --since 2026-12-01 --until 2026-12-07
commontraces upload --folder ~/oss/tool            # every session that ran in one project
commontraces upload --folder . --since yesterday   # this project, since yesterday
commontraces upload --agent codex --privacy low    # Codex sessions that were rated low
```

`list` takes the same options, so you can look first: `commontraces list --folder . --since 7d`.

- `--since` and `--until` go by when a session was last active. They take `12h`, `7d`, `2w`, `today`, `yesterday` or a date. A date in `--until` includes that day.
- `--folder` takes the folders below it too.
- `--folder`, `--agent` and `--privacy` can be repeated.

A batch shows what matched and asks once, then titles each draft with the session's first message. Sessions rated high are left out, so upload those one at a time. Running the same command again skips what's already on the site. When you've read the drafts, publish them together: `commontraces publish 41 42 43`.

In the TUI, `f` narrows the list to the folder of the session you're on, and `*` picks everything shown.

## Anonymous traces

A trace is never shown with your name unless you turn that on. Your account still records which traces are yours, so that you can find them and delete them.

To leave no record, publish anonymously: tick the box on the draft's page, or use `commontraces upload 3 --anonymous` or `commontraces publish 12 --anonymous`. The draft still belongs to your account, because only you may read it. When it goes public, the site removes your account from it. After that it isn't in your list or your counts, and you can't delete it. Only an admin can.

## The privacy check

Redaction replaces keys and emails. It can't tell that a whole session is about your employer's code. So before anything is uploaded, each session is rated low, medium or high, with reasons. A high one isn't uploaded unless you insist.

The strongest signal is whether the session ran in a git repo that visitors can't see: a repo on a company's own git server, or a private one on GitHub or GitLab. A session started somewhere else, like your home folder, gets the same check for each repo it read or changed files in. To check, the cli requests the repo's page once without logging in, and remembers the answer for a week. Set `COMMONTRACES_OFFLINE=1` to skip that request.

It also reads what you typed for things like "confidential", customer or production data, a work email address, and personal matters like money, health or family. And it looks through the whole session for internal hostnames, links into a company's Jira, Slack or Notion, and cloud account ids.

Each signal adds points. A repo visitors can't see is 5. Text marked confidential, internal hostnames, and money, health or ID details are 3 each. The rest are 2 each: links to work tools, cloud account ids, talk of customers, your employer or family, a work email address, and a folder named something like `work` or `client`. A total of 5 or more is high, 2 to 4 is medium, and less is low. So a private repo is high by itself, and so are two smaller signals together.

Even a low-rated session can hold private details. Read the draft before you publish it.

## How it works

1. **Find.** `commontraces list` reads the folders where agents keep their sessions.
2. **Convert.** Each session becomes [Hugging Face's trace format](https://huggingface.co/docs/hub/en/session-traces-format). Instructions the agent adds to your messages (CLAUDE.md, AGENTS.md, system prompts) and metadata like your working directory are dropped.
3. **Scrub.** Pattern rules replace keys, tokens, cookies, passwords in URLs, emails, phone numbers, public IPs and your username in paths with placeholders like `[EMAIL_1]`. With `--model`, [openai/privacy-filter](https://huggingface.co/openai/privacy-filter) also looks for names and addresses. `commontraces check 3` lists each value and the placeholder that replaces it, and so does pressing enter on a session in the TUI.
4. **Review.** You read the result. Uploading only saves a private draft, and you publish it from the site, under your account or anonymously.
5. **Share.** Published traces are CC0. Anyone can download everything from `/dump.jsonl`.

The server re-checks every upload for secrets and refuses any that still match, but it never sees your original file.

## Supported agents

| Agent | Where sessions live |
|---|---|
| Claude Code | `~/.claude/projects` |
| Codex | `~/.codex/sessions` |
| Gemini CLI | `~/.gemini/tmp/*/chats` |
| Qwen Code | `~/.qwen/projects/*/chats` |
| GitHub Copilot CLI | `~/.copilot/session-state` |
| Cline, Roo Code, Kilo | your editor's `globalStorage/*/tasks` |
| Continue | `~/.continue/sessions` |
| Pi, Factory Droid | `~/.pi/agent/sessions`, `~/.factory/sessions` |
| Cursor (editor) | `Cursor/User/globalStorage/state.vscdb` in your app data folder |
| Cursor CLI | `~/.cursor/chats` |
| OpenCode | `~/.local/share/opencode/opencode.db` |
| Goose | `~/.local/share/goose/sessions/sessions.db` |

OpenAI-style message lists and Hugging Face trace files work too. Cursor, OpenCode and Goose keep many sessions in one SQLite database, so use the cli for them: `commontraces list` shows each session, and `prep` reads the database without changing it.

## How good is the scrubbing?

We planted fake secrets and personal details into 40 real Claude Code and Codex sessions and checked what each method removed:

| Method | Keys and tokens | Emails, phones | Names | Addresses | Speed |
|---|---|---|---|---|---|
| Rules (default) | 100% | 100% | 0% | 0% | ~0.3 s/MB |
| Rules + privacy-filter (`--model`) | 100% | 100% | 90-95% | 5-15% | ~400 s/MB on CPU |
| gitleaks | 75% | 0% | 0% | 0% | ~7 s/MB |

Rules are precise but don't know what a name is; the model finds names but also flags a lot of harmless text. Neither is perfect, which is why you review every trace before it goes public. The script is in [`eval/`](eval/).

## Run the site

```sh
cd server
pip install -r requirements.txt
CP_SECRET=$(openssl rand -hex 32) uvicorn app:app --port 8000
```

That uses SQLite and a local folder. For production:

- **Database:** set `DATABASE_URL` to Postgres (Supabase works). It holds accounts, metadata and the search index.
- **Files:** set `CP_BUCKET` to an S3-compatible bucket for trace files. We use Cloudflare R2, which doesn't charge for downloads.
- **Uploads straight to the bucket:** with `CP_BUCKET` set, the site and the cli get a short-lived signed URL and send the file to the bucket themselves. The server reads it back once to check it for secrets and convert it, then saves the compressed result. In the bucket's CORS settings, allow `PUT` with a `Content-Type` header from your site. Uploads that never become a draft are deleted from `incoming/` after a day.
- **Downloads straight from the bucket:** give the bucket a public domain, set `CP_PUBLIC_URL` to it, and allow `GET` from your site in CORS too. Trace pages, downloads and `/dump.jsonl` then read from the bucket, so the server only sends small HTML pages. Drafts stay on random, unlisted keys, and their owner reads them through signed links that last ten minutes.
- **Full export:** with `CP_PUBLIC_URL` set, the site writes `exports/all.jsonl.gz` once a day, and again a few minutes after a published trace is deleted or hidden. `/dump.jsonl` points to it. To run it from cron instead, set `CP_EXPORT_HOURS=0` and schedule `python export.py`.
- **Moderation:** the first account to sign up is the admin. Its account page lists flagged and hidden traces. An admin can hide a trace at once, put a hidden one back, and delete any trace or feedback.
- **Bot check (optional):** set `CP_TURNSTILE_SITEKEY` and `CP_TURNSTILE_SECRET` to add Cloudflare Turnstile to sign-up.

See [`server/.env.example`](server/.env.example) for every setting, and [DEPLOY.md](DEPLOY.md) for a full Railway, Supabase and R2 setup.

## Layout

```
cli/      commontraces: find, convert, scrub, check, upload; TUI and MCP server. One file, no dependencies.
server/   the site: FastAPI, server-rendered pages, Postgres or SQLite, S3 or local files
eval/     the redaction comparison above
```

## Development

```sh
pip install pytest httpx moto -r server/requirements.txt
pytest cli/tests server/tests
```

Server tests run against Postgres too if you set `DATABASE_URL`.

## Found a leak?

If you see a secret or someone's personal details in a published trace, flag it on the site. Three flags hide a trace, and admins can hide it at once. If the secret is yours, rotate it: once it's public, assume someone has it.

The first account created on a new site is its admin.

## License

MIT for the code. Everything published on the site is [CC0](https://creativecommons.org/publicdomain/zero/1.0/).
