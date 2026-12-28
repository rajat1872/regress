# Attribution

The Go code in `workspace/` comes from an open-source project, used under its licence
(`LICENSE` in this folder).

- Repository: https://github.com/kballard/go-shellquote
- Commit: 95032a82bc518f77982ea72343cc1ade730072f0
- Files: `doc.go`, `quote.go`, `unquote.go`, `quote_test.go`, `unquote_test.go`, `both_test.go`
- Licence: MIT

Changes:

- `workspace/shellquote.go`: `doc.go`, `quote.go` and `unquote.go` joined into one file with one import block; code unchanged.
- `workspace/both_test.go`: `testing/quick` uses a fixed seed. The other test files are unchanged.
- `go.mod`: new, so the package builds on its own with the standard library only.
- `hidden/shellquote_hidden_test.go`: new tests written for this gym, each checking one behaviour, so that one bug
  breaks only a few tests.
