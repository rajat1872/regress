# Attribution

The Go code in `workspace/` comes from an open-source project, used under its licence
(`LICENSE` in this folder, with its `NOTICE`).

- Repository: https://github.com/coreos/go-semver
- Commit: 5af94c9871c56ecf91ead46afbc8583d834746d6
- Files: `semver/semver.go`, `semver/sort.go`, `semver/semver_test.go`
- Licence: Apache-2.0

Changes:

- `workspace/semver.go`: `semver/semver.go` with `semver/sort.go` appended (its `sort` import merged); code unchanged.
- `workspace/semver_test.go`: `TestYAML` removed (it needs gopkg.in/yaml.v3); `shuffleStringSlice` uses a fixed seed instead of the time.
- `go.mod`: new, so the package builds on its own with the standard library only.
- `hidden/semver_hidden_test.go`: new tests written for this gym, each checking one behaviour, so that one bug
  breaks only a few tests.
