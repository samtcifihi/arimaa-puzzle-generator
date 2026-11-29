# Arimaa Puzzle Generator

A wrapper using [sharp2015](https://github.com/lightvector/arimaasharp) to generate puzzles.

## Puzzle Targets

- `unique`: A move is considered `unique` if it results in the same final position as other qualifying moves. Ie, moves which result in the same position are treated as equivalent.
- When ply `n` is required to be `unique`, for all ply leading up to ply `n` such that both sides are maximizing their objective, there is a single unique solution to ply `n`.
- The `key` is ply 1.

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
3. Make ply 3 unique while holding the key constant and keeping ply 1 unique.
4. Iteratively remove pieces, keeping the key constant, and plies 1 and 3 unique.
5. Reduce Piece Ranks.

##### 2,3: Making a Ply Unique

```pseudocode
// In EMHDCRemhdcr order, weights which will bias which pieces the algorithm randomly picks to try to gain uniqueness.
// It's a constant currently set to unbiased weights, but once we have a collection of generated puzzles, it will be changed to reflect the actual piece distribution of puzzles.
PIECE_BIAS[int] = [
    1, 1, 1, 1, 1, 1,
    1, 1, 1, 1, 1, 1
]

choose a piece p at random, biased according to PIECE_BIAS, only across pieces which are available
for each empty square (excluding the respective goal ranks for rabbits, as well as trap squares on which they would be immediately captured), check if adding p there reduces the ratio (solutions / queries) where solutions is the total number of answers which minimize length in response to the opponent maximizing length and so on, and queries is the total number of previous ply moves it needs to answer (min 1, in the case of ply 1). For a unique solution, (solutions / queries == 1.0) because (solutions == queries).
    if adding p there resulted in all unique solutions on that ply (ie, solutions == queries),
        add p there and terminate the algorithm
    else if adding p there resulted in (solutions / queries) getting strictly lower than it has so far in the algorithm,
        note that best so far and continue the for loop

if the for loop concludes without finding a way to add p which results in a unique solution (ie, solutions == queries),
    if the lowest (solutions / queries) value it found was lower than the value before adding p,
        add p in the place it found the lowest value for (solutions / queries)
        go back to the "choose a piece p at random..." step
    else if the algorithm has now tried 3 times in a row to find a piece p and add it somewhere and none of them improved (solutions / queries),
        terminate the algorithm and report it can't find a unique solution
    else,
        go back to the "choose a piece p at random..." step, but don't let it pick the same p as it's already tried since the last time a p was successfully added
```

##### 4: Iteratively Removing Pieces

```pseudocode
let pieces[] be an array where each element specifies a color, piece type, and board square

for p in pieces {
    if ((removing p) would (keep the solution taking the correct number of moves, the key the same, and plies 1 and 3 unique)) {
        remove p
    }
}

repeat for loop until a pass through it does not result in any pieces being removed
```

##### 5: Reducing Piece Ranks

```pseudocode
for piece-pair p in [[Cat, Dog], [Dog, Horse], [Horse, Camel], [Camel, Elephant]] {
    if ((there are no p[0] for either player) || (there are no p[1] for either player)) {
        convert all p[0] and p[1] on both sides to p[0]
        continue for loop
    }
    if (the total number of p[0] + p[1] is <= the available number of p[0] for each color) {
        if ((converting all p[0] and p[1] on both sides to p[0]) would (leave the solution-set of moves held to be unique unchanged)) {
            convert all p[0] and p[1] on both sides to p[0]
            continue for loop
        }
    }
}

repeat for loop until running through it does not result in changing any pieces
```

## Notation

Internally, use the Arimaa Gameroom Notation and/or more abstract representation in stuff like arrays, types, and objects, as makes sense in the context

`EMHDCR` are the six piece types (Elephant, Camel, Horse, Dog, Cat, Rabbit, respectively), with uppercase letters indicating gold and lowercase letters indicating silver.

Moves are of the form `<turn>( <step>)+`
    where `<turn>` is of the form `(ceil(ply * 0.5))<g|s>`
    where `<step>` is of the form `<piece-type><square-coordinate><n|s|e|w|x>`
    where `<g|s>` is according to whether it's gold to play (odd plies) or silver to play (even plies)
    where `piece-type` is from `EMHDCRemhdcr`
    where `<square-coordinates>` is the algebraic chess coordinate (from gold's perspective, as in chess) the piece starts the step at
    where `<n|s|e|w|x>` is the direction the piece takes one step towards (`n` is towards the 8th rank, `s` is towards the 1st rank, `e` is towards the h-file, `w` is towards the a-file), or the fact that they're captured in the trap they're currently on (`x`) (listed after the step which causes it)

The initial puzzle position is a space-separated list of the form `<piece-type><square-coordinate>`.

## Using Sharp2015

It can use the [Arimaa Engine Interface protocol](https://arimaa.janzert.com/aei/aei-protocol.html), started by running `sharp2015.exe aei`, but it sounds like `sharp2015.exe analyze` may be a better fit for this project.
