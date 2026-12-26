---
name: review-loop
description: Review a finished branch with independent reviewers, fix what they find, prepare the pull request, and tell the user what to read closely. Use when an implementation is complete and committed, before opening a pull request.
argument-hint: "[path of the agreed plan, if there is one]"
---

# Review loop

The user answers for the change but does not read every line.
This loop has to earn that trust:
reviewers who did not write the code look for what the author missed,
and the final message says honestly where a human should look.

Arguments, usually the path of the agreed plan or nothing: $ARGUMENTS

## Sensitive areas

- the public DSL, the ops API and its `--json` output
- code that handles untrusted input or starts programs:
  `svgio.py`, `server.py`, `edit.py`, and path containment in `assets.py`
- `deck_writer.py`
- CI, and agent instructions (`CLAUDE.md` and `.claude/`)
- tests that were removed or weakened

## 1. Get ready

- Commit everything. Reviewers check out the commit, so they never see uncommitted work.
- `git fetch`, then rebase the feature branch if `origin/main` has moved on.
- `mise run bundle` if anything under `src/ts` or `src/css` changed.
- `mise run check` passes, and `mise run test-browser` too if anything the browser shows could have changed.
- The working tree is still clean afterwards. If the bundles changed, they were stale and belong in a commit.
- Note the base (`git merge-base origin/main HEAD`) and the head commit.

## 2. Choose the reviewers

| Change | Reviewers |
|---|---|
| Touches a sensitive area | `review-correctness`, `review-tests`, `review-design` |
| Documentation or comments only | `review-correctness` |
| Small fix in internal code | `review-correctness` |
| Anything else | `review-correctness`, `review-tests`, `review-design` |

The first row that fits decides. Leave out `review-tests` if the change contains nothing that can be executed.

## 3. Run a round

Start the chosen reviewers in parallel, each as a new subagent. Give each one only:

- the base and head commit, and the number of the round
- the goal of the change in two or three neutral sentences, taken from the plan or the user's request
- the path of the agreed plan, or that there is none
- from the second round on: the previous head,
  and the findings rejected so far with the reason for each

Do not tell them how you solved it, what you are unsure about or what you already checked.
A reviewer who knows the author's reasoning tends to repeat it.

Wait for all of them before changing anything.
A report that is missing, or that names another commit than the head, does not count.
Start that reviewer again, and never report its review as done.

Then remove this round's worktrees, before running any check.
Each is at `.claude/worktrees/agent-<id>` in the main checkout, with the id you got when starting the reviewer.
Use `git worktree remove --force <path>` and `git branch -D worktree-agent-<id>`.
Leave all others alone, they belong to other sessions.

Keep a list of each round's head, the findings and what became of them, in a file outside the repo.
The next round and the final message need it, and a long conversation may lose it.

## 4. Handle every finding

Merge duplicates. Reproduce a finding before acting on it, then do one of these:

- **Fix it**, and show that the reviewer's evidence no longer reproduces.
  A fixed bug gets a test that fails without the fix.
- **Reject it**, with evidence that it is wrong or a reason why the cost is not worth it.
  "By design" counts only if a rule file, the plan or the user says so.
- **Set it aside**, if the problem existed before this branch. Report it, do not grow the branch.

Stop and ask the user if a finding questions the agreed plan, shows a clearly simpler approach,
would change a public interface, or breaks existing decks.

Fold each fix into the commit it belongs to:

```bash
git commit --fixup=<commit>
GIT_SEQUENCE_EDITOR=: git rebase -i --autosquash <base>
```

Older versions of git silently ignore `--autosquash` without `-i`,
so check that `git log` shows no `fixup!` commit.
Then run the checks from step 1 again.

## 5. Repeat or stop

Run another round if a blocking finding was fixed,
with new subagents for the focus areas that had one, plus any whose area the fix touched.
Fixing only minor findings does not need another round.

Stop when a round brings no blocking finding, and after three rounds at the latest.
If a blocking finding is not fixed by then, do not open a pull request. Tell the user what keeps failing.
One that was fixed after the third round does not prevent it, but comes first under "Read closely".

## 6. Prepare the pull request

Push and open it only if the user asked for a pull request. Otherwise show the text and ask.
Give it a label from `.github/release.yml`, and a title that names any fix a user of Inkflow would notice.
If existing decks have to change, it also needs `breaking-change`.

There are two texts, for two readers.

**The pull request description** is a message from the user to people who use or develop Inkflow.
Say what changes and why.
Where it helps, add how it works and where it lives, and known limitations.
A small change needs a few sentences and no headings.
Leave out the reading guide, the review rounds and everything else about how the work went.

**The final message in the chat** is for the user, who has not followed the work and has five minutes:

```markdown
### Read closely
<Files or commits, each with the reason and the question to have in mind.>

### Skim
### Skip

### Review
<Rounds and reviewers. What was fixed, in one line per finding.>
<Rejected findings, each with the reason. Rejected blocking findings come first.>
<Problems set aside because they existed before.>

### Checked
<What was run, and what was not, including what the reviewers listed as unchecked.>

### Try it
<Concrete steps for what no check covers, such as how a transition feels.>
```

Leave out sections that would be empty, except rejected findings: write "none" there.

**Read closely** always includes the sensitive areas, whatever was disputed,
and what was fixed after the last round, because nobody has reviewed that.

**Skip** is a promise that nothing is lost by not looking:
generated bundles, lockfiles, mechanical renames.
If in doubt, it belongs under skim.
