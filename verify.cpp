#include "board/board.h"
#include "board/boardmovegen.h"
#include "board/boardtrees.h"

#include <algorithm>
#include <array>
#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace {

struct Position {
    hash_t hash;
    std::array<uint64_t, 12> pieces;
    int player;
    int step;
    int material;

    explicit Position(const Board& board)
        : hash(board.sitCurrentHash), player(board.player), step(board.step),
          material(board.pieceCounts[GOLD][0] + board.pieceCounts[SILV][0]) {
        size_t index = 0;
        for (pla_t side : {GOLD, SILV})
            for (piece_t piece = RAB; piece <= ELE; ++piece)
                pieces[index++] = board.pieceMaps[side][piece].bits;
    }

    bool operator==(const Position& other) const {
        return hash == other.hash && player == other.player && step == other.step &&
            pieces == other.pieces;
    }
};

struct PositionHash {
    size_t operator()(const Position& pos) const { return pos.hash; }
};

using Seen = std::unordered_set<Position, PositionHash>;
using History = std::vector<Position>;

struct WinQuery {
    Position position;
    int plies;
    History repetitions;

    WinQuery(const Board& board, const History& history, int plies)
        : position(board), plies(plies) {
        // Only keep earlier boards that could occur for a third time. Sides
        // alternate, captures cannot be undone, and the zero-ply Silver
        // immobilization check can look one turn past the requested horizon.
        for (const auto& earlier : history) {
            if (earlier.material != position.material)
                continue;
            const int first = earlier.player == position.player ? 2 : 1;
            const int future = 1 + (plies + 1 - first) / 2;
            if (future >= 2 || std::count(history.begin(), history.end(), earlier) >= 2)
                repetitions.push_back(earlier);
        }
    }

    bool operator==(const WinQuery& other) const {
        return plies == other.plies && position == other.position &&
            repetitions == other.repetitions;
    }
};

struct WinQueryHash {
    size_t operator()(const WinQuery& query) const {
        size_t hash = query.position.hash ^ query.plies;
        for (const auto& position : query.repetitions)
            hash ^= position.hash + 0x9e3779b9 + (hash << 6) + (hash >> 2);
        return hash;
    }
};

using WinCache = std::unordered_map<WinQuery, bool, WinQueryHash>;
constexpr size_t MAX_WIN_CACHE_ENTRIES = 65536;

// Visit each distinct legal end-of-turn position. Atomic pushes and pulls have
// no pending action, so the same intermediate board and step can be merged.
template<class Visit>
bool visit_steps(Board& board, const Position& start, const History& history,
                 Seen& seen, move_t prefix, Visit& visit, bool& any, bool merge) {
    Position position(board);
    if (board.player != start.player && position.pieces == start.pieces)
        return false;
    if (merge && !seen.insert(position).second)
        return false;

    if (board.player != start.player) {
        if (std::count(history.begin(), history.end(), position) >= 2)
            return false;
        any = true;
        return visit(board, prefix, position);
    }

    move_t moves[1024];
    int count = 0;
    if (board.step != 0)
        moves[count++] = PASSMOVE;
    if (board.step < 3)
        count += BoardMoveGen::genPushPulls(board, board.player, moves + count);
    count += BoardMoveGen::genSteps(board, board.player, moves + count);

    for (int i = 0; i < count; ++i) {
        const int step = board.step;
        UndoMoveData undo;
        board.makeMove(moves[i], undo);
        bool stop = visit_steps(board, start, history, seen,
                                concatMoves(prefix, moves[i], step), visit, any, merge);
        board.undoMove(undo);
        if (stop)
            return true;
    }
    return false;
}

template<class Visit>
bool visit_turns(Board& board, const History& history, Visit visit, bool& any, bool merge = true) {
    Seen seen;
    return visit_steps(board, Position(board), history, seen, ERRMOVE, visit, any, merge);
}

