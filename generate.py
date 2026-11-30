"""Generate verified Arimaa puzzles from an Abstract Play position or game record."""

import argparse
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
import json
import math
from pathlib import Path
import random
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Optional
from uuid import UUID


SQUARES = tuple(f"{file}{rank}" for rank in range(8, 0, -1) for file in "abcdefgh")
INDEX = {square: index for index, square in enumerate(SQUARES)}
TRAPS = {"c3", "f3", "c6", "f6"}
CAPACITY = dict(zip("EMHDCR", (1, 1, 2, 2, 2, 8)))
PIECE_BIAS = dict.fromkeys("EMHDCRemhdcr", 1)
TARGETS = {"uwi2": 3, "uwi3": 5, "uwi4": 7}
AP_ARIMAA_VERSION = "20251223"
OFF_BOARD_MOVES = {"resign", "timeout", "draw", "abandoned"}
OFF_BOARD_RESULTS = {"resigned", "timeout", "drawagreed", "gameabandoned"}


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


def source_position(cells, player, version, timestamp, ply, game_id):
    board = "".join(cells)
    if player == 2:
        board = "".join(board[row:row + 8].swapcase() for row in range(56, -1, -8))
    if not valid_board(board):
        raise ValueError("Expected a legal live board with standard material limits.")
    return SourcePosition(board, version, timestamp, ply, game_id)


def load_state_position(state, game_id=None, source_ply=None):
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
        if cells[INDEX[square]] != ".":
            raise ValueError(f"Duplicate placement at {square}.")
        cells[INDEX[square]] = piece if owner == 1 else piece.lower()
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
    return source_position(cells, last["currplayer"], last["_version"],
                           last["_timestamp"], source_ply, game_id)


def record_starting_board(placements_text):
    cells = ["."] * 64
    if placements_text:
        for token in placements_text.split(","):
            token = token.strip()
            piece, square = token[:1], token[1:]
            if piece.upper() not in CAPACITY or square not in INDEX or cells[INDEX[square]] != ".":
                raise ValueError(f"Invalid starting placement {token!r}.")
            cells[INDEX[square]] = piece
    return cells


def replay_record_turn(cells, results, player, setup):
    played = False
    for effect in results:
        kind = effect["type"]
        if kind == "roll":
            raise ValueError("Dicey Moves records are unsupported.")
        if kind == "place":
            slot = INDEX[effect["where"]]
            piece = effect["what"].upper()
            if not setup or cells[slot] != "." or piece not in CAPACITY:
                raise ValueError("Invalid placement result.")
            cells[slot] = piece if player == 1 else piece.lower()
            played = True
        elif kind == "move":
            origin, destination = INDEX[effect["from"]], INDEX[effect["to"]]
            if setup or cells[origin] == "." or cells[destination] != ".":
                raise ValueError("Invalid movement result.")
            cells[destination], cells[origin] = cells[origin], "."
            played = True
        elif kind == "destroy":
            slot = INDEX[effect["where"]]
            if cells[slot] == ".":
                raise ValueError("Capture result names an empty square.")
            cells[slot] = "."
    if not played:
        raise ValueError("Missing recorded placements or movement steps.")


def load_record_positions(record, game_id=None, source_ply=None):
    header = record["header"]
    game = header["game"]
    if (game["name"].casefold() != "arimaa"
            or header.get("turn-model", "sequential") != "sequential"):
        raise ValueError("Expected a sequential Abstract Play Arimaa game record.")
    if {"dicey", "dicey moves"} & {name.casefold() for name in game.get("variants", [])}:
        raise ValueError("Dicey Moves records are unsupported.")
    if game_id is None:
        value = header.get("site", {}).get("gameid")
        if value is None:
            raise ValueError("The record has no game UUID. Supply --game-id.")
        if not isinstance(value, str):
            raise ValueError("Expected the record's site.gameid to be an Abstract Play game UUID string.")
        game_id = UUID(value)

    starting_position = header.get("startingPosition", "")
    cells = record_starting_board(starting_position)
    setup_turns = 0 if starting_position else 2
    timestamp = header.get("date-start") or datetime.now().astimezone().isoformat()
    # A completed record's final entry either reaches a terminal board or is
    # an off-board action. In the latter case the last played board is retained.
    turns = [slot for round_moves in record["moves"] for slot in round_moves if slot is not None][:-1]
    if source_ply is not None:
        last_ply = len(turns) - setup_turns
        if last_ply < 1:
            raise ValueError("The game record has no playable source plies.")
        if not 1 <= source_ply <= last_ply:
            raise ValueError(f"Source ply {source_ply} is unavailable. Choose a ply from 1 to {last_ply}.")
        turns = turns[:setup_turns + source_ply]

    positions = []
    player = 1
    for index, turn in enumerate(turns):
        move, results = (turn, []) if isinstance(turn, str) else (turn["move"], turn.get("result", []))
        if move in OFF_BOARD_MOVES or any(effect["type"] in OFF_BOARD_RESULTS for effect in results):
            raise ValueError("An off-board ending must be the final entry in the record.")
        try:
            replay_record_turn(cells, results, player, index < setup_turns)
            player = 3 - player
            if index >= setup_turns:
                ply = index + 1 - setup_turns
                position = source_position(cells, player, AP_ARIMAA_VERSION, timestamp, ply, game_id)
                if source_ply is None or ply == source_ply:
                    positions.append(position)
        except (KeyError, ValueError) as error:
            raise ValueError(f"Could not replay record turn {index + 1}: {error}") from error
    return positions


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


