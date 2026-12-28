# Attribution

The Go code in `workspace/` comes from an open-source project, used under its licence
(`LICENSE` in this folder, with its `NOTICE`).

- Repository: https://github.com/agext/levenshtein
- Commit: 768bcf74695bacc565100d339a6bfedf774aa190
- Files: `levenshtein.go`, `params.go`, `levenshtein_test.go`, `params_test.go`
- Licence: Apache-2.0

Changes:

- `workspace/levenshtein.go`: `levenshtein.go` with `params.go` appended (without its repeated licence
  header and package clause), and a line in the header saying so; code unchanged.
- `workspace/levenshtein_test.go` and `workspace/params_test.go`: unchanged.
- `go.mod`: new, so the package builds on its own with the standard library only.
- `hidden/levenshtein_hidden_test.go`: new tests written for this gym, each checking one behaviour, so that one bug
  breaks only a few tests.
