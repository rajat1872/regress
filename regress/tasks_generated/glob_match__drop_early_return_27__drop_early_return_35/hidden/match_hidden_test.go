package match

import "testing"

// Narrow checks: each one covers a single rule of the pattern language.

func expectMatch(t *testing.T, text, pattern string, want bool) {
	t.Helper()
	if got := Match(text, pattern); got != want {
		t.Errorf("Match(%q, %q) = %v, want %v", text, pattern, got, want)
	}
}

func TestHiddenExactLiteral(t *testing.T) {
	expectMatch(t, "abc", "abc", true)
	expectMatch(t, "abc", "abd", false)
	expectMatch(t, "abc", "ab", false)
	expectMatch(t, "ab", "abc", false)
}

func TestHiddenQuestionMarkNeedsExactlyOneCharacter(t *testing.T) {
	expectMatch(t, "ab", "a?", true)
	expectMatch(t, "a", "a?", false)
	expectMatch(t, "abc", "a?", false)
}

func TestHiddenQuestionMarkTakesAWholeRune(t *testing.T) {
	expectMatch(t, "héllo", "h?llo", true)
	expectMatch(t, "h情llo", "h?llo", true)
}

func TestHiddenTrailingStar(t *testing.T) {
	expectMatch(t, "prefix-anything", "prefix-*", true)
	expectMatch(t, "prefix-", "prefix-*", true)
	expectMatch(t, "prefi", "prefix-*", false)
}

func TestHiddenLeadingStarWithSuffix(t *testing.T) {
	expectMatch(t, "main.go", "*.go", true)
	expectMatch(t, "main.goo", "*.go", false)
	expectMatch(t, ".go", "*.go", true)
}

func TestHiddenStarBetweenLiterals(t *testing.T) {
	expectMatch(t, "user:42:name", "user:*:name", true)
	expectMatch(t, "user:42:mail", "user:*:name", false)
	expectMatch(t, "user:a:b:name", "user:*:name", true)
	expectMatch(t, "user::name", "user:*:name", true)
}

func TestHiddenTwoStarsInOnePattern(t *testing.T) {
	expectMatch(t, "a-x-b-y-c", "a*b*c", true)
	expectMatch(t, "a-x-c-y-b", "a*b*c", false)
}

func TestHiddenEscapedWildcardsAreLiteral(t *testing.T) {
	expectMatch(t, "a*b", `a\*b`, true)
	expectMatch(t, "axb", `a\*b`, false)
	expectMatch(t, "a?b", `a\?b`, true)
	expectMatch(t, "axb", `a\?b`, false)
}

func TestHiddenEscapedSuffixAfterStar(t *testing.T) {
	expectMatch(t, "file?", `*\?`, true)
	expectMatch(t, "files", `*\?`, false)
}

func TestHiddenRepeatedStarsCollapse(t *testing.T) {
	expectMatch(t, "abc", "a**c", true)
	expectMatch(t, "ac", "a***c", true)
	expectMatch(t, "ab", "a***c", false)
}

func TestHiddenStarThenQuestionMark(t *testing.T) {
	expectMatch(t, "abcd", "*?d", true)
	expectMatch(t, "d", "*?d", false)
}

func TestHiddenEmptyInputs(t *testing.T) {
	expectMatch(t, "", "", true)
	expectMatch(t, "", "?", false)
	expectMatch(t, "a", "", false)
	expectMatch(t, "", "*", true)
}

func TestHiddenNoCaseFoldsAsciiLetters(t *testing.T) {
	if !MatchNoCase("HELLO", "hello") {
		t.Errorf("MatchNoCase(%q, %q) = false, want true", "HELLO", "hello")
	}
	if !MatchNoCase("hello", "H?LLO") {
		t.Errorf("MatchNoCase(%q, %q) = false, want true", "hello", "H?LLO")
	}
	if MatchNoCase("hello", "help") {
		t.Errorf("MatchNoCase(%q, %q) = true, want false", "hello", "help")
	}
}

func TestHiddenMatchLimitReportsAStop(t *testing.T) {
	// One step per character is allowed, and this pattern needs one step more than the text has.
	matched, stopped := MatchLimit("abcdefghij", "abcdefghij?", 1)
	if matched || !stopped {
		t.Errorf("MatchLimit with a tiny budget = (matched %v, stopped %v), want (false, true)", matched, stopped)
	}
	matched, stopped = MatchLimit("abc", "a?c", 100)
	if !matched || stopped {
		t.Errorf("MatchLimit(%q, %q, 100) = (matched %v, stopped %v), want (true, false)", "abc", "a?c", matched, stopped)
	}
}

func TestHiddenAllowableRange(t *testing.T) {
	if low, high := Allowable("abc*"); low != "abc" || high != "abd" {
		t.Errorf("Allowable(%q) = (%q, %q), want (%q, %q)", "abc*", low, high, "abc", "abd")
	}
	if low, high := Allowable("abc"); low != "abc" || high != "abc" {
		t.Errorf("Allowable(%q) = (%q, %q), want (%q, %q)", "abc", low, high, "abc", "abc")
	}
	if low, high := Allowable(""); low != "" || high != "" {
		t.Errorf("Allowable(%q) = (%q, %q), want empty", "", low, high)
	}
}

func TestHiddenIsPatternChecksEveryCharacter(t *testing.T) {
	for _, text := range []string{"abc?", "*", "a*c"} {
		if !IsPattern(text) {
			t.Errorf("IsPattern(%q) = false, want true", text)
		}
	}
	if IsPattern("abc") {
		t.Errorf("IsPattern(%q) = true, want false", "abc")
	}
}
