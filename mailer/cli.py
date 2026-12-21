"""`mailer` command line. `mailer run` starts the menu bar app."""
from __future__ import annotations

import fcntl
import logging
import sys
from pathlib import Path
from typing import Optional

import typer

from .models import Status

app = typer.Typer(help="Paste an address, send a templated email with your resume.", no_args_is_help=True,
                  add_completion=False)


def _mailer():
    from .service import Mailer
    try:
        m = Mailer()
    except FileNotFoundError as e:
        typer.secho(str(e), fg="red")
        raise typer.Exit(1)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(m.settings.data_path / "mailer.log")],
    )
    return m


def _single_instance(m) -> object:
    """Only one process may run the sending worker, or emails could go out twice."""
    lock = open(m.settings.data_path / "mailer.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        typer.secho("Mailer is already running (look for ✉ in the menu bar).", fg="yellow")
        raise typer.Exit(1)
    return lock


@app.command()
def run():
    """Start the menu bar app (with the sender and dashboard)."""
    m = _mailer()
    _lock = _single_instance(m)  # noqa: F841 - held for the life of the process
    from .menubar import run_menubar
    run_menubar(m)


@app.command()
def serve():
    """Run the sender and dashboard without the menu bar (headless)."""
    import time
    m = _mailer()
    _lock = _single_instance(m)  # noqa: F841
    from .dashboard.server import start_in_thread
    from .worker import Worker
    url = start_in_thread(m)
    Worker(m).start()
    typer.echo(f"Dashboard: {url}  (Ctrl+C to stop)")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


@app.command()
def auth():
    """Connect your Gmail account (opens the browser once)."""
    m = _mailer()
    try:
        m.connect_gmail()
    except Exception as e:
        typer.secho(str(e), fg="red")
        raise typer.Exit(1)
    typer.secho(f"Connected. Token saved to {m.settings.token_path}", fg="green")


def _print_results(results) -> None:
    for r in results:
        if r.queued:
            typer.secho(f"  queued     {r.recipient.email}  ({r.recipient.name or '-'}, {r.recipient.company or '-'})", fg="green")
        elif r.duplicate_of:
            d = r.duplicate_of
            when = (d.sent_at or d.created_at).astimezone().strftime("%d %b %Y")
            typer.secho(f"  duplicate  {r.recipient.email}  already {d.status} {when}; use --force to send again", fg="yellow")
        else:
            typer.secho(f"  error      {r.recipient.email}  {r.error}", fg="red")


@app.command()
def add(text: str = typer.Argument(..., help='e.g. "jane@acme.com, Jane Doe, Acme"'),
        template: Optional[str] = typer.Option(None, "--template", "-t"),
        force: bool = typer.Option(False, "--force", help="Send even if already emailed")):
    """Queue one or more addresses. The running app sends them."""
    _print_results(_mailer().enqueue_text(text, template, force=force))


@app.command("import")
def import_csv(path: Path,
               template: Optional[str] = typer.Option(None, "--template", "-t"),
               campaign: Optional[str] = typer.Option(None, "--campaign", "-c"),
               force: bool = typer.Option(False, "--force")):
    """Queue everyone in a CSV (columns: email, name, company)."""
    m = _mailer()
    try:
        results = m.enqueue_csv(path.read_text(), template, campaign or path.stem, force)
    except ValueError as e:
        typer.secho(str(e), fg="red")
        raise typer.Exit(1)
    _print_results(results)
    typer.echo(f"{sum(r.queued for r in results)} of {len(results)} queued.")


@app.command()
def preview(email: str, template: Optional[str] = typer.Option(None, "--template", "-t")):
    """Show the email that would be sent, without sending it."""
    from .content import TemplateError
    from .parsing import parse_text
    m = _mailer()
    recipients = parse_text(email)
    if not recipients:
        typer.secho("No email address found", fg="red")
        raise typer.Exit(1)
    try:
        c = m.preview(recipients[0], template)
    except TemplateError as e:
        typer.secho(str(e), fg="red")
        raise typer.Exit(1)
    typer.echo(f"To:       {recipients[0].name or ''} <{recipients[0].email}>")
    typer.echo(f"Subject:  {c.subject}")
    typer.echo(f"Attached: {', '.join(p.name for p in c.attachments) or 'nothing'}\n")
    typer.echo(c.body_text)


@app.command("list")
def list_cmd(status: Optional[Status] = typer.Option(None, "--status", "-s"),
             limit: int = typer.Option(30, "--limit", "-n")):
    """Show recent emails."""
    for r in _mailer().history(status, limit=limit):
        when = (r.sent_at or r.created_at).astimezone().strftime("%d %b %H:%M")
        typer.echo(f"#{r.id:<5} {r.status:<9} {when}  {r.email:<35} {r.template}")


@app.command()
def templates():
    """List available templates."""
    m = _mailer()
    for t in m.templates():
        mark = "*" if t.id == m.settings.default_template else " "
        typer.echo(f"{mark} {t.id:<22} {t.title}")


@app.command("install-login-item")
def install_login_item():
    """Start the menu bar app automatically when you log in."""
    from .launchd import install
    typer.echo(install(Path(sys.argv[0]).resolve()))


@app.command("uninstall-login-item")
def uninstall_login_item():
    """Stop starting the app at login."""
    from .launchd import uninstall
    typer.echo(uninstall())


if __name__ == "__main__":
    app()
