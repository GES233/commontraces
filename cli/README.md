# commontraces

Find your coding-agent sessions, scrub them on your own machine, and share them with [commontraces](../README.md).

```sh
pipx install commontraces               # or just download commontraces.py; it has no dependencies
commontraces list                         # sessions on this machine, newest first
commontraces prep 1                       # writes <name>.cleaned.jsonl next to you
commontraces publish <name>.cleaned.jsonl --title "Fix the flaky upload test"
```

`prep` converts the session to [Hugging Face's trace format](https://huggingface.co/docs/hub/en/session-traces-format), drops metadata like your working directory, and replaces keys, tokens, emails, phone numbers and your username with placeholders like `[EMAIL_1]`. Add `--model` to also look for names and addresses with [openai/privacy-filter](https://huggingface.co/openai/privacy-filter) (`pip install "commontraces[model]"`). Read the file before you publish it.

`publish` needs `COMMONTRACES_TOKEN` (from your profile page). Set `COMMONTRACES_SITE` to use a site other than commontraces.org. It only saves a private draft. You publish it from the site.
