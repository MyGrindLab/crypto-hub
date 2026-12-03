# Claude review rules

Claude reads this file from the base branch before every review.
Edit it to change what Claude checks and what report you get.

## What to check, most important first
1. **Correctness:** bugs, broken logic, missed edge cases, crashes.
2. **Security:** leaked secrets, injection, missing auth checks, unsafe input handling, risky changes in `.github/workflows/`.
3. **Data loss:** destructive migrations, deleted data, unsafe defaults.
4. **Tests:** changed behaviour that no test covers.
5. **Repo conventions:** rules in `CLAUDE.md` (root and each touched package), a `CHANGELOG.md` line for each feature or fix.

## What to skip
- Style and formatting that linters already enforce.
- Personal preferences with no concrete problem behind them.
- Code the PR did not change, unless the change breaks it.

## Project-specific rules
- The app stores exchange API keys and must stay **read-only**. Flag any code that places orders, withdraws or transfers funds.
- Flag any path where an API key or secret could be logged, stored unencrypted or sent to the browser.

## Inline comments
- One comment per concrete problem, at the exact line.
- Start with the severity: 🔴 Blocker, 🟠 Should fix, 🟡 Minor.
- Say what goes wrong and how to fix it, in 1 to 3 sentences.
- Only report problems you are confident about.
- Don't repeat an inline comment that is already on the same line from an earlier review.

## Summary comment
Post exactly one top-level comment per review (`gh pr comment`), in this format and nothing more:

```
### Claude review · <short head commit sha>
**Verdict:** ✅ Looks good | ⚠️ Fix before merge | ❌ Do not merge

**This push:** <one line on what the new commits changed, or "First review">

| Severity | File | Problem |
|---|---|---|
| 🔴 | path/to/file.py:42 | <one line> |

**Fixed since last review:** <earlier findings this push resolved, or leave the line out>
```

- If there are no findings, write "No problems found." instead of the table.
- Keep the whole comment under 20 lines.
