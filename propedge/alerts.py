"""Alerts for new MONEY MAKERS, sent from the GitHub Action.

Turn them on by adding a repository secret (Settings -> Secrets and variables -> Actions):
  DISCORD_WEBHOOK_URL   a Discord channel webhook URL (Channel settings -> Integrations -> Webhooks)
  NTFY_TOPIC            any hard-to-guess topic name; install the ntfy app (ntfy.sh) and subscribe
                        to the same topic to get phone notifications. Free, no account.
With neither set, nothing is sent.
"""
from __future__ import annotations

import os
import sys

import requests


def site_url() -> str:
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repo:
        owner, name = repo.split("/", 1)
        return f"https://{owner.lower()}.github.io/{name}/#mm"
    return ""


def describe(p: dict, labels: dict) -> str:
    side = "OVER" if p["side"] == "YES" else "UNDER"
    stat = labels.get(p["league"], {}).get(p["stat"], p["stat"])
    line = f"{p['line']:g}"
    venue = "Kalshi" if p["venue"] == "kalshi" else "Polymarket"
    win = f"{100 * p['p_adj']:.0f}%" if p.get("p_adj") is not None else "?"
    edge = f"+{100 * p['cons_edge']:.1f}¢" if p.get("cons_edge") is not None else ""
    return (f"{p['player']} {side} {line} {stat} — {p['league'].upper()} {p.get('date', '')[5:]} · "
            f"{venue} {p['side']} {round(100 * p['cost'])}¢ · win chance {win} · edge {edge}")


def send(new_picks: list[dict], labels: dict) -> int:
    """Post one message listing the new picks. Returns how many channels it was sent to."""
    if not new_picks:
        return 0
    url = site_url()
    title = f"{len(new_picks)} new MONEY MAKER{'s' if len(new_picks) > 1 else ''}"
    body = "\n".join("• " + describe(p, labels) for p in new_picks)
    sent = 0
    hook = os.environ.get("DISCORD_WEBHOOK_URL")
    if hook:
        try:
            r = requests.post(hook, json={"content": f"**{title}**\n{body}" + (f"\n{url}" if url else "")}, timeout=15)
            r.raise_for_status()
            sent += 1
        except requests.RequestException as e:
            print(f"warning: Discord alert failed: {e}", file=sys.stderr)
    topic = os.environ.get("NTFY_TOPIC")
    if topic:
        headers = {"Title": title, "Tags": "moneybag"}
        if url:
            headers["Click"] = url
        try:
            r = requests.post(f"https://ntfy.sh/{topic}", data=body.encode(), headers=headers, timeout=15)
            r.raise_for_status()
            sent += 1
        except requests.RequestException as e:
            print(f"warning: ntfy alert failed: {e}", file=sys.stderr)
    return sent
