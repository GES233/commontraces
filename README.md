# commonplace

A public commons for coding-agent traces.

Share the full log of a Claude Code, Codex or Gemini CLI session, say where it went right or wrong, and it goes into a public-domain dataset that anyone can train on. Traces are scrubbed on your own machine before anything is sent, and they're never shown with your name.

```sh
pipx install commonplace-cli
cpl list                 # find sessions on this machine
cpl prep 1               # scrub and convert one, locally
cpl publish 1.cleaned.jsonl --title "Fix the flaky upload test"
```

Or skip the cli and upload a session file in the browser; the same scrubbing runs in the page.

## How it works

1. **Find.** `cpl list` reads the folders where agents keep their sessions.
2. **Convert.** Each session becomes [Hugging Face's trace format](https://huggingface.co/docs/hub/en/session-traces-format). Instructions the agent adds to your messages (CLAUDE.md, AGENTS.md, system prompts) and metadata like your working directory are dropped.
3. **Scrub.** Pattern rules replace keys, tokens, cookies, passwords in URLs, emails, phone numbers, public IPs and your username in paths with placeholders like `[EMAIL_1]`. With `--model`, [openai/privacy-filter](https://huggingface.co/openai/privacy-filter) also looks for names and addresses.
4. **Review.** You read the result. Uploading only saves a private draft, and you publish it from the site.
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

OpenAI-style message lists and Hugging Face trace files work too. Cursor, OpenCode and Goose keep sessions in SQLite and aren't supported yet.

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

That uses SQLite and a local folder. In production, set `DATABASE_URL` to Postgres (Supabase works) for metadata and search, and `CP_BUCKET` to any S3-compatible bucket (S3, R2, Supabase Storage) for trace files. See [`server/.env.example`](server/.env.example). `python export.py` writes the full dataset to the bucket; run it daily.

## Layout

```
cli/      cpl: find, convert, scrub, publish. One file, no dependencies.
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
