"""Generate verified Arimaa puzzles from an Abstract Play state export."""

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import date
import json
import math
from pathlib import Path
import random
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import UUID


SQUARES = tuple(f"{file}{rank}" for rank in range(8, 0, -1) for file in "abcdefgh")
INDEX = {square: index for index, square in enumerate(SQUARES)}
TRAPS = {"c3", "f3", "c6", "f6"}
CAPACITY = dict(zip("EMHDCR", (1, 1, 2, 2, 2, 8)))
PIECE_BIAS = dict.fromkeys("EMHDCRemhdcr", 1)
TARGETS = {"uwi2": 3, "uwi3": 5, "uwi4": 7}


def neighbours(square):
    file, rank = square
    for df, dr in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        candidate = f"{chr(ord(file) + df)}{int(rank) + dr}"
        if candidate in INDEX:
            yield INDEX[candidate]


TRAP_NEIGHBOURS = {INDEX[square]: tuple(neighbours(square)) for square in TRAPS}


def valid_board(board):
    counts = Counter(board)
    if any(counts[piece] > capacity or counts[piece.lower()] > capacity
           for piece, capacity in CAPACITY.items()):
        return False
    if not counts["R"] or not counts["r"] or "R" in board[:8] or "r" in board[-8:]:
        return False
    return all(board[trap] == "." or any(
        board[adj] != "." and board[adj].isupper() == board[trap].isupper()
        for adj in adjacent
    ) for trap, adjacent in TRAP_NEIGHBOURS.items())


@dataclass(frozen=True)
class SourcePosition:
    board: str
    version: str
    timestamp: str
    ply: int
    game_id: UUID


def load_position(path, game_id=None, source_ply=None):
    state = json.loads(path.read_text(encoding="utf-8-sig"))
    if (state["game"] != "arimaa" or state["numplayers"] != 2
            or set(state["variants"]) - {"eee", "free"}):
        raise ValueError("Expected two-player Arimaa with standard, Endless Endgame, or free setup.")
    stack = state["stack"]
    last = stack[-1]
    if state["gameover"] or any(last.get("hands") or ()) or last["currplayer"] not in (1, 2):
        raise ValueError("Expected a live position at the start of a turn, after setup.")
    encoded = last["board"]
    if encoded["dataType"] != "Map":
        raise ValueError("Expected a serialized Abstract Play board map.")
    cells = ["."] * 64
    for square, (piece, owner) in encoded["value"]:
        if piece not in CAPACITY or owner not in (1, 2) or square not in INDEX:
            raise ValueError(f"Invalid placement at {square}.")
        if last["currplayer"] == 2:
            square = f"{square[0]}{9 - int(square[1])}"
            owner = 3 - owner
        if cells[INDEX[square]] != ".":
            raise ValueError(f"Duplicate placement at {square}.")
        cells[INDEX[square]] = piece if owner == 1 else piece.lower()
    board = "".join(cells)
    if not valid_board(board):
        raise ValueError("Expected a legal live board with standard material limits.")
    if game_id is None:
        value = state.get("gid")
        if value is None:
            raise ValueError("The export has no game UUID. Supply --game-id.")
        if not isinstance(value, str):
            raise ValueError("Expected gid to be an Abstract Play game UUID string.")
        game_id = UUID(value)
    if source_ply is None:
        setup_plies = 0 if "eee" in state["variants"] else 2
        source_ply = state.get("ply", max(0, len(stack) - 1 - setup_plies))
        if type(source_ply) is not int or source_ply < 0:
            raise ValueError("Expected a nonnegative source ply.")
    return SourcePosition(board, last["_version"], last["_timestamp"], source_ply, game_id)


def placements(board, side=None):
    return " ".join(piece + square for square, piece in zip(SQUARES, board)
                    if piece != "." and (side is None or piece.isupper() == side))


def changed(board, index, piece):
    return board[:index] + piece + board[index + 1:]


def removals(board):
    for index, piece in enumerate(board):
        if piece != ".":
            candidate = changed(board, index, ".")
            if valid_board(candidate):
                yield candidate


def rank_merges(board):
    for lower, higher in zip("CDHM", "DHME"):
        candidate = board.replace(higher, lower).replace(higher.lower(), lower.lower())
        if candidate != board and valid_board(candidate):
            yield candidate


def additions(board, piece):
    for index, cell in enumerate(board):
        if cell == ".":
            candidate = changed(board, index, piece)
            if valid_board(candidate):
                yield candidate


def available(board):
    counts = Counter(board)
    return [piece for piece in PIECE_BIAS if counts[piece] < CAPACITY[piece.upper()]]


@dataclass(frozen=True)
class Reply:
    alternatives: int
    silver: str
    gold: str


