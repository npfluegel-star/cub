---
description: Save a note to the project memory store
argument-hint: <note>
allowed-tools: Bash
---

# CUB Remember

Save a free-form note to the project memory store so it can be retrieved later during a CUB run.

## Inputs

`$ARGUMENTS` is the note text to save.

- **db**: default `cub.db` in the current working directory.
- **project**: the current repository or target path (use `$PWD` or the path of the repo being worked on).

## Procedure

1. Classify the note into exactly one of the six memory kinds:
   - `decision` — a resolved design or architectural choice
   - `convention` — a naming, formatting, or style rule
   - `framework` — a reusable mental model or process pattern
   - `solution` — a concrete fix or workaround for a known problem
   - `risk` — a hazard, footgun, or known failure mode to watch for
   - `correction` — a mistake or wrong assumption that has been corrected

2. Derive a short, descriptive title (≤ 10 words) that captures the key point.

3. Run:

```
!cub memory-add --db cub.db --project <target-repo-path> --kind <kind> --title <title> --content <note>
```

Replace `<target-repo-path>` with the path of the repository currently being worked on (typically `$PWD`), `<kind>` with the chosen kind, `<title>` with the derived title, and `<note>` with the original note text passed in `$ARGUMENTS`.

Display the returned JSON so the user can see the stored row and whether it was newly created.
