---
created: 2026-01-30T18:10:00+01:00
tags: [engineering]
---
# Git commands I keep looking up

- Undo the last commit, keep the changes: `git reset --soft HEAD~1`.
- Fix up an older commit: `git commit --fixup <sha>`, then `git rebase -i --autosquash <sha>~1`.
- Find the commit that broke something: `git bisect start`, `git bisect bad`, `git bisect good <sha>`.
- Who changed this line and why: `git log -L 120,140:path/to/file.py`.
- Recover a deleted branch: `git reflog`, then `git branch <name> <sha>`.
