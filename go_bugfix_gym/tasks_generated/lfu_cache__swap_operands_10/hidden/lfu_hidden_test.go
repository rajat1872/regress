package lfu

import (
	"fmt"
	"sort"
	"testing"
)

// Narrow checks: each one covers a single rule of the frequency-ordered cache.
// Keys with the same use count may be evicted in any order, so no check depends on that order.

func use(cache *Cache, key string, times int) {
	for count := 0; count < times; count++ {
		cache.Get(key)
	}
}

func TestHiddenMissingKeyIsNil(t *testing.T) {
	cache := New()
	cache.Set("present", 1)
	if got := cache.Get("absent"); got != nil {
		t.Errorf("Get(absent) = %v, want nil", got)
	}
}

func TestHiddenSetOverwritesWithoutGrowing(t *testing.T) {
	cache := New()
	cache.Set("a", 1)
	cache.Set("a", 2)
	if got, length := cache.Get("a"), cache.Len(); got != 2 || length != 1 {
		t.Errorf("Set(a, 1), Set(a, 2): Get(a) = %v, Len() = %d; want 2 and 1", got, length)
	}
}

func TestHiddenEvictTakesTheLeastUsed(t *testing.T) {
	cache := New()
	cache.Set("a", 1)
	cache.Set("b", 2)
	cache.Set("c", 3)
	use(cache, "a", 2)
	use(cache, "b", 1)
	cache.Evict(1)
	if cache.Get("c") != nil || cache.Get("a") != 1 || cache.Get("b") != 2 {
		t.Errorf("a used 3 times, b twice, c once, Evict(1): want c gone and a, b kept")
	}
}

func TestHiddenEvictTwoTakesTheTwoLeastUsed(t *testing.T) {
	cache := New()
	cache.Set("a", 1)
	cache.Set("b", 2)
	cache.Set("c", 3)
	use(cache, "a", 2)
	use(cache, "b", 1)
	if evicted := cache.Evict(2); evicted != 2 {
		t.Errorf("Evict(2) on 3 keys returned %d, want 2", evicted)
	}
	if cache.Get("a") != 1 || cache.Get("b") != nil || cache.Get("c") != nil {
		t.Errorf("a used 3 times, b twice, c once, Evict(2): want only a kept")
	}
}

func TestHiddenOverwriteCountsAsAUse(t *testing.T) {
	cache := New()
	cache.Set("a", 1)
	cache.Set("b", 2)
	cache.Set("a", 10)
	cache.Evict(1)
	if cache.Get("b") != nil || cache.Get("a") != 10 {
		t.Errorf("Set a, Set b, Set a again, Evict(1): want b gone and a = 10 kept")
	}
}

func TestHiddenLenDropsAfterEvict(t *testing.T) {
	cache := New()
	for _, key := range []string{"a", "b", "c", "d"} {
		cache.Set(key, key)
	}
	cache.Evict(3)
	if got := cache.Len(); got != 1 {
		t.Errorf("4 keys, Evict(3): Len() = %d, want 1", got)
	}
}

func TestHiddenBoundsEvictDownToLowerBound(t *testing.T) {
	cache := New()
	cache.UpperBound = 4
	cache.LowerBound = 2
	for index := 0; index < 5; index++ {
		cache.Set(fmt.Sprint(index), index)
	}
	if got := cache.Len(); got != 2 {
		t.Errorf("UpperBound 4, LowerBound 2, Set 5 keys: Len() = %d, want 2", got)
	}
}

func TestHiddenBoundsStayOffWhenLowerBoundIsZero(t *testing.T) {
	cache := New()
	cache.UpperBound = 3
	for index := 0; index < 10; index++ {
		cache.Set(fmt.Sprint(index), index)
	}
	if got := cache.Len(); got != 10 {
		t.Errorf("UpperBound 3, LowerBound 0, Set 10 keys: Len() = %d, want 10", got)
	}
}

func TestHiddenBoundsKeepTheFrequentKey(t *testing.T) {
	cache := New()
	cache.UpperBound = 3
	cache.LowerBound = 1
	cache.Set("hot", "kept")
	use(cache, "hot", 3)
	for _, key := range []string{"b", "c", "d"} {
		cache.Set(key, key)
	}
	if got := cache.Get("hot"); got != "kept" || cache.Len() != 1 {
		t.Errorf("UpperBound 3, LowerBound 1, hot used 4 times then 3 new keys: Get(hot) = %v, Len() = %d; want kept and 1",
			got, cache.Len())
	}
}

func TestHiddenEvictionChannelGetsEveryEvictedEntry(t *testing.T) {
	evictions := make(chan Eviction, 5)
	cache := New()
	cache.EvictionChannel = evictions
	cache.Set("x", 1)
	cache.Set("y", 2)
	cache.Evict(2)
	close(evictions)
	var keys []string
	for eviction := range evictions {
		keys = append(keys, eviction.Key)
	}
	sort.Strings(keys)
	if fmt.Sprint(keys) != "[x y]" {
		t.Errorf("Set x, Set y, Evict(2): evicted keys = %v, want [x y]", keys)
	}
}

func TestHiddenEmptyFrequencyBucketsAreRemoved(t *testing.T) {
	cache := New()
	cache.Set("a", 1)
	cache.Set("b", 2)
	if got := cache.freqs.Len(); got != 1 {
		t.Errorf("Set a, Set b: %d use-count buckets, want 1", got)
	}
	cache.Get("a")
	if got := cache.freqs.Len(); got != 2 {
		t.Errorf("Set a, Set b, Get a: %d use-count buckets, want 2", got)
	}
	cache.Get("b")
	if got := cache.freqs.Len(); got != 1 {
		t.Errorf("Set a, Set b, Get a, Get b: %d use-count buckets, want 1", got)
	}
}
