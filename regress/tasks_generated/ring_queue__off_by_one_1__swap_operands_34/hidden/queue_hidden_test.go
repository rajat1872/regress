package queue

import "testing"

// Narrow checks: each one covers a single rule of the ring buffer.

func expectPanic(t *testing.T, call string, action func()) {
	t.Helper()
	defer func() {
		if recover() == nil {
			t.Errorf("%s did not panic, want a panic", call)
		}
	}()
	action()
}

func TestHiddenFirstInFirstOut(t *testing.T) {
	queue := New()
	queue.Add("a")
	queue.Add("b")
	queue.Add("c")
	for _, want := range []string{"a", "b", "c"} {
		if got := queue.Remove(); got != want {
			t.Errorf("Add a, b, c then Remove = %v, want %v", got, want)
		}
	}
}

func TestHiddenPeekDoesNotRemove(t *testing.T) {
	queue := New()
	queue.Add(7)
	queue.Peek()
	if queue.Length() != 1 || queue.Peek() != 7 {
		t.Errorf("after Add(7) and Peek: Length() = %d, Peek() = %v; want 1 and 7", queue.Length(), queue.Peek())
	}
}

func TestHiddenGrowingKeepsOrder(t *testing.T) {
	queue := New()
	for value := 0; value < 40; value++ {
		queue.Add(value)
	}
	for index := 0; index < 40; index++ {
		if got := queue.Get(index); got != index {
			t.Fatalf("Add 0..39, Get(%d) = %v, want %d", index, got, index)
		}
	}
}

func TestHiddenGrowingWhileWrappedKeepsOrder(t *testing.T) {
	queue := New()
	for value := 0; value < 16; value++ {
		queue.Add(value)
	}
	for count := 0; count < 10; count++ {
		queue.Remove()
	}
	for value := 16; value < 36; value++ {
		queue.Add(value)
	}
	for want := 10; want < 36; want++ {
		if got := queue.Remove(); got != want {
			t.Fatalf("Add 0..15, Remove 10, Add 16..35, then Remove = %v, want %d", got, want)
		}
	}
}

func TestHiddenShrinkingKeepsOrder(t *testing.T) {
	queue := New()
	for value := 0; value < 100; value++ {
		queue.Add(value)
	}
	for count := 0; count < 90; count++ {
		queue.Remove()
	}
	for index := 0; index < 10; index++ {
		if got := queue.Get(index); got != 90+index {
			t.Fatalf("Add 0..99, Remove 90, Get(%d) = %v, want %d", index, got, 90+index)
		}
	}
}

func TestHiddenShrinkingHalvesTheBuffer(t *testing.T) {
	queue := New()
	for value := 0; value < 64; value++ {
		queue.Add(value)
	}
	for count := 0; count < 48; count++ {
		queue.Remove()
	}
	if len(queue.buf) != 32 {
		t.Errorf("Add 64, Remove 48: buffer size = %d, want 32", len(queue.buf))
	}
}

func TestHiddenLengthTracksAddsAndRemoves(t *testing.T) {
	queue := New()
	for value := 0; value < 5; value++ {
		queue.Add(value)
	}
	queue.Remove()
	queue.Remove()
	if queue.Length() != 3 {
		t.Errorf("Add 5, Remove 2: Length() = %d, want 3", queue.Length())
	}
}

func TestHiddenGetMinusOneIsTheLastElement(t *testing.T) {
	queue := New()
	queue.Add("first")
	queue.Add("last")
	if got := queue.Get(-1); got != "last" {
		t.Errorf("Add first, last: Get(-1) = %v, want last", got)
	}
}

func TestHiddenGetMinusLengthIsTheFirstElement(t *testing.T) {
	queue := New()
	queue.Add("first")
	queue.Add("middle")
	queue.Add("last")
	if got := queue.Get(-3); got != "first" {
		t.Errorf("Add first, middle, last: Get(-3) = %v, want first", got)
	}
}

func TestHiddenGetAtLengthPanics(t *testing.T) {
	queue := New()
	queue.Add(1)
	queue.Add(2)
	expectPanic(t, "Get(2) on a queue of 2", func() { queue.Get(2) })
}

func TestHiddenRemoveDropsItsReference(t *testing.T) {
	queue := New()
	queue.Add("held")
	queue.Remove()
	if queue.buf[0] != nil {
		t.Errorf("Add then Remove: the buffer still holds %v, want nil so it can be collected", queue.buf[0])
	}
}