@dataclass
class SearchCaches:
    sharp_path: Path
    sharp_supported: Optional[bool] = None
    screens: dict = field(default_factory=dict)
    verifier: dict = field(default_factory=dict)


class Search:
    def __init__(self, args, plies, moves_file, caches):
        self.args = args
        self.plies = plies
        self.moves_file = moves_file
        self.caches = caches
        self.deadline = monotonic() + args.target_time if args.target_time else math.inf
        self.positions = set()
        self.cache = {}
        self.original = None
        self.seeds = ()
        self.seed_input = ""
        self.faster_seed = False
        self.failure_reason = ""
        self.timeouts = set()
        self.sharp_search_time_reached = False
        self.position_limit_reached = False

    def can_continue(self):
        if monotonic() >= self.deadline:
            self.timeouts.add("target_time")
            return False
        if len(self.positions) >= self.args.max_positions:
            self.position_limit_reached = True
            return False
        return True

    def run(self, command, time_option, stdin=None):
        process_time = getattr(self.args, time_option) or math.inf
        target_time = self.deadline - monotonic()
        if target_time <= 0:
            self.timeouts.add("target_time")
            return None
        time_left = min(process_time, target_time)
        timeout = None if math.isinf(time_left) else time_left
        try:
            return subprocess.run(command, input=stdin, capture_output=True, text=True,
                                  check=True, timeout=timeout).stdout
        except subprocess.TimeoutExpired:
            self.timeouts.add("target_time" if target_time <= process_time else time_option)
            return None
        except subprocess.CalledProcessError as error:
            detail = error.stderr.strip() or error.stdout.strip()
            raise RuntimeError(f"{command[0]} exited with {error.returncode}: {detail}") from error

    def sharp_candidate(self, board):
        depth_limit = 4 * self.plies
        identifier = (board, depth_limit)
        if identifier in self.caches.screens:
            return self.caches.screens[identifier]

        if self.caches.sharp_supported is None:
            help_text = self.run([self.args.sharp, "analyze", "-help"], "engine_timeout")
            if help_text is None:
                return False
            self.caches.sharp_supported = "-analysiscache FILE" in help_text
            if self.args.sharp_cache is not None and not self.caches.sharp_supported:
                raise RuntimeError("--sharp-cache requires a Sharp2015 build with -analysiscache")

        self.moves_file.write_text(
            f"1g {placements(board, True)}\n1s {placements(board, False)}\n2g\n",
            encoding="ascii",
        )
        command = [
            self.args.sharp, "analyze", str(self.moves_file),
            "-d", str(depth_limit),
            "-safeprune", "-hashmem", "32M",
        ]
        if self.args.search_time:
            command.extend(["-t", str(self.args.search_time)])
        if self.caches.sharp_supported:
            command.extend(["-analysiscache", str(self.caches.sharp_path)])
        output = self.run(command, "engine_timeout")
        if output is None:
            return False
        lines = output.splitlines()
        interrupted = "Analysis interrupted" in lines
        for line in lines:
            columns = line.split("\t", 6)
            if len(columns) == 7 and columns[1].lstrip("-").isdigit():
                score = int(columns[1])
                depth = float(columns[0])
                candidate = score == 1_000_000 - depth_limit
                # Older Sharp builds only report depth and elapsed search time.
                inferred_timeout = (not self.caches.sharp_supported and abs(score) < 990_000
                                    and float(columns[5]) >= self.args.search_time)
                if self.args.search_time and depth < depth_limit and (interrupted or inferred_timeout):
                    self.sharp_search_time_reached = True
                if not interrupted and (depth >= depth_limit or
                                        (self.caches.sharp_supported and abs(score) >= 990_000)):
                    self.caches.screens[identifier] = candidate
                return candidate
        raise RuntimeError("Sharp's analyze command did not return a search summary.")

    def verify(self, board, *options, stdin=None):
        command = (self.args.verifier, board, str(self.plies), *options)
        identifier = (command, stdin)
        if identifier not in self.caches.verifier:
            output = self.run(command, "verify_time", stdin)
            if output is None:
                return None
            self.caches.verifier[identifier] = output
        return self.caches.verifier[identifier]

    def find_seeds(self, board):
        if not self.can_continue():
            return
        self.original = board
        self.positions.add(board)
        output = self.verify(board, "seed")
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
        if screen and not self.sharp_candidate(board):
            return None
        if locked_key is None:
            output = self.verify(board, "eligible", self.original, stdin=self.seed_input)
        else:
            output = self.verify(board, "locked", locked_key)
        if output is None:
            return None

        result = None
        if output.strip() != "miss":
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

    def failure_details(self):
        count = len(self.positions)
        details = [self.failure_reason, f"{count} position{'s' if count != 1 else ''} tried"]
        if self.position_limit_reached:
            details.append("reached --max-positions")
        if "target_time" in self.timeouts:
            details.append("reached the --target-time deadline")
        process_timeouts = self.timeouts - {"target_time"}
        if process_timeouts:
            flags = ", ".join("--" + name.replace("_", "-") for name in sorted(process_timeouts))
            details.append(f"calls timed out at {flags}")
        if self.sharp_search_time_reached:
            details.append("Sharp2015 may have reached --search-time")
        return ", ".join(details)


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
        search.failure_reason = ("original-position check did not finish" if search.timeouts else
                                 f"no original opening move forces a win in exactly {search.plies} plies")
        return None

    if len(search.seeds) == 1 and not search.faster_seed:
        result = search.assess(board, search.seeds[0])
    else:
        result = None if search.faster_seed else Assessment(len(search.seeds), search.seeds[0], ())
        board, result = make_unique(board, result, search, rng, lambda item: (item.keys - 1, 0))
    if result is None or result.keys != 1:
        search.failure_reason = "could not verify a unique opening move"
        return None

    board, result = make_unique(board, result, search, rng, lambda item: item.score, result.key)
    if not result.verified:
        search.failure_reason = "could not verify a unique Gold continuation for each maximum-delay Silver reply"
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


