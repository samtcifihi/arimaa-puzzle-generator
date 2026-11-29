# Arimaa Puzzle Generator

A Python wrapper that uses [Sharp2015](https://github.com/lightvector/arimaasharp) to search for Arimaa puzzles and a bounded solver to verify them.

## Run the generator

Use Python 3.9 or later and a Sharp2015 executable that supports `analyze`. Build the companion verifier from a checkout of the Sharp source. The build script uses GCC and a GNU-compatible linker. It can run on Linux or under WSL.

```sh
git clone https://github.com/lightvector/arimaasharp.git
git -C arimaasharp checkout 5f336a7d5e1e9ed289d73e06d514aaea31ebdb07
bash build-verifier.sh arimaasharp
python generate.py test-position_abstract-play.json --sharp ./sharp2015
```

The input is a two-player Arimaa game-state export from the Abstract Play playground. The generator reads the last position in `stack`. It accepts live positions after setup, with standard, Endless Endgame, or free setup and standard material limits. Silver-to-move positions are reflected across the horizontal midline and have their colors swapped. Every puzzle starts with Gold to play and fresh repetition history. The included test file contains the final exported snapshot from Abstract Play game `3f0b3534-292e-45f9-a861-a28646e0603e`.

The generator tries all three targets by default. Use `--target uwi2` to focus on one and repeat the flag to select several. `--search-time` limits each Sharp search. `--engine-timeout` and `--verify-time` are the per-process wall-clock cutoffs. `--target-time` and `--max-positions` limit the total work per target. Use `--seed` to vary the order in which edits are tried. For a sparse search, use `--sparse-seeds`. If the original position has no verified seed within budget, this mode tests boards retaining two or three original pieces in their original squares. It tries nearby groups first and looks for a board that already satisfies both uniqueness conditions.

## Puzzle targets

A ply is one complete turn of up to four steps. Gold minimizes the number of plies until a Gold win, and Silver maximizes it. A line where Gold cannot force a win counts as longer than any forced win. Goal, rabbit elimination, and immobilization all qualify as wins.

Two moves from the same position are equivalent if they reach the same end-of-turn board. A reply is unique if exactly one resulting position meets the win-length requirement. The key is Gold's move on ply 1.

| Target | Exact forced win | Sharp root depth cap |
| --- | --- | --- |
| `uwi2` (`3-te`) | Ply 3 | 12 steps |
| `uwi3` (`5-te`) | Ply 5 | 20 steps |
| `uwi4` (`7-te`) | Ply 7 | 28 steps |

For each target, the key must be the only Gold move that forces a win within the target horizon. For **each** Silver reply to the key that delays the win to the target ply, exactly one Gold move on ply 3 must still force that win. Different Silver replies can have different unique continuations. Gold may have multiple winning continuations on later plies, or after a Silver reply that loses faster.

## Generation

1. Check the starting board for the exact target length. If needed, try to establish that length by removing one piece, lowering a rank, or adding one piece.
2. If the board has multiple keys, try adding pieces to reduce that count until exactly one key remains.
3. Hold that key fixed and try adding pieces to make ply 3 unique after every maximum-delay reply. First minimize the number of replies with multiple winning answers, then minimize the number of excess answers across those replies.
4. With both uniqueness conditions verified, try removing pieces until a pass makes no further changes.
5. Try merging adjacent non-rabbit ranks in the order Cat/Dog, Dog/Horse, Horse/Camel, and Camel/Elephant. Lower the higher rank for both colors whenever the edit respects piece limits and preserves the puzzle and the listed solution steps. Repeat until a pass makes no further changes.

The included test position yields a three-piece `uwi2` in sparse mode. To reproduce that search, run

```sh
python generate.py test-position_abstract-play.json --target uwi2 --sparse-seeds --max-positions 375
```

During piece addition, choose from the piece types and colors with material available. The weights start uniform. Consider empty squares where the edit leaves a valid position, skipping unsupported trap placements and rabbits already on their own goal rank. Try up to three different piece-and-color choices without improvement before ending a uniqueness pass.

After finding a seed, every accepted edit preserves the exact forced-win length. Once locked, the key's original square-to-square steps must remain legal and lead to the unique winning result on the edited board. Captures and piece letters are written from the edited board. Both uniqueness requirements remain in force during piece removal and rank reduction.

### Sharp2015 and verification

The wrapper runs `sharp2015 analyze` with a depth in steps and a time limit. The command can also exclude moves by resulting position via `-exclude`, which is useful for investigating alternative keys. A Sharp search returns a candidate evaluation and line. The companion verifier enumerates legal end-of-turn positions and checks bounded optimal play across all relevant replies. It uses Sharp's board and move-generation code. Only fully verified results are exported. A cutoff may leave a target unresolved even when a puzzle exists.

## Output

For each verified target, the terminal lists the target, its initial position, and the key. The generator also saves two files per target in `puzzles/` by default. Use `--output-dir` to set the destination.

- `uwi2.txt`, `uwi3.txt`, or `uwi4.txt` contains the initial position, an ASCII board, and the simplified solution tree. The board uses `.` for an empty square and `x` for an empty trap, with one space between files. The tree lists the key, each distinct maximum-delay Silver reply, and its unique Gold continuation. The tree ends at ply 3.
- `uwi2.json`, `uwi3.json`, or `uwi4.json` contains a playable Abstract Play state. Paste it into the playground's game-state import field. The JSON uses free setup with setup already complete, so Gold starts with a full four-step turn.

## Notation

The initial puzzle position is a space-separated list of `<piece><square>` tokens. `EMHDCR` are Gold's elephant, camel, horse, dog, cat, and rabbit. Lowercase denotes Silver. Algebraic coordinates are from Gold's perspective.

Solution moves use puzzle-relative turn numbers. The key is `1g`, the reply is `1s`, and the next Gold turn is `2g`. A step is `<piece><square><direction>`. Directions are `n` toward rank 8, `s` toward rank 1, `e` toward file h, and `w` toward file a. A capture is listed as `<piece><trap>x` after the step that caused it.
