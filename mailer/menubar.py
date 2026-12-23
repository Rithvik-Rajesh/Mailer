"""The envelope icon in the macOS menu bar.

Copy an address anywhere, click the icon → "Send Email…": the dialog opens already filled
with what you copied (plus a guessed name and company you can fix). Press
Queue and the worker sends it as soon as the throttle allows."""
from __future__ import annotations

import logging
import subprocess
import sys
import threading
import webbrowser
from datetime import datetime
from pathlib import Path

import rumps

from . import icons
from .icons import Icons
from .models import EmailRecord, SendResult, Status
from .parsing import format_line, parse_text
from .service import MAX_ATTEMPTS, Mailer
from .worker import Worker

log = logging.getLogger(__name__)

TEXT_ICON = "✉"  # fallback if SF Symbols can't be drawn


def clipboard_text() -> str:
    try:
        return subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=2).stdout
    except Exception:
        return ""


def notify(title: str, message: str) -> None:
    """macOS notification. Uses osascript because rumps' own notifications need
    a bundled .app to work."""
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"')
    script = f'display notification "{esc(message)}" with title "{esc(title)}"'
    try:
        subprocess.Popen(["osascript", "-e", script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        log.exception("notification failed")


def describe(rec: EmailRecord) -> str:
    when = (rec.sent_at or rec.created_at).astimezone().strftime("%d %b %Y")
    verb = {Status.SENT: "emailed", Status.QUEUED: "queued", Status.SENDING: "being sent"}.get(rec.status, rec.status)
    return f"{rec.email}: {verb} {when} ({rec.template})"


def _when(dt: datetime) -> str:
    """Short, friendly time: '14:05', 'tomorrow 09:00', 'Wed 23 Dec 09:00'."""
    dt, now = dt.astimezone(), datetime.now().astimezone()
    days = (dt.date() - now.date()).days
    if days == 0:
        return dt.strftime("%H:%M")
    if days == 1:
        return "tomorrow " + dt.strftime("%H:%M")
    if days == -1:
        return "yesterday " + dt.strftime("%H:%M")
    return dt.strftime("%a %d %b %H:%M")


class MailerApp(rumps.App):
    def __init__(self, mailer: Mailer, dashboard_url: str):
        self.icons = Icons(mailer.settings.data_path / "icons")
        self.use_icon = self.icons[icons.STATUS_IDLE] is not None
        super().__init__("Mailer", title=None if self.use_icon else TEXT_ICON,
                         icon=self.icons[icons.STATUS_IDLE], template=True, quit_button=None)
        self.mailer = mailer
        self.dashboard_url = dashboard_url
        self.template_id = mailer.store.get_flag("menubar_template", mailer.settings.default_template)
        self._status_icon = icons.STATUS_IDLE
        self._recent_sig = None

        self.header = self._item("Mailer")
        self.queue_item = self._item("", icon=icons.QUEUE)
        self.next_item = self._item("", icon=icons.CLOCK)
        self.recent_menu = self._item("Recent", icon=icons.RECENT)
        self.template_menu = self._item("Template", icon=icons.TEMPLATE)
        self._build_template_menu()
        self.pause_item = self._item("Pause Sending", self.toggle_pause, icons.PAUSE)
        self.account_item = self._item("Reconnect Gmail…", self.connect_gmail, icons.ACCOUNT)
        self.login_item = rumps.MenuItem("Start at Login", callback=self.toggle_login)

        settings_menu = self._item("Settings", icon=icons.SETTINGS)
        settings_menu.update([
            rumps.MenuItem("Edit Config…", callback=self.edit_config),
            rumps.MenuItem("Open Templates Folder", callback=self.open_templates),
            rumps.MenuItem("Open Log", callback=self.open_log),
            None,
            self.login_item,
        ])

        self.menu = [
            self.header,
            None,
            self._item("Send Email…", self.send_dialog, icons.SEND, key="n"),
            None,
            self.queue_item,
            self.next_item,
            self.recent_menu,
            None,
            self.template_menu,
            self.pause_item,
            None,
            self._item("Open Dashboard", self.open_dashboard, icons.DASHBOARD, key="d"),
            self.account_item,
            settings_menu,
            None,
            self._item("Quit Mailer", lambda _: rumps.quit_application(), icons.QUIT, key="q"),
        ]
        self.timer = rumps.Timer(self.refresh, 3)
        self.timer.start()
        self.refresh(None)

    # ---- helpers -------------------------------------------------------------
    def _item(self, title: str, callback=None, icon: str | None = None, key: str | None = None) -> rumps.MenuItem:
        return rumps.MenuItem(title, callback=callback, key=key, icon=self.icons[icon] if icon else None,
                              dimensions=(16, 16), template=True)

    def _set_icon(self, item: rumps.MenuItem, icon: str) -> None:
        if (path := self.icons[icon]) and item.icon != path:
            item.set_icon(path, dimensions=(16, 16), template=True)

    def _build_template_menu(self) -> None:
        templates = self.mailer.templates()
        if templates and self.template_id not in {t.id for t in templates}:
            self.template_id = templates[0].id
        for t in templates:
            item = rumps.MenuItem(t.title, callback=self.pick_template)
            item.template_id = t.id
            item.state = int(t.id == self.template_id)
            self.template_menu.add(item)
        if not templates:
            self.template_menu.add(rumps.MenuItem("No templates found"))

    def _template_title(self) -> str:
        for t in self.mailer.templates():
            if t.id == self.template_id:
                return t.title
        return self.template_id

    # ---- callbacks -----------------------------------------------------------
    def pick_template(self, sender) -> None:
        self.template_id = sender.template_id
        self.mailer.store.set_flag("menubar_template", self.template_id)
        for item in self.template_menu.values():
            item.state = int(getattr(item, "template_id", None) == self.template_id)

    def send_dialog(self, _) -> None:
        prefill = "\n".join(format_line(r) for r in parse_text(clipboard_text())[:100])
        window = rumps.Window(
            title="Send email",
            message=f"One per line:  email, Name, Company\nTemplate: {self._template_title()}",
            default_text=prefill,
            ok="Queue",
            cancel="Cancel",
            dimensions=(420, 90),
        )
        resp = window.run()
        if not resp.clicked:
            return
        recipients = parse_text(resp.text)
        if not recipients:
            rumps.alert("No email address found", "Paste or type at least one address.")
            return

        queued, dups, errors = [], [], []
        for r in recipients:
            res = self.mailer.enqueue(r, self.template_id)
            if res.queued:
                queued.append(r)
            elif res.duplicate_of:
                dups.append((r, res.duplicate_of))
            else:
                errors.append(f"{r.email}: {res.error}")

        if dups:
            lines = "\n".join(describe(d) for _, d in dups[:10])
            more = f"\n…and {len(dups) - 10} more" if len(dups) > 10 else ""
            again = rumps.alert(
                title="Already emailed" if len(dups) == 1 else f"{len(dups)} already emailed",
                message=f"{lines}{more}\n\nSend again anyway?",
                ok="Send again", cancel="Skip",
            )
            if again == 1:
                for r, _ in dups:
                    if self.mailer.enqueue(r, self.template_id, force=True).queued:
                        queued.append(r)

        if errors:
            rumps.alert("Some emails were not queued", "\n".join(errors[:10]))
        if queued:
            who = queued[0].email if len(queued) == 1 else f"{len(queued)} people"
            notify("Mailer", f"Queued {who}")
        self.refresh(None)

    def toggle_pause(self, _) -> None:
        self.mailer.set_paused(not self.mailer.paused)
        self.refresh(None)

    def open_dashboard(self, _) -> None:
        webbrowser.open(self.dashboard_url)

    def connect_gmail(self, _) -> None:
        def run():
            try:
                self.mailer.connect_gmail()
                notify("Mailer", "Gmail connected")
            except Exception as e:
                log.exception("Gmail connect failed")
                notify("Mailer: Gmail not connected", str(e)[:200])
        threading.Thread(target=run, daemon=True).start()

    def edit_config(self, _) -> None:
        if path := self.mailer.settings.config_path:
            subprocess.Popen(["open", "-t", str(path)])

    def open_templates(self, _) -> None:
        subprocess.Popen(["open", str(self.mailer.settings.templates_path)])

    def open_log(self, _) -> None:
        subprocess.Popen(["open", "-a", "Console", str(self.mailer.settings.data_path / "mailer.log")])

    def toggle_login(self, _) -> None:
        from . import launchd
        try:
            if launchd.PLIST.exists():
                launchd.uninstall(stop=False)  # don't stop the app we're running in
            else:
                launchd.install(Path(sys.argv[0]).resolve(), start_now=False)
        except Exception as e:
            rumps.alert("Couldn't change login item", str(e))
        self.login_item.state = int(launchd.PLIST.exists())

    # ---- live status ---------------------------------------------------------
    def refresh(self, _) -> None:
        try:
            s = self.mailer.stats()
        except Exception:
            log.exception("stats failed")
            return

        # Menu bar icon: one glyph, state shown by which glyph.
        if not s.gmail_connected:
            status, text = icons.STATUS_ATTENTION, f"{TEXT_ICON} !"
        elif s.paused:
            status, text = icons.STATUS_PAUSED, f"{TEXT_ICON} ⏸"
        elif s.queued:
            status, text = icons.STATUS_QUEUED, f"{TEXT_ICON} {s.queued}"
        else:
            status, text = icons.STATUS_IDLE, TEXT_ICON
        if not self.use_icon:
            self.title = text
        elif status != self._status_icon:
            self._status_icon = status
            self.icon = self.icons[status]

        # Header: which account, or why nothing is sending.
        if s.transport == "dry_run":
            self.header.title = "Mailer  ·  Dry run, nothing is sent"
        elif s.gmail_connected:
            self.header.title = f"Mailer  ·  {self.mailer.settings.sender.email}"
        else:
            self.header.title = "Mailer  ·  Gmail disconnected"

        counts = f"{s.queued} queued  ·  {s.sent_today} of {s.daily_cap} sent today"
        self.queue_item.title = counts + (f"  ·  {s.failed} failed" if s.failed else "")

        if not s.gmail_connected:
            self.next_item.title = "Waiting for Gmail to reconnect"
        elif s.paused:
            self.next_item.title = "Paused, nothing will send"
        elif s.next_send_at:
            self.next_item.title = f"Next send {_when(s.next_send_at)}"
        else:
            self.next_item.title = "Nothing waiting to send"

        self.pause_item.title = "Resume Sending" if s.paused else "Pause Sending"
        self._set_icon(self.pause_item, icons.RESUME if s.paused else icons.PAUSE)

        if s.gmail_connected:
            self.account_item.title = "Reconnect Gmail…"
            self._set_icon(self.account_item, icons.ACCOUNT)
        else:
            self.account_item.title = "Connect Gmail…"
            self._set_icon(self.account_item, icons.ACCOUNT_WARN)

        from .launchd import PLIST
        self.login_item.state = int(PLIST.exists())
        self._refresh_recent()

    def _refresh_recent(self) -> None:
        records = self.mailer.history(limit=8)
        sig = [(r.id, r.status) for r in records]
        if sig == self._recent_sig:
            return  # rebuild only when something changed, so an open menu doesn't flicker
        self._recent_sig = sig
        if len(self.recent_menu):  # rumps can't clear a submenu that was never filled
            self.recent_menu.clear()
        if not records:
            self.recent_menu.add(rumps.MenuItem("Nothing sent yet"))
            return
        icon_for = {Status.SENT: icons.SENT, Status.FAILED: icons.FAILED,
                    Status.QUEUED: icons.WAITING, Status.SENDING: icons.SEND}
        for r in records:
            who = r.name or r.email
            title = f"{who}  ·  {r.company}" if r.company else who
            when = _when(r.sent_at or r.created_at)
            item = self._item(f"{title}    {when}", self.open_dashboard, icon_for.get(r.status, icons.FAILED))
            self.recent_menu.add(item)
        self.recent_menu.add(None)
        self.recent_menu.add(rumps.MenuItem("Show All in Dashboard…", callback=self.open_dashboard))


def on_result(rec: EmailRecord, result: SendResult) -> None:
    if result.needs_auth:
        notify("Mailer: Gmail disconnected",
               "Your emails are waiting. Click the Mailer icon → Connect Gmail… to resume.")
    elif result.ok:
        notify("Mailer", f"Sent to {rec.email}")
    elif result.offline:
        pass  # still queued; the worker keeps trying
    elif not result.retryable or rec.attempts >= MAX_ATTEMPTS:
        notify("Mailer: send failed", f"{rec.email}: {result.error}"[:200])


def hide_dock_icon() -> None:
    try:
        from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
        NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    except Exception:
        pass


def run_menubar(mailer: Mailer) -> None:
    from .dashboard.server import start_in_thread

    url = start_in_thread(mailer)
    worker = Worker(mailer, on_result=on_result)
    worker.start()
    hide_dock_icon()
    MailerApp(mailer, url).run()
    worker.stop()
