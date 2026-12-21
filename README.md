# ✉ Mailer

A small macOS menu bar app for job outreach. Copy an email address, click the envelope in the menu bar → **Send Email…**, press **Queue**. Mailer fills in a template with the person's name and company, attaches your resume, and sends it from your own Gmail at a careful, human pace.

- **Paste to send.** The dialog opens already filled with whatever you copied, plus a guessed name and company you can fix.
- **Never emails the same person twice by accident.** Every address is checked against your history, and you're asked before sending again.
- **Paced sending.** A random gap between emails, a daily cap and a send window. Anything outside those waits in a queue.
- **Dashboard.** Sent/queued/failed history, search, previews, retry/cancel, CSV import.
- **Multiple templates.** Add a file to `templates/` and it shows up in the menu.
- **Built to be reused.** The core is a plain Python library, so another app (or an AI agent) can call it directly.

---

## Contents

1. [Quick start](#quick-start)
2. [Connect Gmail (one-time)](#connect-gmail-one-time)
3. [Everyday use](#everyday-use)
4. [Templates](#templates)
5. [Sending limits and pacing](#sending-limits-and-pacing)
6. [Dashboard](#dashboard)
7. [Command line](#command-line)
8. [Start at login](#start-at-login)
9. [How it works](#how-it-works)
10. [Using it from another app or agent](#using-it-from-another-app-or-agent)
11. [Troubleshooting](#troubleshooting)

---

## Quick start

Requirements: macOS, [uv](https://docs.astral.sh/uv/) (`brew install uv`). uv installs the right Python for you.

```bash
cd Mailer
uv sync                               # install dependencies into .venv
cp config.example.yaml config.yaml    # then edit it: your name, headline, links
cp ~/path/to/your/resume.pdf assets/resume.pdf
```

Try it safely first. In `config.yaml` set `transport: dry_run`, then:

```bash
uv run mailer preview "jane.doe@acme.com"     # see the exact email
uv run mailer run                             # an envelope icon appears in the menu bar
```

In dry-run mode nothing is sent. Each email is written to `data/outbox/*.eml` instead, and you can double-click one to open it in Mail. When you're happy with it, set `transport: gmail` and connect Gmail.

## Connect Gmail (one-time)

Mailer uses the official Gmail API with OAuth. It asks only for the **`gmail.send`** permission: it can send mail as you but **cannot read your inbox**. No password is stored.

1. Open the [Google Cloud Console](https://console.cloud.google.com/) and create a project (any name, e.g. "Mailer").
2. **APIs & Services → Library**: search **Gmail API** and click **Enable**.
3. **APIs & Services → OAuth consent screen** (also called "Google Auth Platform"):
   - User type: **External**. App name: "Mailer". Use your own email for the support and developer contact fields.
   - **Audience / Test users**: add your own Gmail address.
   - Under **Test users**, add your own Gmail address. In Testing mode, only test users can sign in, and Google expires the sign-in after 7 days. To avoid reconnecting weekly, see [Publishing the Google app](#publishing-the-google-app).
4. **APIs & Services → Credentials → Create credentials → OAuth client ID**: application type **Desktop app**. Download the JSON.
5. Save the downloaded file as **`data/credentials.json`** in this folder.
6. Run `uv run mailer auth`, or click the menu bar icon → **Connect Gmail…**. Your browser opens; sign in and allow. The token is saved to `data/token.json`.

`data/` is git-ignored. Treat `credentials.json` and `token.json` like passwords.

The test users list controls who can sign in to *your Mailer app* (just you). It has nothing to do with who you can email: recipients can be anyone. Sending through the Gmail API is free.

### Publishing the Google app

Publishing removes the 7-day sign-in expiry. Google requires a few public links first:

1. **Branding** (<https://console.cloud.google.com/auth/branding>):
   - App name: `Mailer`. User support email: your Gmail address.
   - Application home page: this repository's URL, e.g. `https://github.com/<you>/Mailer`
   - Privacy policy link: `https://github.com/<you>/Mailer/blob/main/PRIVACY.md` (the repository must be public)
   - Authorised domains: Google may ask for `github.com` here.
   - Developer contact: your email. Save.
2. **Audience** (<https://console.cloud.google.com/auth/audience>): click **Publish app** and confirm.
3. You don't need Google's verification for an app only you use. On the next sign-in Google shows "Google hasn't verified this app": click **Advanced → Go to Mailer (unsafe)**.
4. Reconnect once with `uv run mailer auth` to get a long-lived sign-in.

## Everyday use

1. Copy an address from anywhere (a job post, LinkedIn, a website).
2. Click the envelope icon in the menu bar, then **Send Email…** (or press ⌘N while the menu is open).
3. The dialog shows `email, Name, Company`, guessed from the address. Fix anything that's wrong and click **Queue**.
4. Mailer sends it as soon as the pacing rules allow, and shows a notification when it's sent.

The dialog accepts several lines at once, in any of these forms:

```
jane.doe@acme.com
jane.doe@acme.com, Jane Doe, Acme
Jane Doe <jane.doe@acme.com>
Jane Doe <jane.doe@acme.com>, Acme
```

**Guessing rules.** `jane.doe@acme.com` becomes *Jane Doe* at *Acme*. Role mailboxes such as `careers@`, `hr@` or `jobs@` get "Hi there". Free providers such as gmail.com and outlook.com leave the company blank, and the templates read naturally without one.

**Already emailed?** If an address is already queued or sent, you'll see when and with which template, and can choose **Send again** or **Skip**. Cancelled and failed emails don't count as sent.

The menu bar icon shows the state at a glance:

| Icon | Meaning |
|---|---|
| Envelope | Idle, nothing waiting |
| Envelope with a dot | Emails are queued |
| Open envelope | Sending is paused |
| Warning triangle | Gmail needs reconnecting |

The menu shows which account is sending, how many are queued and sent today, when the next email goes out, a **Recent** list of your last 8 emails, the template in use (**Template ▸** to switch), pause/resume, the dashboard, and **Settings ▸** (edit config, templates folder, log, **Start at Login**).

The icons are macOS's built-in SF Symbols, so they match the system's own menu bar icons and adapt to light and dark mode.

## Templates

Templates live in `templates/` as `<id>.md.j2`: a short header, then the body.

```jinja
---
title: Cold outreach (job application)
subject: "{{ me.role_seeking }} opportunities{% if company %} at {{ company }}{% endif %} – {{ me.name }}"
attach: [resume]
---
Hi {{ first_name }},

I'm {{ me.name }}, {{ me.headline }}. ...
```

| Variable | Value |
|---|---|
| `email`, `name`, `company` | The recipient. `name` and `company` may be empty, so use `{% if company %}` |
| `first_name` | First word of the name, or `there` if no name is known |
| `me.*` | Anything under `profile:` in `config.yaml` (`me.name`, `me.linkedin`, …) |
| extra CSV columns | e.g. a `role` column becomes `{{ role }}` |

- `attach:` lists keys from `attachments:` in `config.yaml`, so you can keep several resumes (e.g. `resume_backend`, `resume_ml`) and choose one per template.
- Emails are plain text, which reads as personal and lands in the inbox more reliably than designed HTML.
- Edits apply right away with no restart. New template files appear in the menu after restarting the app.
- A typo in a variable name is caught when you queue or preview, never mid-send.

Starter templates: `cold_outreach`, `referral_request`, `follow_up`. Set the default with `default_template:` in `config.yaml`.

## Sending limits and pacing

Personal Gmail accounts can send roughly **500 emails a day**, but anything that looks like bulk mail from a personal account risks spam-foldering or a temporary lock. The defaults are deliberately conservative:

```yaml
throttle:
  daily_cap: 50
  min_gap_seconds: 60       # each gap is random within this range
  max_gap_seconds: 180
  send_window: { enabled: true, start: "09:00", end: "19:00", weekdays_only: true }
```

- **One recipient per email**, written individually. No CC/BCC blasts.
- **Random gaps**, so sends never follow a machine-like rhythm. The first email after a quiet period goes immediately.
- **Daily cap.** Once it's reached, the rest wait until tomorrow.
- **Send window.** Emails queued at 11pm go out the next working morning. Set `enabled: false` to send any time.
- **Automatic retries.** Temporary Gmail errors (rate limits, outages, network) are retried with growing delays: 2, 4, 8 and 16 minutes. Permanent errors (bad address) are marked failed.
- **Waits out an expired Gmail sign-in.** If Gmail access expires or is revoked, nothing is marked failed: sending stops, the menu bar shows a warning triangle, you get a notification, and everything still queued goes out once you reconnect.
- **Crash-safe.** If the app stops mid-send, that email is marked *failed* with a note to check your Sent folder, rather than resent blindly.

Tips for good deliverability: keep the content specific and personal, avoid link-heavy emails, warm up gradually if you've never sent volume from the account, and stop emailing anyone who asks you to.

## Dashboard

**Menu bar icon → Open Dashboard** (or go to <http://127.0.0.1:8765>). It runs on your Mac only.

- Stats: sent today vs. cap, queued, all-time, failed, next send time
- A paste box with template picker, **Preview** and **Queue**
- **Import CSV…** (columns `email,name,company`, plus any extras). Duplicates are skipped and listed, with a button to send to them anyway.
- Full history with filters (Queued / Sent / Failed / Cancelled), search, **View** (the exact email), **Cancel** and **Retry**
- Pause and resume sending

The JSON API behind it is documented at <http://127.0.0.1:8765/api/docs>.

## Command line

All commands run with `uv run mailer …` from this folder, or as `.venv/bin/mailer …` from anywhere.

```bash
mailer run                                  # menu bar app + sender + dashboard
mailer serve                                # sender + dashboard, no menu bar
mailer auth                                 # connect Gmail
mailer add "jane@acme.com, Jane Doe, Acme"  # queue (add --force to resend, -t to pick a template)
mailer import leads.csv -t referral_request # queue a CSV (campaign name = file name)
mailer preview jane@acme.com -t follow_up   # print the email without sending
mailer list -s sent                         # recent history
mailer templates                            # list templates (* = default)
```

`add` and `import` only queue. The running app (`run` or `serve`) does the sending. Only one sender can run at a time, so emails can never go out twice.

## Start at login

```bash
uv run mailer install-login-item     # starts now and at every login
uv run mailer uninstall-login-item
```

This adds a user LaunchAgent (`~/Library/LaunchAgents/local.mailer.menubar.plist`). If you quit Mailer from the menu, it stays quit until your next login.

## How it works

```
 Menu bar (rumps) ─┐
 Dashboard (FastAPI)├─►  Mailer service  ──► ContentProvider ── templates/*.md.j2
 CLI (Typer) ───────┤        │                (later: AI-written emails)
 Your app / agent ──┘        ▼
                       SQLite store  ◄──  Worker thread ──► Throttle ──► Transport
                     (queue + history)                                 (Gmail API / dry run)
```

| Module | Job |
|---|---|
| `mailer/service.py` | `Mailer`, the single entry point: enqueue, preview, history, stats, cancel/retry |
| `mailer/parsing.py` | Turns pasted text or CSV into recipients; guesses names and companies |
| `mailer/content/` | `ContentProvider` interface and the Jinja template implementation |
| `mailer/transport/` | `Transport` interface; Gmail API and dry-run implementations |
| `mailer/store.py` | SQLite: one `emails` table is the queue, the history and the duplicate guard |
| `mailer/throttle.py` | Pure functions: random gap, daily cap, send window |
| `mailer/worker.py` | Background thread that sends one email at a time when the throttle allows |
| `mailer/menubar.py` | The menu bar app |
| `mailer/icons.py` | Draws the SF Symbol icons used in the menu bar and menu |
| `mailer/dashboard/` | Local web dashboard and JSON API |
| `mailer/cli.py` | Command line |

Data lives in `data/`: `mailer.db` (history), `mailer.log`, `credentials.json` and `token.json` (Gmail), and `outbox/` (dry runs).

**Swapping parts.** Templates and Gmail are each one implementation of a small interface:

```python
class ContentProvider(Protocol):
    def render(self, recipient: Recipient, template: str) -> EmailContent: ...

class Transport(Protocol):
    def send(self, msg: OutgoingEmail) -> SendResult: ...
```

To have an AI write personalized emails later, implement `ContentProvider` (e.g. `LLMContentProvider`) and pass it in: `Mailer(content=LLMContentProvider(...))`. Queueing, pacing, duplicate checks, history and the dashboard keep working unchanged. The same goes for adding SMTP or Outlook as a `Transport`.

## Using it from another app or agent

```python
from mailer import Mailer

m = Mailer()                                     # reads config.yaml
print(m.preview("jane.doe@acme.com").body_text)  # look before sending
results = m.enqueue_text("jane.doe@acme.com, Jane Doe, Acme", template="cold_outreach")
print(results[0].queued, results[0].duplicate_of)
print(m.stats())
```

Every input and output is a Pydantic model (`Recipient`, `EnqueueResult`, `EmailRecord`, `Stats`), so the methods convert directly into tool definitions for an agent framework or an MCP server. A process that only queues (like the snippet above) needs the menu bar app or `mailer serve` running to do the actual sending. Alternatively, call the HTTP API at `/api/*`.

## Troubleshooting

| Problem | Fix |
|---|---|
| "Gmail not connected" | Run `uv run mailer auth`. Check that `data/credentials.json` exists. |
| Warning triangle in the menu bar / asked to reconnect every week | Your OAuth app is in Testing mode, so Google expires the sign-in after 7 days. Click the icon → **Connect Gmail…** (queued emails resume on their own), or publish the app (see [Publishing the Google app](#publishing-the-google-app)). |
| "Access blocked: app has not completed verification" | Add your Gmail address as a test user on the consent screen. |
| "Attachment 'resume' not found" | Put your resume at the path under `attachments:` in `config.yaml`. |
| "uses an unknown variable" | The template references something missing, e.g. `me.phone` not in `profile:`. Add the key (it can be empty) or fix the name. |
| Emails stay queued | Check the menu for "Next send …": outside the send window or over the daily cap, they wait. Also check that sending isn't paused. |
| "Mailer is already running" | It's already in the menu bar, or `mailer serve` is running in a terminal. Quit that one first. |
| Dashboard doesn't load | Port 8765 may be taken. Change `dashboard.port` in `config.yaml`. |
| Logs | `data/mailer.log` |

## Privacy

Mailer runs only on your Mac and sends only the emails you queue. See [PRIVACY.md](PRIVACY.md).
