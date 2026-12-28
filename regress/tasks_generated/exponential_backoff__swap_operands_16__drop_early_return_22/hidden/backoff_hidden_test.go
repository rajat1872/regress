package backoff

import (
	"testing"
	"time"
)

// Narrow checks: each one covers a single rule of the backoff schedule.
// Jitter is off (RandomizationFactor 0) or the random value is passed in, so results are exact.

func withoutJitter(initial time.Duration, multiplier float64, maxInterval time.Duration) *ExponentialBackOff {
	backOff := NewExponentialBackOff()
	backOff.InitialInterval = initial
	backOff.RandomizationFactor = 0
	backOff.Multiplier = multiplier
	backOff.MaxInterval = maxInterval
	backOff.Reset()
	return backOff
}

func expectDelays(t *testing.T, setup string, backOff *ExponentialBackOff, want ...time.Duration) {
	t.Helper()
	for index, expected := range want {
		if got := backOff.NextBackOff(); got != expected {
			t.Errorf("%s: delay #%d = %v, want %v", setup, index+1, got, expected)
			return
		}
	}
}

func TestHiddenConstructorUsesTheDefaults(t *testing.T) {
	backOff := NewExponentialBackOff()
	if backOff.InitialInterval != 500*time.Millisecond || backOff.RandomizationFactor != 0.5 ||
		backOff.Multiplier != 1.5 || backOff.MaxInterval != time.Minute {
		t.Errorf("NewExponentialBackOff() = %+v, want 500ms, 0.5, 1.5, 1m", *backOff)
	}
}

func TestHiddenFirstDelayIsTheInitialInterval(t *testing.T) {
	expectDelays(t, "initial 100ms, multiplier 2, max 1m", withoutJitter(100*time.Millisecond, 2, time.Minute),
		100*time.Millisecond)
}

func TestHiddenDelayGrowsByTheMultiplier(t *testing.T) {
	expectDelays(t, "initial 100ms, multiplier 3, max 1m", withoutJitter(100*time.Millisecond, 3, time.Minute),
		100*time.Millisecond, 300*time.Millisecond, 900*time.Millisecond)
}

func TestHiddenDelayStopsAtMaxInterval(t *testing.T) {
	expectDelays(t, "initial 1s, multiplier 2, max 3s", withoutJitter(time.Second, 2, 3*time.Second),
		time.Second, 2*time.Second, 3*time.Second, 3*time.Second)
}

func TestHiddenGrowthWithoutACap(t *testing.T) {
	expectDelays(t, "initial 1s, multiplier 10, no max", withoutJitter(time.Second, 10, 0),
		time.Second, 10*time.Second, 100*time.Second)
}

func TestHiddenFractionalGrowthRoundsDown(t *testing.T) {
	expectDelays(t, "initial 4ns, multiplier 1.5, max 1s", withoutJitter(4, 1.5, time.Second), 4, 6, 9, 13)
}

func TestHiddenResetStartsTheScheduleOver(t *testing.T) {
	backOff := withoutJitter(time.Second, 2, time.Minute)
	backOff.NextBackOff()
	backOff.NextBackOff()
	backOff.Reset()
	expectDelays(t, "initial 1s, multiplier 2, two delays, then Reset", backOff, time.Second)
}

func TestHiddenJitterLowestRandomGivesTheLowEnd(t *testing.T) {
	if got := getRandomValueFromInterval(0.5, 0, time.Second); got != 500*time.Millisecond {
		t.Errorf("interval 1s, randomization 0.5, random 0: delay = %v, want 500ms", got)
	}
}

func TestHiddenJitterMidpointGivesTheInterval(t *testing.T) {
	if got := getRandomValueFromInterval(0.5, 0.5, 1000); got != 1000 {
		t.Errorf("interval 1000ns, randomization 0.5, random 0.5: delay = %v, want 1µs", got)
	}
}

func TestHiddenJitterHighestRandomGivesTheHighEnd(t *testing.T) {
	if got := getRandomValueFromInterval(0.25, 0.999, 1000); got != 1250 {
		t.Errorf("interval 1000ns, randomization 0.25, random 0.999: delay = %v, want 1.25µs", got)
	}
}

func TestHiddenNoJitterReturnsTheIntervalExactly(t *testing.T) {
	if got := getRandomValueFromInterval(0, 0.9, 1234); got != 1234 {
		t.Errorf("interval 1234ns, randomization 0, random 0.9: delay = %v, want 1.234µs", got)
	}
}

func TestHiddenConstantBackOffKeepsItsInterval(t *testing.T) {
	backOff := NewConstantBackOff(250 * time.Millisecond)
	backOff.NextBackOff()
	backOff.Reset()
	if got := backOff.NextBackOff(); got != 250*time.Millisecond {
		t.Errorf("NewConstantBackOff(250ms), after Reset: delay = %v, want 250ms", got)
	}
}

func TestHiddenStopIsMinusOne(t *testing.T) {
	if got := new(StopBackOff).NextBackOff(); got != -1 {
		t.Errorf("StopBackOff delay = %d, want -1", got)
	}
}
