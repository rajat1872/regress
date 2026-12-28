package levenshtein

import (
	"math"
	"testing"
)

// Narrow checks: each one covers a single part of the distance calculation or the scoring.

func expectDistance(t *testing.T, first, second string, params *Params, setup string, want int) {
	t.Helper()
	if got := Distance(first, second, params); got != want {
		t.Errorf("Distance(%q, %q) with %s = %d, want %d", first, second, setup, got, want)
	}
}

func expectScore(t *testing.T, call string, got, want float64) {
	t.Helper()
	if math.Abs(got-want) > 1e-9 {
		t.Errorf("%s = %.4f, want %.4f", call, got, want)
	}
}

func TestHiddenClassicDistance(t *testing.T) {
	expectDistance(t, "kitten", "sitting", nil, "default costs", 3)
}

func TestHiddenDistanceIsSymmetricWithDefaultCosts(t *testing.T) {
	expectDistance(t, "flaw", "lawn", nil, "default costs", 2)
	expectDistance(t, "lawn", "flaw", nil, "default costs", 2)
}

func TestHiddenInsertCost(t *testing.T) {
	expectDistance(t, "ac", "abc", NewParams().InsCost(5), "insert cost 5", 5)
}

func TestHiddenDeleteCost(t *testing.T) {
	expectDistance(t, "abc", "ac", NewParams().DelCost(4), "delete cost 4", 4)
}

func TestHiddenSubstituteOrDeleteAndInsert(t *testing.T) {
	expectDistance(t, "abc", "axc", NewParams(), "default costs", 1)
	expectDistance(t, "abc", "axc", NewParams().SubCost(5), "substitute cost 5", 2)
}

func TestHiddenCommonPrefixIsReported(t *testing.T) {
	distance, prefix, suffix := Calculate([]rune("prefix-a"), []rune("prefix-b"), 0, 1, 1, 1)
	if distance != 1 || prefix != 7 || suffix != 0 {
		t.Errorf("Calculate(%q, %q) = (distance %d, prefix %d, suffix %d), want (1, 7, 0)",
			"prefix-a", "prefix-b", distance, prefix, suffix)
	}
}

func TestHiddenCommonSuffixIsReported(t *testing.T) {
	distance, prefix, suffix := Calculate([]rune("a-suffix"), []rune("b-suffix"), 0, 1, 1, 1)
	if distance != 1 || prefix != 0 || suffix != 7 {
		t.Errorf("Calculate(%q, %q) = (distance %d, prefix %d, suffix %d), want (1, 0, 7)",
			"a-suffix", "b-suffix", distance, prefix, suffix)
	}
}

func TestHiddenEmptyFirstStringCostsInserts(t *testing.T) {
	expectDistance(t, "", "abc", NewParams().InsCost(2), "insert cost 2", 6)
}

func TestHiddenEmptySecondStringCostsDeletes(t *testing.T) {
	expectDistance(t, "abcd", "", NewParams().DelCost(3), "delete cost 3", 12)
}

func TestHiddenMaxCostStopsEarly(t *testing.T) {
	if got := Distance("abcdef", "uvwxyz", NewParams().MaxCost(2)); got <= 2 {
		t.Errorf("Distance(%q, %q) with max cost 2 = %d, want more than 2", "abcdef", "uvwxyz", got)
	}
}

func TestHiddenMaxCostEqualToTheDistanceIsExact(t *testing.T) {
	expectDistance(t, "kitten", "sitting", NewParams().MaxCost(3), "max cost 3", 3)
}

func TestHiddenMaxCostLengthGapShortcut(t *testing.T) {
	expectDistance(t, "xa", "abcdefgh", NewParams().MaxCost(2), "max cost 2", 6)
}

func TestHiddenLargeMaxCostMeansUnlimited(t *testing.T) {
	expectDistance(t, "kitten", "sitting", NewParams().MaxCost(100), "max cost 100", 3)
}

func TestHiddenSimilarityOfDisjointStrings(t *testing.T) {
	expectScore(t, `Similarity("abc", "xyz")`, Similarity("abc", "xyz", nil), 0)
}

func TestHiddenSimilarityWithEmptyStrings(t *testing.T) {
	expectScore(t, `Similarity("", "")`, Similarity("", "", nil), 1)
	expectScore(t, `Similarity("", "a")`, Similarity("", "a", nil), 0)
}

func TestHiddenMatchAddsAPrefixBonus(t *testing.T) {
	expectScore(t, `Similarity("password", "passwor1")`, Similarity("password", "passwor1", nil), 0.875)
	expectScore(t, `Match("password", "passwor1")`, Match("password", "passwor1", nil), 0.925)
}

func TestHiddenMatchGivesNoBonusBelowThreshold(t *testing.T) {
	expectScore(t, `Match("abcdef", "abxyzw")`, Match("abcdef", "abxyzw", nil), 2.0/6)
}

func TestHiddenMinScoreZeroesLowScores(t *testing.T) {
	expectScore(t, `Similarity("abcdef", "abxyzw") with min score 0.5`,
		Similarity("abcdef", "abxyzw", NewParams().MinScore(0.5)), 0)
	expectScore(t, `Similarity("abcdef", "abcdeX") with min score 0.5`,
		Similarity("abcdef", "abcdeX", NewParams().MinScore(0.5)), 5.0/6)
}

func TestHiddenMinScoreAboveOneIsNeverMet(t *testing.T) {
	expectScore(t, `Match("a", "a") with min score 1.5`, Match("a", "a", NewParams().MinScore(1.5)), 0)
}

func TestHiddenBonusScaleIsCapped(t *testing.T) {
	params := NewParams().BonusPrefix(5).BonusScale(0.5)
	if math.Abs(params.bonusScale-0.2) > 1e-9 {
		t.Errorf("BonusPrefix(5).BonusScale(0.5): scale = %v, want 0.2 so the bonus stays within 1", params.bonusScale)
	}
}

func TestHiddenCloneOfNilGivesDefaults(t *testing.T) {
	var missing *Params
	if clone := missing.Clone(); *clone != *NewParams() {
		t.Errorf("nil Params Clone() = %+v, want the defaults %+v", *clone, *NewParams())
	}
}

func TestHiddenNegativeScoreSettingsAreIgnored(t *testing.T) {
	params := NewParams().MinScore(-1).BonusThreshold(-0.5)
	if params.minScore != 0 || params.bonusThreshold != 0.7 {
		t.Errorf("MinScore(-1).BonusThreshold(-0.5): min score %v, threshold %v; want 0 and 0.7",
			params.minScore, params.bonusThreshold)
	}
}
