# Attribution

The Go code in `workspace/` comes from an open-source project, used under its licence
(`LICENSE` in this folder).

- Repository: https://github.com/stathat/consistent
- Commit: 30ea17e8a481a5488073da4c0bb6c3838f2309c5
- Files: `consistent.go`, `consistent_test.go`
- Licence: MIT

Changes:

- `workspace/consistent.go`: unchanged.
- `workspace/consistent_test.go`: `testing/quick` uses a fixed seed; `TestCollisionsCRC` (always skipped, reads /usr/share/dict/words) and `TestConcurrentGetSet` (sleeps for seconds) removed.
- `go.mod`: new, so the package builds on its own with the standard library only.
- `hidden/consistent_hidden_test.go`: new tests written for this gym, each checking one behaviour, so that one bug
  breaks only a few tests.
