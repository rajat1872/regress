# Attribution

The Go code in `workspace/` comes from an open-source project, used under its licence
(`LICENSE` in this folder).

- Repository: https://github.com/cenkalti/backoff
- Commit: 7371769cad1f5e60b7e7dedbe882e7e64ba61d5d
- Files: `backoff.go`, `exponential.go`, `backoff_test.go`, `exponential_test.go`
- Licence: MIT

Changes:

- `workspace/backoff.go`: `backoff.go` without its package comment (which describes `Retry`, not included), then `exponential.go`; code unchanged. The retry, ticker and timer files are not included.
- `workspace/backoff_test.go` and `workspace/exponential_test.go`: unchanged.
- `go.mod`: new, so the package builds on its own with the standard library only.
- `hidden/backoff_hidden_test.go`: new tests written for this gym, each checking one behaviour, so that one bug
  breaks only a few tests.
