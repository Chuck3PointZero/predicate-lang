"""Pure helpers for reading and drawing ASCII grid maps."""
from predicate.ffi import pure_fn


@pure_fn
def cells_of(rows, ch):
    """Coordinates [x, y] of every cell in `rows` holding character `ch`."""
    return [[x, y] for y, row in enumerate(rows) for x, c in enumerate(row) if c == ch]


@pure_fn
def render(rows, path):
    """The map with the path drawn as '*' (start and goal keep their letters)."""
    grid = [list(r) for r in rows]
    for x, y in path:
        if grid[y][x] == ".":
            grid[y][x] = "*"
    return "\n".join("".join(r) for r in grid)
