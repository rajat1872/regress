package shellquote

import (
	"reflect"
	"testing"
)

// Narrow checks: each one covers a single quoting or splitting rule.

func expectSplit(t *testing.T, input string, want []string) {
	t.Helper()
	got, err := Split(input)
	if err != nil {
		t.Errorf("Split(%q) returned error %q, want %q", input, err, want)
		return
	}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("Split(%q) = %q, want %q", input, got, want)
	}
}

func expectSplitError(t *testing.T, input string, want error) {
	t.Helper()
	if _, err := Split(input); err != want {
		t.Errorf("Split(%q) error = %v, want %v", input, err, want)
	}
}

func expectJoin(t *testing.T, args []string, want string) {
	t.Helper()
	if got := Join(args...); got != want {
		t.Errorf("Join(%q) = %q, want %q", args, got, want)
	}
}

func TestHiddenSplitOnTabsAndNewlines(t *testing.T) {
	expectSplit(t, "a\tb\nc", []string{"a", "b", "c"})
}

func TestHiddenSplitIgnoresOuterWhitespace(t *testing.T) {
	expectSplit(t, "  a  ", []string{"a"})
}

func TestHiddenSplitBlankInputGivesNoWords(t *testing.T) {
	expectSplit(t, "", []string{})
	expectSplit(t, " \t ", []string{})
}

func TestHiddenSingleQuotesKeepBackslashes(t *testing.T) {
	expectSplit(t, `'a\b' c`, []string{`a\b`, "c"})
}

func TestHiddenDoubleQuotesKeepUnknownEscapes(t *testing.T) {
	expectSplit(t, `"a\b"`, []string{`a\b`})
}

func TestHiddenDoubleQuotesUnescapeDollar(t *testing.T) {
	expectSplit(t, `"\$HOME" x`, []string{"$HOME", "x"})
}

func TestHiddenBackslashEscapesASpace(t *testing.T) {
	expectSplit(t, `a\ b c`, []string{"a b", "c"})
}

func TestHiddenAdjacentQuotedPartsFormOneWord(t *testing.T) {
	expectSplit(t, `a'b'"c"d e`, []string{"abcd", "e"})
}

func TestHiddenEscapedNewlineBetweenWords(t *testing.T) {
	expectSplit(t, "a \\\n b", []string{"a", "b"})
}

func TestHiddenUnterminatedSingleQuote(t *testing.T) {
	expectSplitError(t, "it's", UnterminatedSingleQuoteError)
}

func TestHiddenUnterminatedDoubleQuote(t *testing.T) {
	expectSplitError(t, `say "hi`, UnterminatedDoubleQuoteError)
}

func TestHiddenTrailingBackslashInsideAWord(t *testing.T) {
	expectSplitError(t, `ab\`, UnterminatedEscapeError)
}

func TestHiddenJoinPlainWords(t *testing.T) {
	expectJoin(t, []string{"ls", "-la", "/tmp"}, "ls -la /tmp")
}

func TestHiddenJoinEmptyArgument(t *testing.T) {
	expectJoin(t, []string{""}, "''")
}

func TestHiddenJoinEscapesShellCharacters(t *testing.T) {
	expectJoin(t, []string{"a$b"}, `a\$b`)
	expectJoin(t, []string{"x;y"}, `x\;y`)
}

func TestHiddenJoinQuotesWhitespace(t *testing.T) {
	expectJoin(t, []string{"a b"}, "'a b'")
	expectJoin(t, []string{"a\tb"}, "'a\tb'")
}

func TestHiddenJoinSingleQuoteInsideQuotedWord(t *testing.T) {
	expectJoin(t, []string{"it's ok"}, `'it'\''s ok'`)
}

func TestHiddenJoinTildeOnlyEscapedAtStart(t *testing.T) {
	expectJoin(t, []string{"~x", "x~"}, `\~x x~`)
}

func TestHiddenJoinQuotedWordEndingInQuote(t *testing.T) {
	expectJoin(t, []string{"a b'"}, `'a b'\'`)
}

func TestHiddenJoinQuotedWordStartingWithQuote(t *testing.T) {
	expectJoin(t, []string{"'a b"}, `\''a b'`)
}
