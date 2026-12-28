# Attribution

The Go code in `workspace/` comes from an open-source project, used under its licence
(`LICENSE` in this folder).

- Repository: https://github.com/eapache/queue
- Commit: 75960ed334e4188953b043222997f5b32b153e14
- Files: `queue.go`, `queue_test.go`
- Licence: MIT

Changes:

- `workspace/queue.go` and `workspace/queue_test.go`: unchanged (the v1 package at the repo root).
- `go.mod`: new, so the package builds on its own with the standard library only.
- `hidden/queue_hidden_test.go`: new tests written for this gym, each checking one behaviour, so that one bug
  breaks only a few tests.
