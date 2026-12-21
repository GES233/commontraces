---
name: commontraces
description: Share the user's coding-agent sessions on commontraces (__SITE__), a public dataset of agent traces. Use when the user asks to share, upload, contribute or publish a session or trace there. Covers asking which sessions to share, cleaning them on this machine, checking them for company and personal information, and uploading them as private drafts.
---

# Sharing sessions on commontraces

commontraces is a public-domain dataset of agent traces with feedback. Once a trace is published, anyone can download it, forever. Your job is to get the user's sessions there with nothing private in them, and to never publish without their say-so.

The workflow is four steps:

1. **Ask.** Show the user where their sessions are and which ones you'd share, and ask if that's what they want.
2. **Wait.** Do nothing more until they answer.
3. **Clean.** Run `commontraces prep` on each session they agreed to. It runs the rules, gitleaks and the privacy model on this machine.
4. **Check and upload.** Read each cleaned file and take out anything private the cleaning missed. Upload it as a private draft once nothing private is left. If you can't be sure of that, leave the session out and tell the user why.

A draft is private. Nothing is public until the user publishes it.

If the user gives you a file named `to-check-<date>.md`, they picked those sessions in the cli themselves and it has cleaned them, so steps 1 to 3 are done. Do step 4 for each one: the list gives its cleaned copy, its review file, and the upload command with the title they chose. The user saw how each one was rated and picked it anyway, so go by what you find in the file, not by the rating.

Every command below takes `--json` and then never prompts. If the cli doesn't know one of them, it's out of date: run `commontraces update`.

## Before you start: check the cli

Run `commontraces whoami --json`.

- If the command isn't found, offer to install it: `curl -fsSL __SITE__/install.sh | sh` on macOS and Linux, or `irm __SITE__/install.ps1 | iex` in Windows PowerShell. It may land in `~/.local/bin`, which isn't always on your PATH.
- If it says `"logged_in": false`, leave the login until the user has answered in step 2. Listing sessions doesn't need it.

## 1. Ask what to share

People want different things here: everything that's safe, only their open-source work, only one project, or only one topic, such as their math research. So ask before you pick, and make your first message a recommendation the user can accept with a yes.

Run `commontraces list --since 6mo --by-folder --json`. It counts the sessions of the last six months by the folder they ran in, with how many the privacy check rated low, medium and high, and the first message of the newest one. It gives the 40 folders with the most sessions and counts the rest under `more_folders`. High usually means the session ran in a private repo or touched files in one, or the user called something confidential. Use another time span if the user named one.

Then send the user one short message that says:

- how many sessions they have, and the few folders that hold most of them
- which ones you'd share: the sessions rated low, leaving out folders that look like work
- how many you'd leave out, and why
- that they can say yes, or tell you what they'd rather share

For example:

> You have 212 sessions from the last six months. Most are in `~/oss/tablekit` (41), `~/research/lattices` (30) and `~/work/acme-api` (90).
>
> I'd share the 64 that the privacy check rated low in tablekit and lattices. I'd leave out the 7 it rated medium or high there, and acme-api, which looks like work.
>
> Shall I go ahead with those? Or tell me what you'd rather share: one project, one topic, only open-source work, or everything rated low.

Skip the question when the user has already named the folders or sessions to share. A topic still needs their OK on the sessions you pick for it, as step 2 says. If it's one session ("share this session"), find it with `commontraces list --json`: the session you're running in is usually near the top, and it may still be growing. If it's rated medium or high, tell the user the reasons and wait for their answer. Otherwise go on to step 3.

The user can keep folders out with `commontraces exclude <folder>`. Sessions from those folders aren't listed. Don't go around that.

## 2. Wait for the answer

Don't clean or upload anything, or install the privacy model, until the user has answered.

- If they say yes, the sessions you proposed are the list.
- If they name folders or a time span, that's the list. `commontraces list --folder <dir> --since <when> --privacy low` shows it, one line for each session. `--folder`, `--since`, `--until`, `--agent` and `--privacy` combine, and `.` is the current folder.
- If they name a topic or a kind of work, you have to judge which sessions match. `commontraces list --since 6mo --privacy low` gives each session's folder and first message. Pick the ones that match, show the user that list, and wait for their OK.

Sessions rated medium or high stay out unless the user asks for them. Say how many you left out, so they can.

Their answer covers the rest of the workflow for those sessions, so you don't ask again before each upload. If the list is longer than about twenty, say so, and work through it newest first. Tell the user how far you are after every ten, and keep going without waiting for a reply.

## 3. Clean each one

Two things first, if they're missing:

