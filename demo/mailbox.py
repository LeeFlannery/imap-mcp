"""Writes the demo's made-up mail as Maildir folders for Dovecot to serve.

Every person, company and address is invented, on the reserved .example domain.
Dates are relative to the start, so the inbox always looks recent.
"""

from __future__ import annotations

import datetime as dt
import sys
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path
from typing import NamedTuple

ME = "Robin Hale <robin@hale.example>"
WORK = "Robin Hale <robin@tidewater-maps.example>"
SAM = "Sam Okafor <sam@okafor-lettings.example>"
PRIYA = "Priya Nair <priya@tidewater-maps.example>"
JONAS = "Jonas Lind <jonas@tidewater-maps.example>"
HOSTING = "Cobalt Hosting <billing@cobalt-hosting.example>"

PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"  # noqa: E501
CSV = b"tile,requests,errors\n12/1204/1539,48210,3\n12/1205/1539,39877,0\n12/1206/1540,28114,41\n"


class Mail(NamedTuple):
    folder: str  # "" is INBOX
    days_ago: float
    sender: str
    to: str
    subject: str
    body: str
    unread: bool = False
    attachment: tuple[str, str, bytes] | None = None  # file name, content type, data
    html: bool = False


PERSONAL = [
    Mail("", 0.1, "Ferry Alerts <alerts@harbor-ferry.example>", ME, "Evening sailings running late",
         "The 17:40 and 18:20 sailings are running about 25 minutes late because of fog.\n\n"
         "The 19:00 is on time so far.", unread=True),
    Mail("", 0.4, SAM, ME, "Re: Lease renewal for Unit 4",
         "Hi Robin,\n\nThanks, that works. Twelve months from February 1 at the same rent. I'll "
         "send the paperwork on Friday.\n\nCan you confirm the spare key count? I have two on "
         "my list.\n\nSam", unread=True),
    Mail("", 1.2, "Public Library <notices@millbrook-library.example>", ME,
         "Your hold is ready to collect",
         "\"The Mapmaker's Winter\" is on the hold shelf until the end of next week."),
    Mail("", 1.8, "Dana Hale <dana@hale.example>", ME, "Sunday dinner",
         "Are you still good for Sunday? Bring the big pan if you can find it.\n\nDana",
         unread=True),
    Mail("", 3.1, HOSTING, ME, "Invoice 20418 for your personal site",
         "Your invoice is attached.\n\nPlan: Small site\nTotal: $12.00\nPaid by card ending 0000.",
         attachment=("invoice-20418.pdf", "application/pdf", PDF)),
    Mail("", 4.5, "Ridge Cycling Club <news@ridge-cycling.example>", ME, "January rides",
         "<h1>January rides</h1><p>Three routes this month, all under <b>40 km</b>.</p>"
         "<ul><li>Lighthouse loop</li><li>Quarry road</li><li>River path</li></ul>", html=True),
    Mail("", 6.0, SAM, ME, "Lease renewal for Unit 4",
         "Hi Robin,\n\nYour lease ends on January 31. Do you want to renew for another year? The "
         "rent stays the same if you let me know by the end of the month.\n\nSam"),
    Mail("", 9.3, "Dr. Elm Dental <hello@elm-dental.example>", ME, "Time for a check-up",
         "It has been six months since your last visit. Call us to pick a time."),
    Mail("Sent", 5.2, ME, SAM, "Re: Lease renewal for Unit 4",
         "Hi Sam,\n\nYes please, another twelve months at the same rent.\n\nRobin"),
    Mail("Sent", 1.5, ME, "Dana Hale <dana@hale.example>", "Re: Winter coats",
         "The blue one is yours. I'll drop it off."),
    Mail("Archive", 34, HOSTING, ME, "Invoice 20377 for your personal site",
         "Your invoice is attached.\n\nPlan: Small site\nTotal: $12.00\nPaid by card ending 0000.",
         attachment=("invoice-20377.pdf", "application/pdf", PDF)),
    Mail("Archive", 61, "Harbor Ferry <tickets@harbor-ferry.example>", ME,
         "Your 10-trip pass receipt", "10-trip pass: $38.50. Valid for one year."),
    Mail("Trash", 12, "Prize Desk <winner@prizes.example>", ME, "You have been selected",
         "Reply within 24 hours to claim your invoice credit."),
]  # fmt: skip

