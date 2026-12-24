"""Thin, fast UCI clients (lc0 policy + Stockfish) and the move filter shared by encoder and decoder.

Plain subprocess pipes instead of python-chess's SimpleEngine: lower per-move overhead and no
background threads, so ProcessPoolExecutor workers can exit cleanly.
"""
import atexit
import math
import re
import subprocess

import chess

_P_RE = re.compile(r"^info string (\S+)\s.*?\(P:\s*([\d.]+)%\)")
MIN_PROB = 4.0


class _Uci:
    def __init__(self, args):
        self.p = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1 << 16,
        )
        atexit.register(self.quit)
        self._send("uci\n")
        self._wait_for("uciok")

    def _send(self, text):
        self.p.stdin.write(text)
        self.p.stdin.flush()

    def _readline(self):
        line = self.p.stdout.readline()
        if not line:
            raise RuntimeError("engine process exited unexpectedly")
        return line

    def _wait_for(self, token):
        while True:
            line = self._readline()
            if line.startswith(token):
                return line

    def ready(self):
        self._send("isready\n")
        self._wait_for("readyok")

    @staticmethod
    def _position(moves_uci):
        return "position startpos moves " + " ".join(moves_uci) if moves_uci else "position startpos"

    def quit(self):
        if self.p.poll() is not None:
            return
        try:
            self._send("quit\n")
            self.p.wait(timeout=3)
        except Exception:
            self.p.kill()


class Lc0(_Uci):
    def __init__(self, exe, weights):
        super().__init__([
            exe,
            f"--weights={weights}",
            "--backend=cuda-auto",
            "--minibatch-size=1",
            "--nncache=0",
            "--verbose-move-stats",
        ])
        self.ready()

    def policy(self, moves_uci):
        """Raw policy (percent per UCI move) for the position after `moves_uci` from startpos."""
        self._send(self._position(moves_uci) + "\ngo nodes 1\n")
        policy = {}
        while True:
            line = self._readline()
            if line.startswith("info string"):
                m = _P_RE.match(line)
                if m:
                    policy[m.group(1)] = float(m.group(2))
            elif line.startswith("bestmove"):
                return policy

    def policies(self, moves_lists):
        # lc0 drops queued `go` commands, so requests run one at a time.
        return [self.policy(m) for m in moves_lists]


class Stockfish(_Uci):
    def __init__(self, exe, threads=1, hash_mb=16):
        super().__init__([exe])
        self._send(f"setoption name Threads value {threads}\nsetoption name Hash value {hash_mb}\n")
        self.ready()

    def best_move(self, moves_uci, depth):
        self._send(self._position(moves_uci) + f"\ngo depth {depth}\n")
        return chess.Move.from_uci(self._wait_for("bestmove").split()[1])


def filter_moves(board, policy):
    """Deterministic candidate list (power-of-two size, best first). Same rule for encode and decode."""
    legal = list(board.legal_moves)
    if len(legal) <= 1:
        return legal
    scored = [(policy.get(m.uci(), 0.0), m.uci(), m) for m in legal]
    scored.sort(key=lambda x: (-x[0], x[1]))
    candidates = [s for s in scored if s[0] >= MIN_PROB] or scored[:1]
    usable = 1 << int(math.log2(len(candidates)))
    return [c[2] for c in candidates[:usable]]