// A fast positive test only. Validate the proposed steps and terminal board
// before taking the shortcut. A terminal goal board cannot repeat an earlier
// board in the history of this live game.
bool has_immediate_goal(const Board& board) {
    Board copy = board;
    const pla_t mover = board.player;
    while (copy.player == mover && !copy.isGoal(mover)) {
        if (BoardTrees::goalDist(copy, mover, 4 - copy.step) > 4 ||
            copy.goalTreeMove == ERRMOVE || copy.goalTreeMove == QPASSMOVE ||
            copy.goalTreeMove == PASSMOVE || !copy.makeMoveLegalNoUndo(copy.goalTreeMove))
            return false;
    }
    if (copy.player == mover)
        copy.makeMove(PASSMOVE);
    return copy.getWinner() == mover;
}

// Bounded minimax. Unknown results are handled by the caller's process timeout.
// A player with only third-repetition moves is immobilized.
bool gold_wins(Board& board, History& history, int plies, WinCache& cache) {
    const pla_t winner = board.getWinner();
    if (winner != NPLA)
        return winner == GOLD;

    const bool gold = board.player == GOLD;
    if (plies == 0) {
        // No legal move can be lost to repetition before a prior board recurs.
        if (gold || history.size() < 4)
            return false;
        const bool repeated = std::any_of(history.begin(), history.end(), [&](const Position& pos) {
            return pos.player == GOLD && std::count(history.begin(), history.end(), pos) >= 2;
        });
        if (!repeated)
            return false;
        bool any = false;
        visit_turns(board, history, [](Board&, move_t, const Position&) { return true; }, any);
        return !any;
    }

    WinQuery query(board, history, plies);
    const auto cached = cache.find(query);
    if (cached != cache.end())
        return cached->second;

    bool win = gold;
    if (!has_immediate_goal(board)) {
        bool any = false;
        const bool stopped = visit_turns(board, history,
            [&](Board& next, move_t, const Position& pos) {
                history.push_back(pos);
                const bool child_wins = gold_wins(next, history, plies - 1, cache);
                history.pop_back();
                return child_wins == gold;
            }, any);
        win = any ? stopped == gold : !gold;
    }
    if (cache.size() < MAX_WIN_CACHE_ENTRIES)
        cache.emplace(std::move(query), win);
    return win;
}

struct Moves {
    int count = 0;
    move_t first = ERRMOVE;
};

Moves winning_moves(Board& board, History& history, int plies, WinCache& cache,
                    Seen* positions = nullptr, bool* too_fast = nullptr) {
    Moves wins;
    bool any = false;
    visit_turns(board, history, [&](Board& next, move_t move, const Position& pos) {
        history.push_back(pos);
        if (gold_wins(next, history, plies - 1, cache)) {
            if (too_fast != nullptr)
                *too_fast = gold_wins(next, history, plies - 2, cache);
            if (wins.count++ == 0)
                wins.first = move;
            if (positions != nullptr)
                positions->insert(pos);
        }
        history.pop_back();
        return too_fast != nullptr && *too_fast;
    }, any);
    return wins;
}

std::string notation(const Board& board, move_t move) {
    std::string result = Board::writeMove(board, move, false);
    if (!result.empty() && result.back() == ' ')
        result.pop_back();
    return result;
}

bool play_turn(Board& board, move_t move) {
    const Position start(board);
    if (move == ERRMOVE || move == PASSMOVE || move == QPASSMOVE ||
        !board.makeMoveLegalNoUndo(move))
        return false;
    if (board.step != 0)
        board.makeMove(PASSMOVE);
    return board.player != start.player && Position(board).pieces != start.pieces;
}

move_t matching_key(const Board& board, const Seen& wins, const std::string& lock) {
    move_t requested;
    Board next = board;
    if (Board::tryReadMove(lock, requested) && play_turn(next, requested) &&
        wins.count(Position(next)) != 0)
        return requested;
    return ERRMOVE;
}

void find_seeds(Board& board, History& history, int plies, WinCache& cache) {
    const Board root = board;
    bool any = false;
    bool faster = false;
    visit_turns(board, history, [&](Board& next, move_t move, const Position& pos) {
        history.push_back(pos);
        if (gold_wins(next, history, plies - 1, cache)) {
            if (gold_wins(next, history, plies - 2, cache))
                faster = true;
            else
                std::cout << "seed\t" << notation(root, move) << '\n';
        }
        history.pop_back();
        return false;
    }, any);
    if (faster)
        std::cout << "fast\n";
}

