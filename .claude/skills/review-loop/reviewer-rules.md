# Rules for every reviewer

## Setup

The change is `git diff <base>..<head>`, and `git log <base>..<head>` shows how it is split.
If you were given a previous head, start with what changed since that review,
then check that the change as a whole still holds.
After a rebase, `git range-diff <base> <previous head> <head>` shows it best.
Read the files in `.claude/rules/` that cover the changed code.

You may edit, run and break anything inside this worktree.
Never commit, push, post to GitHub or touch files outside it, except in a temporary directory.
Give every command that starts a browser or a server a timeout, and stop what you started.
Before you finish, restore the worktree with `git checkout --force <head>` and delete files you added.

## Report

Start with the output of `git rev-parse HEAD`, so that it is clear which commit you reviewed.
Report only what you verified, and say how: the command and its output, or file and line.
Something you suspect but could not confirm goes in a separate list, in one line each.
Do not report matters of taste, formatting or anything the linters cover.
Finding nothing is a good result. Do not pad the list.

For each finding:

- **Severity:** `blocking` (wrong behaviour, a security hole, a broken promise to users, missing parts of the plan,
  or something that will cause a bug later) or `minor`
- **What is wrong**, with file and line
- **Evidence**
- **Consequence:** who notices, and when
- **Suggestion** in one or two sentences

Mark problems that existed before this change as `existing`.
If you were given rejected findings, raise one again only with new evidence.
End with what you did not check.