def nonnegative_time(text):
    value = float(text)
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("expected a nonnegative finite duration")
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
    parser.add_argument("position", type=Path, help="Abstract Play state or game record JSON")
    parser.add_argument("--game-id", type=UUID, help="source Abstract Play game UUID")
    parser.add_argument("--source-ply", type=nonnegative_ply,
                        help="analyze only this completed ply of a game record, or label a position export")
    parser.add_argument("--sharp", default="sharp2015", help="path to the Sharp2015 executable")
    parser.add_argument("--sharp-cache", type=Path,
                        help="file for reusing Sharp static evaluations across generator runs")
    parser.add_argument("--verifier", default=str(Path(__file__).with_name("arimaa-verify").resolve()))
    parser.add_argument("--output-dir", type=Path, default=Path("puzzles"))
    parser.add_argument("--target", choices=TARGETS, action="append", help="repeat to select targets")
    parser.add_argument("--search-time", type=nonnegative_time, default=1.0,
                        help="Sharp search seconds (0 uses Sharp's built-in ceiling)")
    parser.add_argument("--engine-timeout", type=nonnegative_time, default=2.0,
                        help="Sharp process wall-clock seconds (0 disables this limit)")
    parser.add_argument("--verify-time", type=nonnegative_time, default=3.0,
                        help="verifier process wall-clock seconds (0 disables this limit)")
    parser.add_argument("--target-time", type=nonnegative_time, default=30.0,
                        help="total wall-clock seconds per target (0 disables this limit)")
    parser.add_argument("--max-positions", type=positive_count, default=80,
                        help="maximum positions examined per target")
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()

    try:
        run_date = date.today().isoformat()
        document = json.loads(args.position.read_text(encoding="utf-8-sig"))
        game_record = "header" in document and "moves" in document
        if game_record:
            sources = load_record_positions(document, args.game_id, args.source_ply)
            if not sources:
                print("No playable positions after a ply in this record.", flush=True)
        else:
            sources = [load_state_position(document, args.game_id, args.source_ply)]

        targets = dict.fromkeys(args.target or TARGETS)
        with TemporaryDirectory() as temp:
            moves_file = Path(temp) / "position.moves"
            cache_path = args.sharp_cache.resolve() if args.sharp_cache else Path(temp) / "sharp.cache"
            caches = SearchCaches(cache_path)
            for source in sources:
                if game_record:
                    print(f"Ply {source.ply}", flush=True)
                for target in targets:
                    search = Search(args, TARGETS[target], moves_file, caches)
                    result = generate(source.board, search, random.Random(args.seed))
                    if result is None:
                        print(f"{target}: no puzzle verified ({search.failure_details()})", flush=True)
                    else:
                        write_puzzle(args.output_dir, target, *result, source, run_date)
    except (OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError) as error:
        parser.exit(1, f"Error: {error}\n")


if __name__ == "__main__":
    main()
