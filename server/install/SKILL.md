---
name: commontraces
description: Share the user's coding-agent sessions on commontraces (__SITE__), a public dataset of agent traces. Use when the user asks to share, upload, contribute or publish a session or trace there. Covers finding the session, checking it for company and personal information, cleaning it on this machine, and uploading it as a private draft.
---

# Sharing a session on commontraces

commontraces is a public-domain dataset of agent traces with feedback. Once a trace is published, anyone can download it, forever. Your job is to get the user's session there with nothing private in it, and to never publish without their say-so.

Every command below takes `--json` and then never prompts.

## 1. Check the cli

Run `commontraces whoami --json`.

- If the command isn't found, offer to install it: `curl -fsSL __SITE__/install.sh | sh` on macOS and Linux, or `irm __SITE__/install.ps1 | iex` in Windows PowerShell. It may land in `~/.local/bin`, which isn't always on your PATH.
- If it says `"logged_in": false`, run `commontraces login --json`. It returns a link and a code at once. Show both to the user and ask them to approve the code in a browser, on any device. The machine you're on doesn't need a browser. When they say they have, run `commontraces whoami --json` again, which finishes the login.

## 2. Pick the session

`commontraces list --json` lists sessions on this machine, newest first, each with its folder, first message and a privacy check. Confirm with the user which one they mean. The session you're running in is usually near the top, and it may still be growing.

The privacy check rates each session low, medium or high and gives reasons. High usually means it ran in a private repo or touched files in one, or the user called something confidential. If the one they want is medium or high, tell them the reasons before you go on, and stop if they'd rather not.

To narrow the list, add `--folder <dir>` (`.` is the current folder), `--since 7d` or `--since 2026-12-01`, `--until <when>`, `--agent codex`, or `--privacy low`. They combine: `commontraces list --folder . --since 7d --privacy low --json` is this project's sessions from the last week that were rated low.

The user can keep folders out with `commontraces exclude <folder>`. Sessions from those folders aren't listed. Don't go around that.

## 3. Clean it

`commontraces prep <number or path> --json`

This converts the session to the shared trace format, replaces keys, tokens, emails, phone numbers, public IPs and the user's username with placeholders like `[EMAIL_1]`, and writes the result to the `path` it prints. Nothing is sent.

## 4. Review it yourself

Read the whole cleaned file, not a sample. The rules are good at keys and bad at everything else. Look for:

- people's names, and emails or handles the rules missed
- company, client and customer names, and anything about them that isn't public
- internal hostnames, URLs, IPs, ports, and paths that reveal an employer or a customer
- private repo names, and code or documents that aren't the user's to share
- secrets in unusual formats: passwords in commands, connection strings, cookies, tokens in URLs

Replace each one with a placeholder in the same style, the same placeholder for the same value (`[NAME_1]`, `[COMPANY_1]`, `[HOST_1]`). Edit only inside JSON strings and keep one JSON object per line. If the session is mostly about something that can't be shared, say so and stop.

Then tell the user what the session is, what you removed, and anything you were unsure about. Ask whether to upload it as a private draft.

## 5. Upload a private draft

Only after the user says yes:

`commontraces upload <path of the cleaned file> --yes --json --title "<what the agent was asked to do>" --notes "<did it work, where it went wrong>" --outcome worked|partly|failed|unsure`

Keep the title and notes free of private names. If it stops because the privacy check says high or the folder is excluded, tell the user why. Add `--force` only if they then say to upload it anyway.

It prints the draft's `review_url`. Give that to the user: the draft is private until they publish it, and it's deleted after 24 hours if they don't.

When the user publishes, the site may read the draft once more and hold it back, listing what looked private and at which step. They can replace those from the draft's page. If they ask you to fix it instead, edit the cleaned file and upload it again.

If the user asks for several sessions ("everything from this week", "all the low ones"), list them with the filters above and do steps 3 to 5 for each one. Don't hand the filters to `upload` to skip reading the files. Tell the user at the end which ones you uploaded, which you skipped, and why.

If the user leaves the choice to you ("share what's safe"), start from `commontraces list --privacy low --since 14d --json`. Leave out sessions that are trivially short and ones in folders that look like work. Show the user your list, with each session's folder, age and first message, and wait for their OK before you clean or upload any of them. Then do steps 3 to 5 for each one they agreed to.

If the user wants a trace to be anonymous, add `--anonymous` to `upload`. The draft is then published without their account on it: the site keeps no record that it's theirs, and they can't delete it afterwards. Say that before you do it, and don't add it unasked.

## 6. Publishing

Publishing makes the trace public and can't be undone. Run `commontraces publish <id> --yes --json` only when the user has looked at the draft and told you to publish it. Otherwise leave it for them to publish from the link.

If the commontraces MCP server is connected, its tools (`list_sessions`, `prepare_session`, `upload_draft`, `publish_draft`, `folders`, `account`, `login`) do the same steps, take the same filters, and the same rules apply.