@dataclass(frozen=True)
class Assessment:
    keys: int
    key: str
    replies: tuple[Reply, ...]

    @property
    def score(self):
        return (sum(reply.alternatives > 1 for reply in self.replies),
                sum(reply.alternatives - 1 for reply in self.replies))

    @property
    def verified(self):
        return self.keys == 1 and bool(self.replies) and self.score == (0, 0)


class Search:
    def __init__(self, args, plies, moves_file):
        self.args = args
        self.plies = plies
        self.moves_file = moves_file
        self.deadline = monotonic() + args.target_time
        self.positions = set()
        self.cache = {}
        self.original = None
        self.seeds = ()
        self.seed_input = ""
        self.faster_seed = False

    def can_continue(self):
        return len(self.positions) < self.args.max_positions and monotonic() < self.deadline

    def run(self, command, seconds, stdin=None):
        time_left = min(seconds, self.deadline - monotonic())
        if time_left <= 0:
            return None
        try:
            return subprocess.run(command, input=stdin, capture_output=True, text=True,
                                  check=True, timeout=time_left).stdout
        except subprocess.TimeoutExpired:
            return None
        except subprocess.CalledProcessError as error:
            detail = error.stderr.strip() or error.stdout.strip()
            raise RuntimeError(f"{command[0]} exited with {error.returncode}: {detail}") from error

    def sharp_candidate(self, board):
        self.moves_file.write_text(
            f"1g {placements(board, True)}\n1s {placements(board, False)}\n2g\n",
            encoding="ascii",
        )
        output = self.run([
            self.args.sharp, "analyze", str(self.moves_file),
            "-d", str(4 * self.plies), "-t", str(self.args.search_time),
            "-safeprune", "-hashmem", "32M",
        ], self.args.engine_timeout)
        if output is None:
            return False
        for line in output.splitlines():
            columns = line.split("\t", 6)
            if len(columns) == 7 and columns[1].lstrip("-").isdigit():
                return int(columns[1]) == 1_000_000 - 4 * self.plies
        raise RuntimeError("Sharp's analyze command did not return a search summary.")

    def find_seeds(self, board):
        if not self.can_continue():
            return
        self.original = board
        self.positions.add(board)
        output = self.run([self.args.verifier, board, str(self.plies), "seed"],
                          self.args.verify_time)
        if output is None or output.strip() == "miss":
            return
        seeds = []
        for line in output.splitlines():
            if line == "fast":
                self.faster_seed = True
            elif line.startswith("seed\t"):
                seeds.append(line.split("\t", 1)[1])
            else:
                raise RuntimeError("Invalid verifier response for the original board.")
        self.seeds = tuple(seeds)
        self.seed_input = "".join(f"{seed}\n" for seed in seeds)

    def assess(self, board, locked_key=None, *, screen=False):
        identifier = (board, locked_key)
        if identifier in self.cache:
            return self.cache[identifier]
        if board not in self.positions and not self.can_continue():
            return None
        self.positions.add(board)
        result = None
        if not screen or self.sharp_candidate(board):
            command = [self.args.verifier, board, str(self.plies)]
            if locked_key is None:
                command.extend(["eligible", self.original])
                output = self.run(command, self.args.verify_time, self.seed_input)
            else:
                command.extend(["locked", locked_key])
                output = self.run(command, self.args.verify_time)
            if output is not None and output.strip() != "miss":
                header, *branches = output.splitlines()
                label, count, key = header.split("\t")
                if label != "keys" or int(count) < 1:
                    raise RuntimeError("Invalid verifier response.")
                replies = []
                for branch in branches:
                    label, alternatives, silver, gold = branch.split("\t")
                    if label != "reply" or int(alternatives) < 1:
                        raise RuntimeError("Invalid verifier reply.")
                    replies.append(Reply(int(alternatives), silver, gold))
                result = Assessment(int(count), key, tuple(replies))
        self.cache[identifier] = result
        return result


def make_unique(board, result, search, rng, measure, locked_key=None):
    while (result is None or measure(result) != (0, 0)) and search.can_continue():
        pieces = available(board)
        best = None
        for _ in range(min(3, len(pieces))):
            piece = rng.choices(pieces, weights=[PIECE_BIAS[piece] for piece in pieces])[0]
            pieces.remove(piece)
            candidates = list(additions(board, piece))
            rng.shuffle(candidates)
            for candidate in candidates:
                if not search.can_continue():
                    break
                tested = search.assess(candidate, locked_key, screen=True)
                if tested is None:
                    continue
                score = measure(tested)
                if score == (0, 0):
                    return candidate, tested
                if ((result is None or score < measure(result))
                        and (best is None or score < measure(best[1]))):
                    best = (candidate, tested)
            if best is not None:
                break
        if best is None:
            break
        board, result = best
    return board, result


