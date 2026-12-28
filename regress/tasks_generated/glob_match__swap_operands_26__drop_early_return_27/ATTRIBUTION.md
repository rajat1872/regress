# Attribution

The Go code in `workspace/` comes from an open-source project, used under its licence
(`LICENSE` in this folder).

- Repository: https://github.com/tidwall/match
- Commit: 999f273fdfa572bdedcba9fad4590c63b58c5263
- Files: `match.go`, `match_test.go`
- Licence: MIT

Changes:

- `workspace/match.go`: unchanged.
- `workspace/match_test.go`: `TestRandomInput` uses a fixed seed and 100000 rounds instead of a time seed and 1000000 rounds; `TestMaxDepth` allows 5s instead of 1s, so a loaded machine does not fail it.
- `go.mod`: new, so the package builds on its own with the standard library only.
- `hidden/match_hidden_test.go`: new tests written for this gym, each checking one behaviour, so that one bug
  breaks only a few tests.
