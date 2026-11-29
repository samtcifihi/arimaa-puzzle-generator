# Arimaa Win Finder

A wrapper using sharp2015.exe to generating puzzles.

## Puzzle Targets

- `unique`: A move is considered `unique` if it results in the same final position as other qualifying moves. Ie, moves which result in the same position are treated as equivalent.
- When ply `n` is required to be `unique`, for all ply leading up to ply `n` such that both sides are maximizing their objective, there is a single unique solution to ply `n`.

### Gold to Win

Gold always plays first.

- `uwi2` (aka `3-te`)
  - ply 1 (the key) must be unique. Ie, all other moves must either lose or take longer than 3 ply to win.
  - Ply 3 must be unique. Ie, for all ply 2 moves which maximize delay against the key, the ply 3 solution which wins immediately must be unique.
- `uwi3` (aka `5-te`)
  - ply 1 (the key) must be unique. Ie, all other moves must either lose or take longer than 5 ply to win.
  - Ply 3 must be unique. Ie, for all ply 2 moves which maximize delay against the key, the ply 3 solution which wins on ply 5 must be unique.
- `uwi4` (aka `7-te`)
  - ply 1 (the key) must be unique. Ie, all other moves must either lose or take longer than 7 ply to win.
  - Ply 3 must be unique. Ie, for all ply 2 moves which maximize delay against the key, the ply 3 solution which wins on ply 7 must be unique.


#### Gold to Win Algorithm (Position -> Puzzle)

Throughout the algorithm, keep the solution (with gold trying to minimize ply to win and silver trying to maximize ply to loss) at the specified level.

1. Flip the sides if it's Silver to play, to normalize on Gold to play.
2. Make ply 1 unique (if it isn't already).
3. Make ply 3 unique while holding the key constant and keeping it unique.
4. Iteratively remove pieces, keeping the key constant, and plies 1 and 3 unique.
5. Iteratively conflate consecutive minor and major piece ranks (not rabbits) (subject to the constraints of the piece sets).
6. Reduce piece ranks to fill in gaps (guaranteed to be an equivalent position).
