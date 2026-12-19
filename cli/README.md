# cpl

Find your coding-agent sessions, scrub them on your own machine, and share them with [commonplace](../README.md).

```sh
pipx install commonplace-cli     # or just download cpl.py; it has no dependencies
cpl list                         # sessions on this machine, newest first
cpl prep 1                       # writes <name>.cleaned.jsonl next to you
cpl publish <name>.cleaned.jsonl --title "Fix the flaky upload test"
```

`prep` converts the session to [Hugging Face's trace format](https://huggingface.co/docs/hub/en/session-traces-format), drops metadata like your working directory, and replaces keys, tokens, emails, phone numbers and your username with placeholders like `[EMAIL_1]`. Add `--model` to also look for names and addresses with [openai/privacy-filter](https://huggingface.co/openai/privacy-filter) (`pip install "commonplace-cli[model]"`). Read the file before you publish it.

`publish` needs `CPL_TOKEN` (from your profile page) and `CPL_SITE`, and only saves a private draft. You publish it from the site.
