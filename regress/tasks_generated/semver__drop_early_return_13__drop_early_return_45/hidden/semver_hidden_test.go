package semver

import (
	"strings"
	"testing"
)

// Narrow checks: each one covers a single parsing, ordering or bumping rule.

func parse(t *testing.T, text string) *Version {
	t.Helper()
	version, err := NewVersion(text)
	if err != nil {
		t.Fatalf("NewVersion(%q) returned error %q", text, err)
	}
	return version
}

func expectCompare(t *testing.T, left, right string, want int) {
	t.Helper()
	if got := parse(t, left).Compare(*parse(t, right)); got != want {
		t.Errorf("%s.Compare(%s) = %d, want %d", left, right, got, want)
	}
}

func expectRejected(t *testing.T, text string) {
	t.Helper()
	if version, err := NewVersion(text); err == nil {
		t.Errorf("NewVersion(%q) = %v with no error, want an error", text, version)
	}
}

func TestHiddenParsesEveryPart(t *testing.T) {
	version := parse(t, "1.2.3-beta.1+build.5")
	if version.Major != 1 || version.Minor != 2 || version.Patch != 3 ||
		version.PreRelease != "beta.1" || version.Metadata != "build.5" {
		t.Errorf("NewVersion(%q) = %+v, want 1, 2, 3, beta.1, build.5", "1.2.3-beta.1+build.5", *version)
	}
}

func TestHiddenHyphenInsideMetadataIsNotAPreRelease(t *testing.T) {
	version := parse(t, "1.0.0+build-7")
	if version.PreRelease != "" || version.Metadata != "build-7" {
		t.Errorf("NewVersion(%q) = pre-release %q, metadata %q; want \"\", \"build-7\"", "1.0.0+build-7",
			version.PreRelease, version.Metadata)
	}
}

func TestHiddenRejectsTwoPartVersion(t *testing.T) {
	expectRejected(t, "1.2")
}

func TestHiddenRejectsNonNumericMinor(t *testing.T) {
	expectRejected(t, "1.x.0")
}

func TestHiddenRejectsEmptyPreReleaseIdentifier(t *testing.T) {
	expectRejected(t, "1.0.0-a..b")
}

func TestHiddenStringRoundTrip(t *testing.T) {
	for _, text := range []string{"1.2.3-rc.1+meta", "0.0.7", "4.5.6+only.meta"} {
		if got := parse(t, text).String(); got != text {
			t.Errorf("NewVersion(%q).String() = %q", text, got)
		}
	}
}

func TestHiddenMajorDecidesFirst(t *testing.T) {
	expectCompare(t, "2.0.0", "1.9.9", 1)
	expectCompare(t, "1.9.9", "2.0.0", -1)
}

func TestHiddenPatchBreaksATie(t *testing.T) {
	expectCompare(t, "1.2.4", "1.2.3", 1)
	expectCompare(t, "1.2.3", "1.2.4", -1)
}

func TestHiddenMetadataIsIgnoredWhenComparing(t *testing.T) {
	expectCompare(t, "1.2.3+a", "1.2.3+b", 0)
	if !parse(t, "1.2.3").Equal(*parse(t, "1.2.3+zzz")) {
		t.Errorf("1.2.3.Equal(1.2.3+zzz) = false, want true")
	}
}

func TestHiddenReleaseOutranksItsPreRelease(t *testing.T) {
	expectCompare(t, "1.0.0", "1.0.0-rc.1", 1)
	expectCompare(t, "1.0.0-rc.1", "1.0.0", -1)
}

func TestHiddenNumericPreReleaseComparedAsNumbers(t *testing.T) {
	expectCompare(t, "1.0.0-rc.10", "1.0.0-rc.9", 1)
	expectCompare(t, "1.0.0-rc.9", "1.0.0-rc.10", -1)
}

func TestHiddenNumericIdentifierBelowAlphanumeric(t *testing.T) {
	expectCompare(t, "1.0.0-1", "1.0.0-alpha", -1)
	expectCompare(t, "1.0.0-alpha", "1.0.0-1", 1)
}

func TestHiddenLongerPreReleaseWinsOnEqualPrefix(t *testing.T) {
	expectCompare(t, "1.0.0-alpha.1", "1.0.0-alpha", 1)
	expectCompare(t, "1.0.0-alpha", "1.0.0-alpha.1", -1)
}

func TestHiddenLessThanIsStrict(t *testing.T) {
	version := parse(t, "3.1.4")
	if version.LessThan(*parse(t, "3.1.4")) {
		t.Errorf("3.1.4.LessThan(3.1.4) = true, want false")
	}
}

func TestHiddenBumpMajorResetsTheRest(t *testing.T) {
	version := parse(t, "3.4.5-rc.1+meta")
	version.BumpMajor()
	if got := version.String(); got != "4.0.0" {
		t.Errorf("3.4.5-rc.1+meta after BumpMajor = %s, want 4.0.0", got)
	}
}

func TestHiddenBumpMinorResetsPatch(t *testing.T) {
	version := parse(t, "1.4.7-rc+meta")
	version.BumpMinor()
	if got := version.String(); got != "1.5.0" {
		t.Errorf("1.4.7-rc+meta after BumpMinor = %s, want 1.5.0", got)
	}
}

func TestHiddenBumpPatchClearsPreRelease(t *testing.T) {
	version := parse(t, "1.4.7-rc+meta")
	version.BumpPatch()
	if got := version.String(); got != "1.4.8" {
		t.Errorf("1.4.7-rc+meta after BumpPatch = %s, want 1.4.8", got)
	}
}

func TestHiddenJSONEmptyStringLeavesZeroVersion(t *testing.T) {
	var version Version
	if err := version.UnmarshalJSON([]byte(`""`)); err != nil || version.String() != "0.0.0" {
		t.Errorf(`UnmarshalJSON("") = %v, error %v; want 0.0.0 and no error`, version, err)
	}
}

func TestHiddenJSONNeedsQuotes(t *testing.T) {
	var version Version
	if err := version.UnmarshalJSON([]byte(`1.0.0`)); err == nil {
		t.Errorf("UnmarshalJSON(1.0.0 without quotes) gave no error, want one")
	}
}

func TestHiddenMarshalJSONQuotesTheString(t *testing.T) {
	encoded, _ := parse(t, "1.2.3-rc").MarshalJSON()
	if string(encoded) != `"1.2.3-rc"` {
		t.Errorf("MarshalJSON(1.2.3-rc) = %s, want \"1.2.3-rc\"", encoded)
	}
}

func TestHiddenSortPutsPreReleaseBeforeRelease(t *testing.T) {
	versions := []*Version{parse(t, "1.0.0"), parse(t, "1.0.0-rc.1"), parse(t, "0.9.0")}
	Sort(versions)
	var names []string
	for _, version := range versions {
		names = append(names, version.String())
	}
	if got := strings.Join(names, " "); got != "0.9.0 1.0.0-rc.1 1.0.0" {
		t.Errorf("Sort([1.0.0 1.0.0-rc.1 0.9.0]) = [%s], want [0.9.0 1.0.0-rc.1 1.0.0]", got)
	}
}
