# Type Health Checks — Python (Pydantic)

> Read this when Step 0 found a Python project. Shared heuristics coverage, the
> recommended-flag table and the classification rules are in
> [`type-checks.md`](type-checks.md).

`<py-roots>` is `<backend-src>`, plus a top-level `scripts/` directory when the
repo has one. Run every command from the repo root.

## 1. Source scan — Python

```bash
# Bare Any and dict[str, Any] (H3, H7d)
grep -rn ": Any\|-> Any\|\[Any\]\|dict\[str, Any\]" <py-roots> --include="*.py" | sort

# Untyped container generics: bare list/dict/set/tuple annotations (H3).
# Anchored to an annotation position — the unanchored version matched only
# docstring prose ("pairs: list of (index, id)") and calls (`dict(counts)`),
# zero real annotations, on its first run.
grep -rnE "^\s*[a-z_]+: (list|dict|set|tuple)( *[=)]| *$)" <py-roots> --include="*.py" | sort

# Public functions missing return annotations (H3)
grep -rnE "^(async )?def [a-z_]+\(.*\):$" <py-roots> --include="*.py" | grep -v "def _" | sort

# String-literal comparisons that suggest a missing Literal/enum (H3).
# Not an H4 scan: it surfaces the union, never the missing exhaustiveness check.
grep -rnE "== ['\"][a-z_]+['\"]|in \(['\"]" <backend-src> --include="*.py" | sort

# Empty-string / -1 used as an "absent" sentinel instead of None (H7e)
# `if cred else` was removed — it still matches `users.py`'s
# `cred.identifier if cred else None`, but that instance is already fixed
# (`device_id` is `str | None` now), so every hit it produces is a false
# positive on the correct pattern.
grep -rnE ': str = ""|str = ""\)|else ""|-1\)? *(#.*absent|# no |# none)' <backend-src> --include="*.py" | sort

# Escape hatches — unverified claims the checker could not prove (H8)
grep -rn "cast(" <py-roots> --include="*.py" | sort          # typing.cast, not sqlalchemy.cast
grep -rnE "# (type|pyright): ignore" <py-roots> --include="*.py" | sort
grep -rnE "assert .* is not None" <py-roots> --include="*.py" | sort
grep -rnE "\.one\(\)|\.scalar_one\(\)" <py-roots> --include="*.py" | sort

# Mutable default arguments and in-place mutation of caller data (H9)
grep -rnE "def .*=\s*(\[\]|\{\}|set\(\))" <py-roots> --include="*.py" | sort
# `.append`/`.extend` are deliberately excluded — building a local accumulator is
# idiomatic and drowns the signal. In-place reorder/replace is the real smell.
grep -rnE "^\s*[a-z_]+\.(sort|update|clear|reverse)\(" <py-roots> --include="*.py" | sort

# Unbounded numerics on names that denote a bounded domain (H10).
# A bare `: float` scan returns 300+ hits and is useless — filter by field name.
grep -rnE ": (float|int)( |$|\)|,|\|)" <py-roots> --include="*.py" \
  | grep -v "Field(" \
  | grep -iE "(score|distance|similarity|ratio|weight|threshold|confidence|probab|percent|norm|alpha|decay|ema)\s*:" \
  | sort

# Bounds that live in prose instead of in the type — the strongest H10 signal.
# Keep this narrow: "range"/"between" alone match hundreds of unrelated lines.
grep -rnE "\b(clamp|clamped|clamps)\b|512-dim|length 512|\[0, ?1\]|unit-normali" \
  <py-roots> --include="*.py" | sort

# Vector/embedding shapes with no declared length (H10)
grep -rn "list\[float\]" <py-roots> --include="*.py" | sort

# Validation-skipping construction and sanctioned-cast leakage (H11)
grep -rnE "model_construct\(|validate_assignment=False" <py-roots> --include="*.py" | sort
grep -rnE "NewType\(" <py-roots> --include="*.py" | sort
```

For the `cast(` hit list, confirm the file imports `cast` from `typing` and not
from `sqlalchemy` before classifying — they are unrelated.

## 3. Checker configuration — pyright

Read `[tool.pyright]` in `<backend-project>/pyproject.toml` (or
`pyrightconfig.json`, if the project uses one) and compare it against the
pyright rows of the flag table in [`type-checks.md`](type-checks.md) §3.

Also check pyright's `exclude` list, not just its flags — an excluded directory
is exempt from *every* rule above. On the repo this skill was built on, the ML
package was excluded, which is where the range-bearing floats and embedding vectors live
(H10's strongest targets). Report the exclusion as its own finding: Pydantic
`Field` constraints still validate there at runtime, but no static rule applies.

Pyright has no equivalent one-shot CLI override for report flags, so the
setting must be added to `[tool.pyright]` in `<backend-project>/pyproject.toml` — a
tracked file. Run the edit, the measurement and the restore as **one command**,
so an error or an interrupted run can't leave the file modified:

```bash
cd <backend-project> && cp pyproject.toml /tmp/pyproject.bak && \
  uv run python -c "
import pathlib
p = pathlib.Path('pyproject.toml')
p.write_text(p.read_text().replace(
    '[tool.pyright]', '[tool.pyright]\nreportUnnecessaryTypeIgnoreComment = \"error\"'))
" && uv run pyright 2>&1 | grep -E "error|informations"; cp /tmp/pyproject.bak pyproject.toml
```

Grep for the count — do **not** pipe to `tail`. Pyright prints a two-line
version-upgrade warning *after* its summary, so `tail -3` shows the warning and
swallows the error count. (This bit both the skill's author and its first run.)

Then confirm the restore landed — from the **repo root**, not from `<backend-project>`,
or the path silently matches nothing:

```bash
cd .. && git status --porcelain <backend-project>/pyproject.toml   # must print nothing
```