move_t shared_key(Board& board, History& history, const Seen& wins, const Board& original) {
    Seen original_wins;
    std::string line;
    while (std::getline(std::cin, line)) {
        move_t move;
        Board next = original;
        if (!Board::tryReadMove(line, move) || !play_turn(next, move))
            throw std::runtime_error("Invalid original winning move");
        original_wins.emplace(next);
        next = board;
        if (play_turn(next, move) && wins.count(Position(next)) != 0)
            return move;
    }

    // An original representative can become illegal after an edit. Examine
    // alternate step orders that reach the same winning position on both boards.
    move_t shared = ERRMOVE;
    bool any = false;
    visit_turns(board, history, [&](Board&, move_t move, const Position& pos) {
        if (wins.count(pos) == 0)
            return false;
        Board next = original;
        if (!play_turn(next, move) || original_wins.count(Position(next)) == 0)
            return false;
        shared = move;
        return true;
    }, any, false);
    return shared;
}

bool read_board(const std::string& cells, Board& board) {
    constexpr char pieces[] = ".RCDHME";
    if (cells.size() != 64)
        return false;
    for (size_t i = 0; i < cells.size(); ++i) {
        const char cell = cells[i];
        if (cell == '.')
            continue;
        const bool gold = cell >= 'A' && cell <= 'Z';
        const char piece = gold ? cell : cell - 'a' + 'A';
        const char* rank = std::find(pieces + 1, pieces + 7, piece);
        if (rank == pieces + 7)
            return false;
        board.setPiece(gLoc(i % 8, 7 - i / 8), gold ? GOLD : SILV, rank - pieces);
    }
    board.refreshStartHash();
    return board.testConsistency(std::cerr);
}

} // namespace

int main(int argc, char** argv) {
    const std::string mode = argc >= 4 ? argv[3] : "";
    if (!((argc == 4 && mode == "seed") ||
          (argc == 5 && (mode == "eligible" || mode == "locked")))) {
        std::cerr << "Usage: verify POSITION 3|5|7 seed|eligible ORIGINAL_POSITION|locked KEY\n";
        return EXIT_FAILURE;
    }
    const std::string depth = argv[2];
    if (depth != "3" && depth != "5" && depth != "7")
        return EXIT_FAILURE;

    Board::initData();
    Board board;
    if (!read_board(argv[1], board))
        return EXIT_FAILURE;
    if (board.getWinner() != NPLA) {
        std::cout << "miss\n";
        return EXIT_SUCCESS;
    }

    const int plies = depth.front() - '0';
    History history{Position(board)};
    WinCache cache;
    if (mode == "seed") {
        find_seeds(board, history, plies, cache);
        return EXIT_SUCCESS;
    }

    Seen positions;
    bool too_fast = false;
    const Moves keys = winning_moves(board, history, plies, cache, &positions, &too_fast);
    move_t key = ERRMOVE;
    if (!too_fast && keys.count != 0) {
        if (mode == "eligible") {
            Board original;
            if (!read_board(argv[4], original))
                return EXIT_FAILURE;
            key = shared_key(board, history, positions, original);
        } else if (keys.count == 1) {
            key = matching_key(board, positions, argv[4]);
        }
    }
    if (key == ERRMOVE) {
        std::cout << "miss\n";
        return EXIT_SUCCESS;
    }
    std::cout << "keys\t" << keys.count << '\t' << notation(board, key) << '\n';
    if (keys.count != 1)
        return EXIT_SUCCESS;

    Board after_key = board;
    after_key.makeMove(completeTurn(key));
    const Board before_reply = after_key;
    history.emplace_back(after_key);
    bool any = false;
    visit_turns(after_key, history, [&](Board& reply, move_t move, const Position& pos) {
        history.push_back(pos);
        if (!gold_wins(reply, history, plies - 3, cache)) {
            auto continuations = winning_moves(reply, history, plies - 2, cache);
            history.pop_back();
            // The root verification already established that every reply loses in time.
            std::cout << "reply\t" << continuations.count << '\t'
                      << notation(before_reply, move) << '\t'
                      << notation(reply, continuations.first) << '\n';
        } else {
            history.pop_back();
        }
        return false;
    }, any);
    return EXIT_SUCCESS;
}
