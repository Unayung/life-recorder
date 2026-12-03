#!/usr/bin/env python3
"""Prepare private receiver credentials and a certificate-pinned iPhone pairing link."""
import argparse
import hashlib
import html
import json
import os
import plistlib
from pathlib import Path
import shlex
import shutil
import socket
import ssl
import subprocess
import sys
from urllib.parse import urlencode, urlparse

from receiver import Inbox, atomic_write

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--data-dir", type=Path, required=True)
parser.add_argument("--model", type=Path, required=True, help="GGML Whisper model, such as Breeze ASR 25")
parser.add_argument("--language", default="zh", help="Whisper language code, or auto")
parser.add_argument("--vad-model", type=Path, help="whisper.cpp Silero VAD model; skips silence")
parser.add_argument("--prompt", help="Vocabulary hint, such as names and technical terms")
parser.add_argument("--speaker-model", type=Path, help="3D-Speaker ONNX model; tells meeting voices apart")
parser.add_argument("--segmentation-model", type=Path, help="pyannote segmentation ONNX model, with --speaker-model")
parser.add_argument("--vocabulary", type=Path, help="Glossary file read before each clip; its 提示詞用 section is the prompt")
parser.add_argument("--timezone", help="IANA zone for transcript dates; defaults to this Mac's")
parser.add_argument("--url", help="Reachable HTTPS URL; defaults to this Mac's .local hostname")
parser.add_argument("--install-agent", action="store_true", help="Start the Mac receiver at login using launchd")
args = parser.parse_args()
whisper, ffmpeg = shutil.which("whisper-cli"), shutil.which("ffmpeg")
if not whisper or not ffmpeg:
    parser.error("Install whisper-cli and ffmpeg first: brew install whisper-cpp ffmpeg")
os.umask(0o077)
root = args.data_dir.resolve()
inbox = Inbox(root)
local_name = subprocess.check_output(["scutil", "--get", "LocalHostName"], text=True).strip() + ".local"
url = args.url or f"https://{local_name}:8765"
parsed = urlparse(url)
if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query:
    parser.error("--url must be an HTTPS address")
cert, key = root / "receiver.crt", root / "receiver.key"
if not cert.exists() or not key.exists():
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-sha256", "-days", "365",
                    "-subj", "/CN=Life Recorder", "-keyout", str(key), "-out", str(cert)],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest()
pair = "liferecorder://pair?" + urlencode({"url": url, "token": inbox.token, "pin": pin})
page = f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Pair Life Recorder</title><style>
body{{font:18px system-ui;max-width:640px;margin:60px auto;padding:24px;line-height:1.55;background:#faf9f6;color:#202028}}
a{{display:inline-block;padding:14px 24px;background:#5145cd;color:white;border-radius:12px;text-decoration:none}}
code{{overflow-wrap:anywhere;font-size:14px}}dt{{margin-top:20px;color:#666}}dd{{margin:4px 0}}</style>
<h1>Pair your iPhone</h1><p>Install Life Recorder, then open this private page on your iPhone and tap below.</p>
<a href="{html.escape(pair, quote=True)}">Pair Life Recorder</a>
<p>On the same Wi-Fi, this Mac must be awake. For cellular uploads, use a private VPN address and regenerate this page with <code>--url</code>.</p>
<details><summary>Enter settings manually</summary><dl>
<dt>Receiver</dt><dd><code>{html.escape(url)}</code></dd>
<dt>Pairing token</dt><dd><code>{html.escape(inbox.token)}</code></dd>
<dt>Certificate fingerprint</dt><dd><code>{pin}</code></dd></dl></details>
<p>This page contains your private pairing credential. Keep it private.</p>"""
atomic_write(root / "pairing.html", page.encode())
command = [sys.executable, str(Path(__file__).with_name("receiver.py").resolve()),
           "--data-dir", str(root), "--host", "0.0.0.0", "--port", str(parsed.port or 443),
           "--cert", str(cert), "--key", str(key), "--model", str(args.model.resolve()),
           "--language", args.language, "--whisper", whisper, "--ffmpeg", ffmpeg]
if args.vad_model:
    command += ["--vad-model", str(args.vad_model.resolve())]
if args.prompt:
    command += ["--prompt", args.prompt]
if args.speaker_model and args.segmentation_model:
    command += ["--speaker-model", str(args.speaker_model.resolve()),
                "--segmentation-model", str(args.segmentation_model.resolve())]
if args.vocabulary:
    command += ["--vocabulary", str(args.vocabulary.resolve())]
if args.timezone:
    command += ["--timezone", args.timezone]
atomic_write(root / "start-receiver.command", ("#!/bin/zsh\nexec " + shlex.join(command) + "\n").encode())
os.chmod(root / "start-receiver.command", 0o700)
atomic_write(root / "launch-arguments.json", json.dumps(command).encode())
if args.install_agent:
    agents = Path.home() / "Library" / "LaunchAgents"
    agents.mkdir(parents=True, exist_ok=True)
    agent = agents / "com.unayung.life-recorder.receiver.plist"
    payload = {"Label": "com.unayung.life-recorder.receiver", "ProgramArguments": command,
               "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10,
               "WorkingDirectory": str(root), "Umask": 0o077,
               "StandardOutPath": str(root / "receiver.log"), "StandardErrorPath": str(root / "receiver-error.log")}
    if agent.exists():
        existing = plistlib.loads(agent.read_bytes())
        if existing.get("ProgramArguments") != command:
            parser.error("A different receiver agent already exists; it was not modified")
    else:
        atomic_write(agent, plistlib.dumps(payload))
    domain = f"gui/{os.getuid()}"
    running = subprocess.run(["launchctl", "print", domain + "/com.unayung.life-recorder.receiver"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if running.returncode != 0:
        subprocess.run(["launchctl", "bootstrap", domain, str(agent)], check=True)
    subprocess.run(["launchctl", "kickstart", domain + "/com.unayung.life-recorder.receiver"], check=True)
    print("Mac receiver configured to start at login.")
print(f"Receiver prepared: {url}")
print(f"Private pairing page: {root / 'pairing.html'}")
print(f"Start script: {root / 'start-receiver.command'}")
print("No credentials have been printed. Nothing has been made publicly reachable.")
