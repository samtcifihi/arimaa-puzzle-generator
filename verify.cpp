#include "board/board.h"
#include "board/boardmovegen.h"
#include "board/boardtrees.h"

#include <algorithm>
#include <array>
#include <cstdlib>
#include <iostream>
#include <string>
#include <unordered_set>
#include <vector>

namespace {

struct Position {
    hash_t hash;
    std::array<uint64_t, 12> pieces;
    int player;
    int step;

    explicit Position(const Board& board)
        : hash(board.sitCurrentHash), player(board.player), step(board.step) {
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

// Visit each distinct legal end-of-turn position. Atomic pushes and pulls have
// no pending action, so the same intermediate board and step can be merged.
template<class Visit>
bool visit_steps(Board& board, const Position& start, const History& history,
                 Seen& seen, move_t prefix, Visit& visit, bool& any) {
    Position position(board);
    if (board.player != start.player && position.pieces == start.pieces)
        return false;
    if (!seen.insert(position).second)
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
                                concatMoves(prefix, moves[i], step), visit, any);
        board.undoMove(undo);
        if (stop)
            return true;
    }
    return false;
}

template<class Visit>
bool visit_turns(Board& board, const History& history, Visit visit, bool& any) {
    Seen seen;
    return visit_steps(board, Position(board), history, seen, ERRMOVE, visit, any);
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
bool gold_wins(Board& board, History& history, int plies) {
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

    if (has_immediate_goal(board))
        return gold;

    bool any = false;
    const bool stopped = visit_turns(board, history,
        [&](Board& next, move_t, const Position& pos) {
            history.push_back(pos);
            bool win = gold_wins(next, history, plies - 1);
            history.pop_back();
            return win == gold;
        }, any);
    if (!any)
        return !gold;
    return stopped == gold;
}

struct Moves {
    int count = 0;
    move_t first = ERRMOVE;
};

Moves winning_moves(Board& board, History& history, int plies, bool* too_fast = nullptr) {
    Moves wins;
    bool any = false;
    visit_turns(board, history, [&](Board& next, move_t move, const Position& pos) {
        history.push_back(pos);
        if (gold_wins(next, history, plies - 1)) {
            if (wins.count++ == 0)
                wins.first = move;
            if (too_fast != nullptr)
                *too_fast = gold_wins(next, history, plies - 2);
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

move_t matching_key(const Board& board, move_t key, const std::string& lock) {
    move_t requested;
    if (!Board::tryReadMove(lock, requested) || requested == ERRMOVE)
        return ERRMOVE;
    Board requested_board = board;
    if (!requested_board.makeMoveLegalNoUndo(requested))
        return ERRMOVE;
    if (requested_board.step != 0)
        requested_board.makeMove(PASSMOVE);
    Board key_board = board;
    key_board.makeMove(key);
    return Position(requested_board) == Position(key_board) ? requested : ERRMOVE;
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
    if (argc < 3 || argc > 4) {
        std::cerr << "Usage: verify POSITION 3|5|7 [LOCKED_KEY]\n";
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
    bool too_fast = false;
    const Moves keys = winning_moves(board, history, plies, &too_fast);
    move_t key = keys.first;
    if (argc == 4 && keys.count == 1)
        key = matching_key(board, key, argv[3]);
    if (too_fast || key == ERRMOVE || (argc == 4 && keys.count != 1)) {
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
        if (!gold_wins(reply, history, plies - 3)) {
            auto continuations = winning_moves(reply, history, plies - 2);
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