WORK_MAIL = [
    Mail("", 0.2, PRIYA, WORK, "Tile errors since this morning",
         "Morning,\n\nWe're seeing 5xx on a handful of tiles, mostly 12/1206/1540. Numbers "
         "attached. It started right after the 09:15 deploy, so I'd look at the cache change "
         "first.\n\nPriya", unread=True, attachment=("tile-errors.csv", "text/csv", CSV)),
    Mail("", 0.9, JONAS, WORK, "Coastline release notes, second draft",
         "Second draft is in the shared folder. The one thing I'm unsure about is whether to "
         "mention the old projection. Could you read that section before Thursday?\n\nJonas",
         unread=True),
    Mail("", 1.6, HOSTING, WORK, "Invoice 88120 for Tidewater Maps",
         "Your invoice is attached.\n\nTile servers: $412.00\nObject storage: $57.30\n"
         "Total: $469.30\n\nDue in 14 days.",
         attachment=("invoice-88120.pdf", "application/pdf", PDF)),
    Mail("", 2.4, "Build Bot <ci@tidewater-maps.example>", WORK, "main is green again",
         "The build on main passed after 2 failures. 1,204 tests, 6 min 11 s."),
    Mail("", 3.7, "Café Noir <bonjour@cafe-noir.example>", WORK, "Team lunch: menu for Friday",
         "Bonjour Robin,\n\nThe set menu is soup, tart and coffee. Eight people at 12:30.\n\n"
         "Café Noir"),
    Mail("", 7.8, PRIYA, WORK, "On-call swap?",
         "Could you take my on-call on the 3rd? I can take your week after."),
    Mail("Sent", 7.5, WORK, PRIYA, "Re: On-call swap?", "Yes, no problem. I've updated the rota."),
    Mail("Sent", 1.4, WORK, "Accounts <accounts@tidewater-maps.example>", "Fwd: Invoice 88120",
         "One to pay please. It's within the hosting budget."),
    Mail("Archive", 29, HOSTING, WORK, "Invoice 87544 for Tidewater Maps",
         "Your invoice is attached.\n\nTotal: $455.10\n\nPaid.",
         attachment=("invoice-87544.pdf", "application/pdf", PDF)),
    Mail("Archive", 45, JONAS, WORK, "Projection decision",
         "Writing it down so we stop asking: new tiles use Web Mercator, and the old projection "
         "stays available until June."),
]  # fmt: skip

# Not one of imap-mcp's accounts. The read-only check writes here through a
# normal, writable connection, to show that the same command does work there.
CONTROL = [Mail("", 1, ME, ME, "Control message", "The read-only check flags and unflags this.")]

MAILBOXES = {
    "hale.example/robin": PERSONAL,
    "tidewater-maps.example/robin": WORK_MAIL,
    "control.example/robin": CONTROL,
}


def message(mail: Mail, now: dt.datetime, number: int, owner: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = mail.sender
    msg["To"] = mail.to
    msg["Subject"] = mail.subject
    msg["Date"] = format_datetime(now - dt.timedelta(days=mail.days_ago))
    msg["Message-ID"] = f"<{number}@{owner.split('/')[0]}>"
    msg.set_content(mail.body, subtype="html" if mail.html else "plain")
    if mail.attachment:
        name, content_type, data = mail.attachment
        maintype, subtype = content_type.split("/")
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return msg


def write(root: Path, now: dt.datetime) -> None:
    for owner, mails in MAILBOXES.items():
        # Oldest first, so ids rise with the date as they do in a real mailbox.
        for number, mail in enumerate(sorted(mails, key=lambda m: -m.days_ago), 1):
            folder = root / owner / (f".{mail.folder}" if mail.folder else "")
            for sub in ("cur", "new", "tmp"):
                (folder / sub).mkdir(parents=True, exist_ok=True)
            sent = int((now - dt.timedelta(days=mail.days_ago)).timestamp())
            path = folder / "cur" / f"{sent}.{number}.demo:2,{'' if mail.unread else 'S'}"
            path.write_bytes(message(mail, now, number, owner).as_bytes())


if __name__ == "__main__":
    write(Path(sys.argv[1]), dt.datetime.now(dt.UTC))
