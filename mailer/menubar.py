"""The ✉ icon in the macOS menu bar.

Copy an address anywhere, click ✉ → "Send…": the dialog opens already filled
with what you copied (plus a guessed name and company you can fix). Press
Queue and the worker sends it as soon as the throttle allows."""
from __future__ import annotations

import logging
import subprocess
import threading
import webbrowser

import rumps

from .models import EmailRecord, SendResult, Status
from .parsing import format_line, parse_text
from .service import MAX_ATTEMPTS, Mailer
from .worker import Worker

log = logging.getLogger(__name__)

ICON = "✉"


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


class MailerApp(rumps.App):
    def __init__(self, mailer: Mailer, dashboard_url: str):
        super().__init__("Mailer", title=ICON, quit_button=None)
        self.mailer = mailer
        self.dashboard_url = dashboard_url
        self.template_id = mailer.store.get_flag("menubar_template", mailer.settings.default_template)

        self.status_item = rumps.MenuItem("…")
        self.next_item = rumps.MenuItem("")
        self.pause_item = rumps.MenuItem("Pause sending", callback=self.toggle_pause)
        self.template_menu = rumps.MenuItem("Template")
        self._build_template_menu()

        self.menu = [
            rumps.MenuItem("Send…", callback=self.send_dialog, key="n"),
            None,
            self.template_menu,
            self.status_item,
            self.next_item,
            self.pause_item,
            None,
            rumps.MenuItem("Open Dashboard", callback=self.open_dashboard, key="d"),
            rumps.MenuItem("Connect Gmail…", callback=self.connect_gmail),
            rumps.MenuItem("Edit config", callback=self.edit_config),
            rumps.MenuItem("Open templates folder", callback=self.open_templates),
            None,
            rumps.MenuItem("Quit Mailer", callback=lambda _: rumps.quit_application(), key="q"),
        ]
        self.timer = rumps.Timer(self.refresh, 3)
        self.timer.start()
        self.refresh(None)

    # ---- menu building -----------------------------------------------------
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

    # ---- callbacks ---------------------------------------------------------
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

    # ---- live status -------------------------------------------------------
    def refresh(self, _) -> None:
        try:
            s = self.mailer.stats()
        except Exception:
            log.exception("stats failed")
            return
        if not s.gmail_connected:
            self.title = f"{ICON} !"
        elif s.paused:
            self.title = f"{ICON} ⏸"
        elif s.queued:
            self.title = f"{ICON} {s.queued}"
        else:
            self.title = ICON
        self.status_item.title = f"Queued {s.queued}  ·  Sent today {s.sent_today}/{s.daily_cap}" + (
            f"  ·  Failed {s.failed}" if s.failed else "")
        if not s.gmail_connected:
            self.next_item.title = "Gmail disconnected: click Connect Gmail…"
        elif s.paused:
            self.next_item.title = "Sending paused"
        elif s.next_send_at:
            self.next_item.title = "Next send " + s.next_send_at.astimezone().strftime("%a %H:%M")
        else:
            self.next_item.title = "Queue empty"
        self.pause_item.state = int(s.paused)


def on_result(rec: EmailRecord, result: SendResult) -> None:
    if result.needs_auth:
        notify("Mailer: Gmail disconnected",
               "Your emails are waiting. Click ✉ → Connect Gmail… to resume.")
    elif result.ok:
        notify("Mailer", f"Sent to {rec.email}")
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