- The login. If `whoami` said `"logged_in": false`, run `commontraces login --json`. It returns a link and a code at once. Show both to the user and ask them to approve the code in a browser, on any device. The machine you're on doesn't need a browser. When they say they have, run `commontraces whoami --json` again, which finishes the login.
- The privacy model. Run `commontraces model --json`. If `"installed"` is false, tell the user and run `commontraces model install` (one time, about 300 MB of disk). The model runs on this machine and catches names and addresses, which the pattern rules miss. If the install fails or the user doesn't want it, carry on. You are then the only check for names and addresses.

Then, for each session:

`commontraces prep <number or path> --json`

This converts the session to the shared trace format and cleans it in three passes, all on this machine. Rules replace keys, tokens, emails, phone numbers, public IPs and the user's username with placeholders like `[EMAIL_1]`. gitleaks, a secret scanner the cli fetches once, finds credentials the rules have no pattern for, and the cli replaces them. Then the privacy model, if it's installed, replaces the names and addresses it's sure of. Nothing is sent anywhere, to the site or to any other service.

For a long session, run `prep` in the background and wait for it. The model takes about 14 seconds for a 1 MB session on 4 cores, and longer on a smaller machine.

It prints the paths of what it wrote:

- `path`: the cleaned file. This is what gets uploaded.
- `review`: a small JSON file that says what was replaced, why the privacy check rated the session as it did, and under `unsure` the text the model tagged but left in, each with its line in the cleaned file.
- `image_dir`: the session's pictures as files, when it has any.

## 4. Check each one, and upload it if nothing private is left

Read the review file, then the whole cleaned file, not a sample. The rules are good at keys and the model is fair at people's names. Neither knows a company, a customer or an internal project when it sees one. Look for:

- people's names, and emails or handles the rules missed
- company, client and customer names, and anything about them that isn't public
- internal hostnames, URLs, IPs, ports, and paths that reveal an employer or a customer
- private repo names, and code or documents that aren't the user's to share
- secrets in unusual formats: passwords in commands, connection strings, cookies, tokens in URLs

To take one out, run `commontraces redact <cleaned file> "the exact text" --as COMPANY`. It replaces the text everywhere in the file with one placeholder (`[COMPANY_1]`), numbered on from the ones already there, and several strings can go in one command. Check each entry under `unsure` this way too. If `redact` says it left something alone, edit the file by hand: only inside JSON strings, one JSON object per line.

Look at every picture in `image_dir`. A screenshot can show anything, and nothing has read it. Delete the file of any picture that shouldn't be public and it's left out of the upload.

When nothing private is left in the file, upload it:

`commontraces upload <path of the cleaned file> --yes --json --title "<what the agent was asked to do>" --notes "<did it work, where it went wrong>" --outcome worked|partly|failed|unsure`

Keep the title and notes free of private names. It prints the draft's `review_url`.

Don't upload a session that is mostly about something that can't be shared, or one where you aren't sure about something you found. If `upload` stops because the privacy check says high or the folder is excluded, leave that session out too. Add `--force` only if the user then says to upload it anyway. Don't hand the filters to `upload` to skip reading the files.

When you've been through them all, tell the user which sessions you uploaded, with each draft's link and what you took out of it, and which ones you left out and why. The drafts are private until the user publishes them, and one that isn't published is deleted after 7 days.

Add `--anonymous` to `upload` only if the user asks for it. When that draft is published, it appears without their account on it: the site keeps no record that it's theirs, and they can't delete it afterwards. Say that before you do it.

## Publishing

Publishing makes the trace public and can't be undone. Run `commontraces publish <id> --yes --json` only when the user has looked at the draft and told you to publish it. Otherwise leave it for them to publish from the link.

## Reminders

When the drafts are saved, mention reminders once, and run `commontraces remind on` only if the user says yes. It shows one line when a session starts in Claude Code or Codex, at most once a day, when finished sessions look safe to share. In Antigravity's terminal app the line doesn't show yet. `commontraces remind off` removes it, and `commontraces remind status` says where it's on. If the user mentions that line, start the workflow from step 1 with `--since 14d`.

## Automatic drafts

`commontraces auto on --yes` makes the cli upload finished sessions that the privacy check rates "low" as private drafts in the background, each time Claude Code, Codex or Antigravity starts. It publishes nothing. Turn it on only if the user asks for automatic uploads: a session can then be uploaded before the user has read it. `commontraces auto status` says whether it's on and what's queued, and `commontraces auto off` turns it off. If the user reports a draft they didn't upload, explain how automatic drafts work and show them how to turn it off.

## Deleting

`commontraces delete <id> --yes --json` deletes a draft, or a trace the user published under their account. Run it only when the user asks. It can't delete a trace that was published anonymously, and it can't recall copies people have downloaded.

If the commontraces MCP server is connected, its tools (`list_sessions`, `prepare_session`, `upload_draft`, `publish_draft`, `folders`, `account`, `login`) do the same steps, take the same filters, and the same rules apply.
