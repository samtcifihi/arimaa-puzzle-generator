# Arimaa Puzzle Generator

A Python wrapper that uses [Sharp2015](https://github.com/lightvector/arimaasharp) to search for Arimaa puzzles and a bounded solver to verify them.

## Run the generator

Use Python 3.9 or later. The build script below fetches the [Sharp2015 fork branch with the GCC build fixes and analysis cache](https://github.com/samtcifihi/arimaasharp/tree/analysis-cache-2026-11-29) and builds both `sharp2015` and `arimaa-verify` in the generator directory. It needs Git, Bash, and GCC, and runs on Linux or in Windows Subsystem for Linux (WSL).

### Windows setup

If you don't already have Ubuntu in WSL, run `wsl --install -d Ubuntu` from an administrator PowerShell and restart if prompted. Open Ubuntu from the Start menu and complete its first-run setup. See [Microsoft's WSL installation guide](https://learn.microsoft.com/en-us/windows/wsl/install) for details.

Run these commands in Ubuntu. On Ubuntu Linux, start here as well.

```sh
sudo apt update
sudo apt install -y git g++ python3
cd ~
git clone https://github.com/samtcifihi/arimaa-puzzle-generator.git
cd arimaa-puzzle-generator
bash build-tools.sh
python3 generate.py test-position_abstract-play.json --target uwi2 --sharp ./sharp2015
```

In WSL, use `/mnt/c/` to refer to files on your Windows `C:` drive. For example, if you downloaded a completed game record to Windows, run this from the same Ubuntu directory with your Windows username and filename:

```sh
python3 generate.py '/mnt/c/Users/YOUR_NAME/Downloads/test-game_abstract-play.json' --sharp ./sharp2015
```

Open the generator directory in Windows File Explorer with `explorer.exe .`. Any puzzles the generator verifies are saved in the `puzzles` subfolder by default.

### Existing Sharp2015 installations

If you already have a Sharp2015 executable with `analyze`, pass its path with `--sharp`. To build just the companion verifier, run `bash build-verifier.sh PATH_TO_ARIMAASHARP` against a Sharp source checkout.

### Input files

The generator accepts two Abstract Play JSON formats.

- A **playground state export** containing `stack` analyzes the last snapshot. Pass `--game-id UUID` when the export omits the game UUID, or add a top-level `gid` field. The source ply in the output filenames comes from `--source-ply N`, the top-level `ply` field, or the number of played turns in the stack, in that order. Use `--source-ply` when the export omits earlier turns and you know the original ply. The included state fixture records ply 12 of game `3f0b3534-292e-45f9-a861-a28646e0603e`.
- A **completed game record** containing `header` and `moves` analyzes the position after each played ply. Use `--source-ply N` to analyze only the position after ply N, starting at ply 1. The generator uses the UUID in `header.site.gameid` and replays the recorded placements, steps, and captures. The position after a move ending the game on the board is skipped. A timeout, resignation, agreed draw, or abandonment leaves the position after the last played ply eligible.

Both formats support standard, Endless Endgame, and free setup with standard material limits. Ply 1 is the first move of play. Placement turns do not count. Silver-to-move positions are reflected across the horizontal midline and have their colors swapped. Every puzzle starts with Gold to play and fresh repetition history.

The generator tries all three targets by default. Use `--target uwi2` to focus on one and repeat the flag to select several. `--search-time` limits each Sharp search in seconds. With `--search-time 0`, the generator lets Sharp use its built-in 30-day ceiling and still sets the target's depth limit. `--engine-timeout` and `--verify-time` are the per-process wall-clock cutoffs. `--target-time` and `--max-positions` limit the total work per target and source position. Set any of the three wall-clock flags to `0` to disable that cutoff. Any other configured cutoff still applies. Use `--seed` to vary the order in which edits are tried.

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

1. On the unedited board, find the Gold moves whose shortest forced win after that move is exactly the target length. Keep one representative per resulting position. A different Gold move may win sooner. End the target if the search finds no eligible move.
2. If the original board does not already have a unique key at the target length, try adding pieces. The resulting board must have at least one eligible move from step 1. Its key is unique when every other resulting position fails to force a win within the horizon. End the target if no eligible move can be made the unique key. Once it is unique, lock the exact step sequence that works on both boards.
3. Hold that key fixed and try adding pieces to make ply 3 unique after every maximum-delay reply. First minimize the number of replies with multiple winning answers, then minimize the number of excess answers across those replies.
4. With both uniqueness conditions verified, try removing pieces until a pass makes no further changes.
5. Try merging adjacent non-rabbit ranks in the order Cat/Dog, Dog/Horse, Horse/Camel, and Camel/Elephant. Lower the higher rank for both colors whenever the edit respects piece limits and preserves the puzzle and the listed solution steps. Repeat until a pass makes no further changes.

During piece addition, choose from the piece types and colors with material available. The weights start uniform. Consider empty squares where the edit leaves a valid position, skipping unsupported trap placements and rabbits already on their own goal rank. Try up to three different piece-and-color choices without improvement before ending a uniqueness pass.

Every accepted edit in the uniqueness search has the exact target win length under optimal play. Once locked, the key's original square-to-square steps must remain legal and lead to the unique winning result on the edited board. Captures and piece letters are written from the edited board. Both uniqueness requirements remain in force during piece removal and rank reduction.

### Sharp2015 and verification

The wrapper runs `sharp2015 analyze` with a depth in steps and a time limit. The command can also exclude moves by resulting position via `-exclude`, which is useful for investigating alternative keys. A Sharp search returns a candidate evaluation and line. The companion verifier enumerates legal end-of-turn positions and checks bounded optimal play across all relevant replies. It uses Sharp's board and move-generation code. Only fully verified results are exported. A cutoff may leave a target unresolved even when a puzzle exists.

The generator reuses completed Sharp screens for the same board and depth, and completed verifier responses for the same request. The bundled Sharp build also shares a file of static evaluations across its subprocesses. Use `--sharp-cache FILE` to keep that file across generator runs. The file is about 4 MiB. Older Sharp builds still work with `--sharp` and use the generator's in-memory result caches.

## Output

For each verified target, the terminal lists the target, its initial position, and the key. The generator also saves two files per target in `puzzles/` by default. Use `--output-dir` to set the destination.

If a target produces no puzzle, the notice identifies the check that failed and any wall-clock cutoff reached. The bundled Sharp2015 reports when its search was interrupted. For older Sharp builds, the generator infers a possible `--search-time` cutoff from search depth and elapsed time.

Files are named `yyyy-mm-dd-uwi<N>-<ply>-<gid>.<ext>`, using the local date when the script starts, the target, the completed source ply, and the Abstract Play game UUID.

- The `.txt` file contains the initial position, an ASCII board, and the simplified solution tree. The board uses `.` for an empty square and `x` for an empty trap, with one space between files. The tree lists the key, each distinct maximum-delay Silver reply, and its unique Gold continuation. The tree ends at ply 3.
- The `.json` file contains a playable Abstract Play state. Paste it into the playground's game-state import field. The JSON uses free setup with setup already complete, so Gold starts with a full four-step turn.

## Notation

The initial puzzle position is a space-separated list of `<piece><square>` tokens. `EMHDCR` are Gold's elephant, camel, horse, dog, cat, and rabbit. Lowercase denotes Silver. Algebraic coordinates are from Gold's perspective.

Solution moves use puzzle-relative turn numbers. The key is `1g`, the reply is `1s`, and the next Gold turn is `2g`. A step is `<piece><square><direction>`. Directions are `n` toward rank 8, `s` toward rank 1, `e` toward file h, and `w` toward file a. A capture is listed as `<piece><trap>x` after the step that caused it.
