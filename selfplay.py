#!/usr/bin/env python3
"""
Runs two Foul Play bots against each other on a LOCAL Pokemon Showdown server.

Bot A sits in accept_challenge mode, bot B challenges A, repeatedly.
Run from the foul-play repo root (where run.py lives), inside its venv.

The FLAG_* constants match `python run.py --help`.
Set FP_LOG_DATA=1 to have each bot write per-turn MCTS records
(state, visit-count policy, chosen move) to selfplay_data/.

The server runs on --port (default 8003, away from a Showdown server
you may already run on 8000). Only ever point this at a local server.
"""
import argparse
import asyncio
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

# ---- flags as foul-play spells them (checked against `python run.py --help`) ----
FLAG_URI = "--websocket-uri"
FLAG_USER = "--ps-username"
FLAG_MODE = "--bot-mode"
FLAG_FORMAT = "--pokemon-format"
FLAG_TEAM = "--team-name"
FLAG_TARGET = "--user-to-challenge"
FLAG_COUNT = "--run-count"
FLAG_LOG_LEVEL = "--log-level"
MODE_ACCEPT = "accept_challenge"
MODE_CHALLENGE = "challenge_user"


def run_local_bot():
    """`selfplay.py _bot <run.py args>`: run one Foul Play bot whose login
    stays on the local --no-security server. Stock foul-play logs in through
    play.pokemonshowdown.com even when the websocket is local; this replaces
    that with a plain /trn, so nothing is sent off this machine."""
    from fp.main import run_foul_play
    from fp.websocket_client import PSWebsocketClient

    async def local_login(self):
        await self.get_id_and_challstr()
        await self.send_message("", ["/trn " + self.username])
        await asyncio.sleep(1)
        return self.username

    PSWebsocketClient.login = local_login
    sys.argv = ["run.py"] + sys.argv[2:]
    asyncio.run(run_foul_play())


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def ws_uri(port: int) -> str:
    return f"ws://localhost:{port}/showdown/websocket"


def start_server(server_dir: Path, log_dir: Path, port: int):
    """Start a local Showdown server unless something already listens on port."""
    if port_open(port):
        print(f"[server] already running on :{port}")
        return None
    log = open(log_dir / "server.log", "w")
    proc = subprocess.Popen(
        ["node", "pokemon-showdown", "start", str(port), "--no-security"],
        cwd=server_dir, stdout=log, stderr=subprocess.STDOUT,
    )
    for _ in range(60):
        if port_open(port):
            print("[server] up")
            return proc
        time.sleep(1)
    proc.terminate()
    sys.exit("[server] did not come up; check selfplay_logs/server.log")


def spawn_bot(name, mode, fmt, team, games, log_dir, port, log_level,
              target=None):
    cmd = [
        sys.executable, str(Path(__file__).resolve()), "_bot",
        FLAG_URI, ws_uri(port),
        FLAG_USER, name,
        FLAG_MODE, mode,
        FLAG_FORMAT, fmt,
        FLAG_COUNT, str(games),
        FLAG_LOG_LEVEL, log_level,
    ]
    if team:
        cmd += [FLAG_TEAM, team]
    if target:
        cmd += [FLAG_TARGET, target]
    log = open(log_dir / f"{name}.log", "w")
    print("[bot]", " ".join(cmd))
    return subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)


def default_team(fmt: str):
    """foul-play falls back to a team folder named after the format
    ("gen9ou"), but its bundled teams live in gen9/ou/. Use that if present."""
    m = re.fullmatch(r"(gen\d+)(\w+)", fmt)
    if m and (Path("fp/teams/teams") / m[1] / m[2]).is_dir():
        return f"{m[1]}/{m[2]}"
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server-dir", default="../pokemon-showdown",
                    help="path to a cloned smogon/pokemon-showdown")
    ap.add_argument("--port", type=int, default=8003,
                    help="local Showdown port (started if nothing listens)")
    ap.add_argument("--log-level", default="INFO",
                    help="bot log level (foul-play's DEBUG default is very large)")
    ap.add_argument("--format", default="gen9ou")
    ap.add_argument("--team-a", default=None, help="team name for bot A")
    ap.add_argument("--team-b", default=None, help="team name for bot B")
    ap.add_argument("--games", type=int, default=50, help="games per round")
    ap.add_argument("--rounds", type=int, default=1,
                    help="bots are restarted each round to avoid state leaks")
    args = ap.parse_args()

    args.team_a = args.team_a or default_team(args.format)
    args.team_b = args.team_b or default_team(args.format)

    log_dir = Path("selfplay_logs")
    log_dir.mkdir(exist_ok=True)
    server = start_server(Path(args.server_dir), log_dir, args.port)

    try:
        for r in range(args.rounds):
            print(f"[round {r + 1}/{args.rounds}]")
            a = spawn_bot(f"SPBotA{r}", MODE_ACCEPT, args.format,
                          args.team_a, args.games, log_dir,
                          args.port, args.log_level)
            time.sleep(5)  # let A log in before B challenges it
            b = spawn_bot(f"SPBotB{r}", MODE_CHALLENGE, args.format,
                          args.team_b, args.games, log_dir,
                          args.port, args.log_level, target=f"SPBotA{r}")
            b.wait()  # B exits after --run-count games
            a.send_signal(signal.SIGINT)
            try:
                a.wait(timeout=10)
            except subprocess.TimeoutExpired:
                a.kill()
    finally:
        if server:
            server.terminate()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "_bot":
        run_local_bot()
    else:
        main()