def step_geometry(move):
    return tuple(step[1:] for step in move.split() if not step.endswith("x"))


def solution_geometry(result):
    return {(step_geometry(reply.silver), step_geometry(reply.gold))
            for reply in result.replies}


def simplify(board, result, search):
    locked_key = result.key
    for edits in (removals, rank_merges):
        while search.can_continue():
            for candidate in edits(board):
                tested = search.assess(candidate, locked_key)
                if (tested is not None and tested.verified
                        and (edits is removals or solution_geometry(tested) == solution_geometry(result))):
                    board, result = candidate, tested
                    break
                if not search.can_continue():
                    break
            else:
                break
    return board, result


def generate(board, search, rng):
    search.find_seeds(board)
    if not search.seeds:
        return None

    if len(search.seeds) == 1 and not search.faster_seed:
        result = search.assess(board, search.seeds[0])
    else:
        result = None if search.faster_seed else Assessment(len(search.seeds), search.seeds[0], ())
        board, result = make_unique(board, result, search, rng, lambda item: (item.keys - 1, 0))
    if result is None or result.keys != 1:
        return None

    board, result = make_unique(board, result, search, rng, lambda item: item.score, result.key)
    if not result.verified:
        return None
    return simplify(board, result, search)


def write_puzzle(directory, target, board, result, source, run_date):
    position = placements(board)
    diagram = [
        " ".join(piece if piece != "." or square not in TRAPS else "x"
                 for square, piece in zip(SQUARES[offset:offset + 8], board[offset:offset + 8]))
        for offset in range(0, 64, 8)
    ]
    lines = [target, "", position, "", *diagram, "", "Solution", f"1g {result.key}"]
    for reply in sorted(result.replies, key=lambda branch: branch.silver):
        lines.extend((f"  1s {reply.silver}", f"    2g {reply.gold}"))
    state = {
        "game": "arimaa",
        "numplayers": 2,
        "variants": ["free"],
        "gameover": False,
        "winner": [],
        "stack": [{
            "_version": source.version,
            "_results": [],
            "_timestamp": source.timestamp,
            "currplayer": 1,
            "board": {
                "dataType": "Map",
                "value": [[square, [piece.upper(), 1 if piece.isupper() else 2]]
                          for square, piece in zip(SQUARES, board) if piece != "."],
            },
        }],
    }
    directory.mkdir(parents=True, exist_ok=True)
    stem = f"{run_date}-{target}-{source.ply}-{source.game_id}"
    (directory / f"{stem}.txt").write_text("\n".join(lines) + "\n", encoding="ascii")
    (directory / f"{stem}.json").write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    print(f"{target}\n{position}\n1g {result.key}", flush=True)


def positive_time(text):
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("expected a positive finite duration")
    return value


def positive_count(text):
    value = int(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return value


def nonnegative_ply(text):
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("expected a nonnegative ply")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("position", type=Path, help="Abstract Play state JSON")
    parser.add_argument("--game-id", type=UUID, help="source Abstract Play game UUID")
    parser.add_argument("--source-ply", type=nonnegative_ply, help="source ply for a trimmed export")
    parser.add_argument("--sharp", default="sharp2015", help="path to the Sharp2015 executable")
    parser.add_argument("--verifier", default=str(Path(__file__).with_name("arimaa-verify").resolve()))
    parser.add_argument("--output-dir", type=Path, default=Path("puzzles"))
    parser.add_argument("--target", choices=TARGETS, action="append", help="repeat to select targets")
    parser.add_argument("--search-time", type=positive_time, default=1.0, help="Sharp search seconds")
    parser.add_argument("--engine-timeout", type=positive_time, default=2.0,
                        help="Sharp process wall-clock seconds")
    parser.add_argument("--verify-time", type=positive_time, default=3.0,
                        help="verifier process wall-clock seconds")
    parser.add_argument("--target-time", type=positive_time, default=30.0,
                        help="total wall-clock seconds per target")
    parser.add_argument("--max-positions", type=positive_count, default=80,
                        help="maximum positions examined per target")
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()

    try:
        source = load_position(args.position, args.game_id, args.source_ply)
        run_date = date.today().isoformat()
        with TemporaryDirectory() as temp:
            for target in dict.fromkeys(args.target or TARGETS):
                search = Search(args, TARGETS[target], Path(temp) / "position.moves")
                result = generate(source.board, search, random.Random(args.seed))
                if result is None:
                    detail = "no original move verified at the target length" if not search.seeds else (
                        f"{len(search.positions)} positions tried"
                    )
                    print(f"{target}: no puzzle verified ({detail})", flush=True)
                else:
                    write_puzzle(args.output_dir, target, *result, source, run_date)
    except (OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError) as error:
        parser.exit(1, f"Error: {error}\n")


if __name__ == "__main__":
    main()
