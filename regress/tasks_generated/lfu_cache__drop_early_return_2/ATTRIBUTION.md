# Attribution

The Go code in `workspace/` comes from an open-source project, used under its licence
(`LICENSE` in this folder).

- Repository: https://github.com/dgrijalva/lfu-go
- Commit: f174e76c51386cff92107da6dd55ec07e270ff70
- Files: `lfu.go`, `lfu_test.go`
- Licence: MIT

Changes:

- `workspace/lfu.go` and `workspace/lfu_test.go`: unchanged.
- `go.mod`: new, so the package builds on its own with the standard library only.
- `hidden/lfu_hidden_test.go`: new tests written for this gym, each checking one behaviour, so that one bug
  breaks only a few tests.
