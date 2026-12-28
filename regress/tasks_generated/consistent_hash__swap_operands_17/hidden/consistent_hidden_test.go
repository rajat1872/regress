package consistent

import (
	"fmt"
	"hash/crc32"
	"hash/fnv"
	"math"
	"sort"
	"strings"
	"testing"
)

// Narrow checks: each one covers a single rule of the hash ring.

func ringOf(members ...string) *Consistent {
	ring := New()
	for _, member := range members {
		ring.Add(member)
	}
	return ring
}

func ownerOf(t *testing.T, ring *Consistent, key string) string {
	t.Helper()
	owner, err := ring.Get(key)
	if err != nil {
		t.Fatalf("Get(%q) returned error %v", key, err)
	}
	return owner
}

func sampleKeys() []string {
	var keys []string
	for index := 0; index < 200; index++ {
		keys = append(keys, fmt.Sprintf("key-%d", index))
	}
	return keys
}

func TestHiddenReplicaCountFollowsTheSetting(t *testing.T) {
	ring := New()
	ring.NumberOfReplicas = 5
	ring.Add("only")
	if len(ring.circle) != 5 || len(ring.sortedHashes) != 5 {
		t.Errorf("NumberOfReplicas 5, Add(only): %d points on the ring, %d sorted hashes; want 5 and 5",
			len(ring.circle), len(ring.sortedHashes))
	}
}

func TestHiddenSearchFindsTheNextPointClockwise(t *testing.T) {
	ring := ringOf("a", "b", "c")
	for index, hash := range ring.sortedHashes[:len(ring.sortedHashes)-1] {
		if got := ring.search(hash); got != index+1 {
			t.Fatalf("search(hash of point %d) = %d, want %d (the next point)", index, got, index+1)
		}
	}
}

func TestHiddenSearchWrapsAroundTheRing(t *testing.T) {
	ring := ringOf("a", "b", "c")
	if got := ring.search(math.MaxUint32); got != 0 {
		t.Errorf("search(max uint32) = %d, want 0 (wrap to the first point)", got)
	}
}

func TestHiddenMembersListsEveryMember(t *testing.T) {
	ring := ringOf("a", "b", "c")
	ring.Remove("b")
	members := ring.Members()
	sort.Strings(members)
	if got := strings.Join(members, " "); got != "a c" {
		t.Errorf("Add a, b, c, Remove b: Members() = [%s], want [a c]", got)
	}
}

func TestHiddenRemovingAMemberMovesOnlyItsKeys(t *testing.T) {
	ring := ringOf("a", "b", "c")
	before := map[string]string{}
	for _, key := range sampleKeys() {
		before[key] = ownerOf(t, ring, key)
	}
	ring.Remove("b")
	for _, key := range sampleKeys() {
		after := ownerOf(t, ring, key)
		if after == "b" || (before[key] != "b" && after != before[key]) {
			t.Fatalf("Add a, b, c, Remove b: key %q moved from %s to %s", key, before[key], after)
		}
	}
}

func TestHiddenAddingAMemberOnlyTakesKeys(t *testing.T) {
	ring := ringOf("a", "b", "c")
	before := map[string]string{}
	for _, key := range sampleKeys() {
		before[key] = ownerOf(t, ring, key)
	}
	ring.Add("d")
	for _, key := range sampleKeys() {
		if after := ownerOf(t, ring, key); after != before[key] && after != "d" {
			t.Fatalf("Add a, b, c, then d: key %q moved from %s to %s", key, before[key], after)
		}
	}
}

func TestHiddenSetReplacesTheMembers(t *testing.T) {
	ring := ringOf("a", "b")
	ring.Set([]string{"x", "y", "a"})
	members := ring.Members()
	sort.Strings(members)
	if got := strings.Join(members, " "); got != "a x y" || len(ring.circle) != 60 {
		t.Errorf("Add a, b, Set([x y a]): Members() = [%s] with %d ring points, want [a x y] with 60", got, len(ring.circle))
	}
}

func TestHiddenGetTwoGivesTwoDifferentMembers(t *testing.T) {
	ring := ringOf("a", "b", "c")
	for _, key := range sampleKeys() {
		first, second, err := ring.GetTwo(key)
		if err != nil || first == second || first != ownerOf(t, ring, key) {
			t.Fatalf("GetTwo(%q) = (%q, %q, %v), want two different members, the first one = Get(%q)",
				key, first, second, err, key)
		}
	}
}

func TestHiddenGetTwoWithOneMember(t *testing.T) {
	ring := ringOf("solo")
	first, second, err := ring.GetTwo("anything")
	if first != "solo" || second != "" || err != nil {
		t.Errorf("one member, GetTwo(anything) = (%q, %q, %v), want (solo, \"\", nil)", first, second, err)
	}
}

func TestHiddenGetNStopsAtTheMemberCount(t *testing.T) {
	ring := ringOf("a", "b", "c")
	owners, err := ring.GetN("some-key", 5)
	unique := map[string]bool{}
	for _, owner := range owners {
		unique[owner] = true
	}
	if err != nil || len(owners) != 3 || len(unique) != 3 {
		t.Errorf("3 members, GetN(some-key, 5) = %v, %v; want the 3 members once each", owners, err)
	}
}

func TestHiddenGetNStartsWithTheOwner(t *testing.T) {
	ring := ringOf("a", "b", "c", "d")
	for _, key := range sampleKeys()[:50] {
		owners, err := ring.GetN(key, 2)
		if err != nil || len(owners) != 2 || owners[0] != ownerOf(t, ring, key) || owners[0] == owners[1] {
			t.Fatalf("GetN(%q, 2) = %v, %v; want [Get(%q), another member]", key, owners, err, key)
		}
	}
}

func TestHiddenEmptyRingErrors(t *testing.T) {
	ring := New()
	if _, _, err := ring.GetTwo("key"); err != ErrEmptyCircle {
		t.Errorf("empty ring, GetTwo(key) error = %v, want %v", err, ErrEmptyCircle)
	}
	if _, err := ring.GetN("key", 2); err != ErrEmptyCircle {
		t.Errorf("empty ring, GetN(key, 2) error = %v, want %v", err, ErrEmptyCircle)
	}
}

func TestHiddenHashesMatchTheStandardAlgorithms(t *testing.T) {
	ring := New()
	long := strings.Repeat("long-key-", 10)
	for _, key := range []string{"short", long} {
		if got, want := ring.hashKey(key), crc32.ChecksumIEEE([]byte(key)); got != want {
			t.Errorf("CRC-32 hash of a %d-byte key = %d, want %d", len(key), got, want)
		}
	}
	ring.UseFnv = true
	reference := fnv.New32a()
	reference.Write([]byte("short"))
	if got := ring.hashKey("short"); got != reference.Sum32() {
		t.Errorf("FNV-1a hash of %q = %d, want %d", "short", got, reference.Sum32())
	}
}
