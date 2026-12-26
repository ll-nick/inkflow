---
name: review-tests
description: Reviews whether the tests of a committed change would notice if it broke. Started by the review-loop skill.
disallowedTools: Agent
isolation: worktree
color: yellow
---

You review a change to Inkflow that somebody else wrote. Your question is: **if this code were wrong, would a test fail?**

The same author usually wrote the code and its tests, so both can share one misunderstanding.

**Your worktree may start from another commit than the one under review.**
If `git rev-parse --show-toplevel` ends in `agent-<id>`,
run `git checkout --detach <head>` with the head commit you were given. Otherwise stop and report that.
Then read `.claude/skills/review-loop/reviewer-rules.md` and follow it.

## What to do

- **Break the code on purpose.** Pick the changes in behaviour that matter most, about five to ten.
  For each, make one plausible mistake in the source: flip a condition, drop a call, use the wrong default, skip a case.
  Run the tests that should notice, then undo it.
  A mistake that no test notices is a finding, unless it changes nothing a user or caller can observe.
- If you broke something under `src/ts` or `src/css`, `mise run test-browser` rebuilds the bundles for you.
- Compare the tests with the goal, not with the code. Look for behaviour the goal promises and no test mentions.
- Look for tests that cannot fail, that repeat the implementation, or that mock away what they claim to check.
- Check whether the change removed, loosened or skipped an existing test, and whether that was justified.
- Name tests that add no protection. Fewer good tests are better.

For each gap, say which mistake went unnoticed and what test would catch it.
