#!/usr/bin/env python3
"""Guess who each voice in a desktop meeting is, from the Google Meet transcript of the same call.

Meet knows who held the floor; Life Recorder only knows voice labels such as 14:00-B. For every meeting of
the day with a label nobody has settled, the Meet conference that overlaps it is looked up, and each label
is guessed to be whoever's transcript entries overlap its speech the longest. Guesses are stored with
guessed=1, so they show with (?), and a name fixed on the phone or Mac is never touched.

Meet only has entries when someone in the call turned on transcription or Gemini notes. The token comes
from gog, signed in with the Meet scope and with the Meet REST API enabled in its Cloud project.

Usage: meet_names.py --account EMAIL [--data-dir DIR] [YYYY-MM-DD ...]   (default: today)
"""
import argparse
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request

API = "https://meet.googleapis.com/v2/"


def vote(turns, entries, exclude=()) -> dict:
    """Each label's likeliest person: whose entries overlap its speech the longest.

    turns are (label, start, end) and entries (person, start, end), all in unix seconds.
    """
    seconds = {}
    for label, a, b in turns:
        for person, c, d in entries:
            if person not in exclude and min(b, d) > max(a, c):
                people = seconds.setdefault(label, {})
                people[person] = people.get(person, 0.0) + min(b, d) - max(a, c)
    return {label: max(people, key=people.get) for label, people in seconds.items()}


def unix(stamp: str) -> float:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def access_token(account: str) -> tuple[str, str]:
    """A Meet access token and the account's Google user id, borrowed from gog."""
    with tempfile.TemporaryDirectory() as work:  # Private (0700) and gone on return: the export holds secrets.
        path = Path(work) / "token.json"

        def export():
            path.unlink(missing_ok=True)  # gog won't overwrite a file.
            subprocess.run(["gog", "auth", "tokens", "export", account, "--out", str(path)],
                           check=True, capture_output=True, timeout=60)
            return json.loads(path.read_text())

        token = export()
        if unix(token["access_token_expires_at"]) < time.time() + 300:
            # gog refreshes and stores the token on any Meet call; this space doesn't exist, so it only 404s.
            subprocess.run(["gog", "-a", account, "-j", "meet", "get", "spaces/AAAAAAAAAAAA"],
                           capture_output=True, timeout=60)
            token = export()
        return token["access_token"], token["subject"]


def fetch(token: str, path: str, key: str, **params) -> list:
    """Every item of a paged Meet API list."""
    items, page = [], None
    while True:
        query = urllib.parse.urlencode({**params, **({"pageToken": page} if page else {})})
        request = urllib.request.Request(f"{API}{path}?{query}", headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(request, timeout=30) as response:
            body = json.load(response)
        items += body.get(key, [])
        page = body.get("nextPageToken")
        if not page:
            return items


def name_meeting(db, token: str, me: str, meeting: str) -> bool:
    """Store Meet's guesses for one meeting; True once its call had a finished transcript."""
    turns = db.execute("SELECT label,start,end FROM turns WHERE meeting=?", (meeting,)).fetchall()
    if not turns:
        return False
    first, last = min(t[1] for t in turns), max(t[2] for t in turns)
    calls = [c for c in fetch(token, "conferenceRecords", "conferenceRecords",
                              filter=f'start_time<="{iso(last)}" AND end_time>="{iso(first)}"') if c.get("endTime")]
    if not calls:
        return False
    call = max(calls, key=lambda c: min(last, unix(c["endTime"])) - max(first, unix(c["startTime"])))["name"]
    entries = []
    for transcript in fetch(token, f"{call}/transcripts", "transcripts"):
        entries += [(e["participant"], unix(e["startTime"]), unix(e["endTime"]))
                    for e in fetch(token, f"{transcript['name']}/entries", "transcriptEntries", pageSize=100)]
    if not entries:
        return False
    people, myself = {}, set()
    for p in fetch(token, f"{call}/participants", "participants", pageSize=100):
        user = p.get("signedinUser") or p.get("anonymousUser") or p.get("phoneUser") or {}
        people[p["name"]] = user.get("displayName", "")
        if user.get("user") == f"users/{me}":
            myself.add(p["name"])  # The user is 我 on the microphone channel, never a call voice.
    for label, person in vote(turns, entries, exclude=myself).items():
        if people.get(person):
            db.execute("UPDATE speakers SET name=? WHERE meeting=? AND label=? AND guessed=1",
                       (people[person], meeting, label))
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--account", required=True, help="Google account gog is signed in to")
    parser.add_argument("--data-dir", type=Path, default=Path.home() / ".local/share/life-recorder")
    parser.add_argument("days", nargs="*", default=[date.today().isoformat()])
    args = parser.parse_args()
    with sqlite3.connect(args.data_dir / "inbox.sqlite3", timeout=30) as db:
        db.execute("CREATE TABLE IF NOT EXISTS meet_named (meeting TEXT PRIMARY KEY)")
        meetings = [row[0] for row in db.execute(
            f"SELECT DISTINCT meeting FROM speakers WHERE guessed=1 AND day IN ({','.join('?' * len(args.days))})"
            " AND meeting IN (SELECT meeting FROM turns) AND meeting NOT IN (SELECT meeting FROM meet_named)"
            " ORDER BY meeting", args.days)]
        if not meetings:
            return
        token, me = access_token(args.account)
        for meeting in meetings:
            if name_meeting(db, token, me, meeting):
                db.execute("INSERT OR IGNORE INTO meet_named VALUES (?)", (meeting,))
                print(f"named the voices of {meeting} from its Meet transcript")


if __name__ == "__main__":
    main()
