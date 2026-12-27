package shellquote

import (
	"math/rand"
	"reflect"
	"testing"
	"testing/quick"
)

// this is called bothtest because it tests Split and Join together

func TestJoinSplit(t *testing.T) {
	f := func(strs []string) bool {
		// Join, then split, the input
		combined := Join(strs...)
		split, err := Split(combined)
		if err != nil {
			t.Logf("Error splitting %#v: %v", combined, err)
			return false
		}
		if !reflect.DeepEqual(strs, split) {
			t.Logf("Input %q did not match output %q", strs, split)
			return false
		}
		return true
	}
	// Fixed seed, so every run checks the same inputs.
	config := &quick.Config{Rand: rand.New(rand.NewSource(1))}
	if err := quick.Check(f, config); err != nil {
		t.Error(err)
	}
}
