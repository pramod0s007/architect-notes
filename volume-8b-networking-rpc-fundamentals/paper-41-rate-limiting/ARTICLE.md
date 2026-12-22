# Rate Limiting

*A rate limiter capped traffic at "5 requests per second" and every dashboard agreed it was working — until an on-call engineer noticed 15 requests land in the same 140-millisecond window, from three different load-balanced instances, each one insisting it had only allowed its share of 5. The limiter wasn't lying. It just wasn't limiting the thing anyone actually cared about.*

---

![Cover](diagrams/cover.png)

A counter that resets on a clock boundary:

```java
/**
 * Rate limiter that counts requests in fixed, non-overlapping clock windows
 * (e.g. [0,1000), [1000,2000), ...). Resets the counter to zero the instant
 * a new window starts.
 *
 * The clock is passed in explicitly (not System.currentTimeMillis()) so the
 * boundary-burst behavior below is exactly reproducible.
 */
public class FixedWindowLimiter {
    private final int maxRequestsPerWindow;
    private final long windowSizeMs;

    private long currentWindowStart = -1;
    private int countInWindow = 0;

    public FixedWindowLimiter(int maxRequestsPerWindow, long windowSizeMs) {
        this.maxRequestsPerWindow = maxRequestsPerWindow;
        this.windowSizeMs = windowSizeMs;
    }

    /** Returns true if the request at time nowMs is allowed. */
    public boolean allow(long nowMs) {
        long windowStart = (nowMs / windowSizeMs) * windowSizeMs;
        if (windowStart != currentWindowStart) {
            // New window: counter resets to zero, no memory of the previous window.
            currentWindowStart = windowStart;
            countInWindow = 0;
        }
        if (countInWindow < maxRequestsPerWindow) {
            countInWindow++;
            return true;
        }
        return false;
    }
}
```

This is the rate limiter most engineers reach for first, because it's the one that maps directly onto how the requirement is usually phrased out loud: "5 requests per second." **A fixed window is exactly that** — count requests in `[0,1000)`, reset to zero, count requests in `[1000,2000)`, repeat. Simple to reason about, cheap to implement, and it passes every load test that sends traffic evenly. It only breaks when traffic clusters near the edge of a window — which is precisely where real client retry logic and thundering herds like to cluster.

---

## The Actual Definition

Rate limiting exists to answer one question honestly: **"in any given trailing interval of time, how many requests actually happened?"** Every algorithm in this paper is really just a different way of tracking that count, with different tradeoffs between memory, precision, and correctness at the boundary. The three limiters below don't disagree on what "5 per second" means — they disagree on *when the counter is allowed to forget the past*.

- **Fixed window**: forgets everything the instant a new window starts, no matter how recently the old window ended.
- **Sliding window log**: never forgets anything until it's provably outside the trailing window — it has an exact memory of every request's timestamp.
- **Distributed / shared limiter**: extends whichever counting algorithm is in use across every process that needs to agree on the same count.

---

## Start Simple — When a Fixed Window Is Completely Fine

If traffic is smooth, low-volume, and not adversarial — an internal cron job hitting a partner API, a scheduled batch export — a fixed window limiter is simple, cheap, and its boundary imprecision never actually gets exercised. The failure mode below only matters once requests can cluster near a window edge, whether from a retrying client, a thundering herd, or genuinely bursty human traffic.

---

## The Pressure: The Counter Forgets Everything at the Boundary

![Fixed window: 5 + 5 requests, 180ms apart, both allowed](diagrams/diagram-41-1.png)

```java
public class Main {
    public static void main(String[] args) {
        FixedWindowLimiter limiter = new FixedWindowLimiter(5, 1000);

        // 5 requests clustered just BEFORE the t=1000 window boundary.
        long[] beforeBoundary = {900, 920, 940, 960, 980};
        // 5 requests clustered just AFTER the t=1000 window boundary.
        long[] afterBoundary = {1010, 1020, 1040, 1060, 1080};
        // ...
    }
}
```

Verified output:

```
Requests just before the window boundary (window [0,1000)):
  t=900ms -> ALLOWED
  t=920ms -> ALLOWED
  t=940ms -> ALLOWED
  t=960ms -> ALLOWED
  t=980ms -> ALLOWED
Requests just after the window boundary (window [1000,2000)):
  t=1010ms -> ALLOWED
  t=1020ms -> ALLOWED
  t=1040ms -> ALLOWED
  t=1060ms -> ALLOWED
  t=1080ms -> ALLOWED

Total allowed: 10 requests in a 180ms span, against a configured limit of 5 requests per 1000ms.
That's 10 requests in 180ms -- roughly 2x the intended rate, because the counter resets to zero at the window boundary with no memory of the previous window.
```

Every individual window is, in isolation, correctly enforcing "at most 5." **The limiter isn't buggy in the sense of doing arithmetic wrong — it's answering a subtly different question than the one that was asked.** "At most 5 per calendar-aligned second" and "at most 5 in any trailing second" sound identical in a requirements doc and are not the same guarantee, and the gap between them is exactly one clock boundary wide.

---

## The Fix: Remember the Actual Timestamps, Not Just a Count

![Sliding window log: same 10 requests, second batch rejected](diagrams/diagram-41-2.png)

```java
import java.util.ArrayDeque;
import java.util.Deque;

/**
 * Rate limiter that keeps a log of the actual timestamps of allowed requests
 * and only counts requests inside a continuously sliding window
 * [nowMs - windowSizeMs, nowMs] -- not a fixed, resetting window.
 *
 * This fixes the boundary-burst problem: there is no "reset to zero" moment,
 * so a request is only allowed if fewer than maxRequests happened in the
 * *trailing* windowSizeMs, no matter where that window falls on the clock.
 */
public class SlidingWindowLogLimiter {
    private final int maxRequestsPerWindow;
    private final long windowSizeMs;
    private final Deque<Long> requestLog = new ArrayDeque<>();

    public SlidingWindowLogLimiter(int maxRequestsPerWindow, long windowSizeMs) {
        this.maxRequestsPerWindow = maxRequestsPerWindow;
        this.windowSizeMs = windowSizeMs;
    }

    /** Returns true if the request at time nowMs is allowed. */
    public boolean allow(long nowMs) {
        long windowStart = nowMs - windowSizeMs;
        // Evict log entries that have fallen out of the trailing window.
        while (!requestLog.isEmpty() && requestLog.peekFirst() <= windowStart) {
            requestLog.pollFirst();
        }
        if (requestLog.size() < maxRequestsPerWindow) {
            requestLog.addLast(nowMs);
            return true;
        }
        return false;
    }
}
```

Replaying the exact same 10-request timeline against a limiter that tracks a trailing window instead of a fixed one:

```
Same 5 requests just before the old fixed-window boundary:
  t=900ms -> ALLOWED
  t=920ms -> ALLOWED
  t=940ms -> ALLOWED
  t=960ms -> ALLOWED
  t=980ms -> ALLOWED
Same 5 requests just after the old fixed-window boundary:
  t=1010ms -> REJECTED
  t=1020ms -> REJECTED
  t=1040ms -> REJECTED
  t=1060ms -> REJECTED
  t=1080ms -> REJECTED

Total allowed: 5 requests, against a configured limit of 5 requests per trailing 1000ms.
No boundary burst: the second batch is rejected because the trailing 1000ms window at t=1010..1080 still contains the first 5 requests (900..980), which haven't aged out yet.
```

**There is no moment where this limiter's memory resets to zero.** At every point in time it asks the same question — "how many requests happened in the trailing `windowSizeMs`?" — and the answer is exact, because it's kept an exact log of when every still-relevant request happened. The cost is real (a log entry per request instead of a single integer), but the boundary burst is gone entirely, not just made smaller.

---

## The Next Pressure: One Correct Limiter Per Instance Isn't One Correct Limiter

![3 instances, 3 local limiters: global cap blown 3x](diagrams/diagram-41-3.png)

The sliding window log is provably correct — for a single process. Put it behind a load balancer fanning traffic across three app instances, each with its own in-memory copy, and the algorithm's correctness stops mattering:

```java
/**
 * One backend app instance behind a load balancer. Each instance owns its
 * own in-process SlidingWindowLogLimiter, so it can only see and count the
 * requests that were routed to *it* -- it has no visibility into what the
 * other instances are allowing.
 */
public class AppInstance {
    private final String name;
    private final SlidingWindowLogLimiter localLimiter;

    public AppInstance(String name, int maxRequestsPerWindow, long windowSizeMs) {
        this.name = name;
        this.localLimiter = new SlidingWindowLogLimiter(maxRequestsPerWindow, windowSizeMs);
    }

    public String getName() {
        return name;
    }

    public boolean handleRequest(long nowMs) {
        return localLimiter.allow(nowMs);
    }
}
```

15 requests, round-robin across 3 instances, all inside one 1000ms window:

```
=== Scenario 1: each instance has its own local limiter ===
  t=100ms routed to instance-A -> ALLOWED
  t=110ms routed to instance-B -> ALLOWED
  t=120ms routed to instance-C -> ALLOWED
  t=130ms routed to instance-A -> ALLOWED
  t=140ms routed to instance-B -> ALLOWED
  t=150ms routed to instance-C -> ALLOWED
  t=160ms routed to instance-A -> ALLOWED
  t=170ms routed to instance-B -> ALLOWED
  t=180ms routed to instance-C -> ALLOWED
  t=190ms routed to instance-A -> ALLOWED
  t=200ms routed to instance-B -> ALLOWED
  t=210ms routed to instance-C -> ALLOWED
  t=220ms routed to instance-A -> ALLOWED
  t=230ms routed to instance-B -> ALLOWED
  t=240ms routed to instance-C -> ALLOWED
Total allowed globally: 15 requests in a single 1000ms window, against a configured GLOBAL limit of 5.
Each instance individually obeyed its own 5-per-window cap; the global cap was blown by 3x because none of the 3 instances know about the other 2.
```

**CONFIRMED FAILURE**: every individual instance can point at its own logs and correctly claim "I never allowed more than 5." All three are telling the truth, and the system as a whole still let through triple the configured limit — because "the limit" was never actually a single number anyone was checking against; it was three independent, unsynchronized copies of that number.

The fix is not a smarter algorithm — the sliding window log itself is unchanged. It's making the count itself shared instead of local:

```java
/**
 * A centralized rate limiter shared by every app instance -- standing in for
 * a real deployment's shared store (e.g. a Redis counter) that all instances
 * call out to instead of keeping their own local count.
 *
 * Because there is exactly one SlidingWindowLogLimiter backing every
 * instance's calls, the global cap is enforced no matter how many instances
 * are running or how requests are distributed across them.
 */
public class SharedRateLimiter {
    private final SlidingWindowLogLimiter sharedLimiter;

    public SharedRateLimiter(int maxRequestsPerWindow, long windowSizeMs) {
        this.sharedLimiter = new SlidingWindowLogLimiter(maxRequestsPerWindow, windowSizeMs);
    }

    /** Called by every app instance in place of a local limiter. */
    public synchronized boolean allow(long nowMs) {
        return sharedLimiter.allow(nowMs);
    }
}
```

Replaying the identical 15-request timeline through one limiter shared by all three instances (standing in for a real deployment's shared store, e.g. a Redis counter every instance calls out to):

```
=== Scenario 2: all instances share one centralized limiter ===
  t=100ms routed to instance-A -> ALLOWED
  t=110ms routed to instance-B -> ALLOWED
  t=120ms routed to instance-C -> ALLOWED
  t=130ms routed to instance-A -> ALLOWED
  t=140ms routed to instance-B -> ALLOWED
  t=150ms routed to instance-C -> REJECTED
  t=160ms routed to instance-A -> REJECTED
  t=170ms routed to instance-B -> REJECTED
  t=180ms routed to instance-C -> REJECTED
  t=190ms routed to instance-A -> REJECTED
  t=200ms routed to instance-B -> REJECTED
  t=210ms routed to instance-C -> REJECTED
  t=220ms routed to instance-A -> REJECTED
  t=230ms routed to instance-B -> REJECTED
  t=240ms routed to instance-C -> REJECTED
Total allowed globally: 5 requests in a single 1000ms window, against a configured GLOBAL limit of 5.
Correctly capped at 5, regardless of which instance each request landed on, because every instance is checking the same counter.
```

**FIXED**: the algorithm didn't change — the exact same `SlidingWindowLogLimiter` class is doing the counting in both scenarios. What changed is that there is now exactly one instance of it, and every app node calls into that one instance instead of keeping its own. A correct algorithm run N times independently can produce up to N times the intended limit; the fix was never about the math, it was about the topology.

---

## Comparing the Three Approaches

| Approach | Boundary burst | Global correctness across instances | Cost |
|----------|-----------------|--------------------------------------|------|
| Fixed window counter | Yes — up to 2x at the boundary | Only if every instance's window aligns perfectly (rare) | One integer per instance |
| Sliding window log | No | No — each instance's log is still local | One timestamp per request, per instance |
| Shared/centralized limiter | No | Yes | Network round-trip per check; shared store becomes a dependency |

---

## When NOT to Reach for a Shared Limiter

- **A single-instance service, or a limit that's genuinely meant to be per-instance** (e.g. "each replica may use at most 5 connections to its own local resource") — there's no global count to get wrong if the limit was never meant to be global.
- **The shared store's own latency and availability would hurt more than an occasionally-blown local limit** — a centralized limiter adds a network hop and a new dependency to every request path; for a soft, best-effort limit, that tradeoff may not be worth it.
- **Traffic never clusters near a window boundary in practice** — see "Start Simple." A fixed window is fine until something makes it not fine.

---

## Interview: Why Doesn't Adding More Instances Just Multiply Your Rate Limit?

**Question:** You have a rate limiter enforcing "100 requests per second" on a single instance. You scale out to 5 instances behind a load balancer. What happens to your actual limit?

**Weak answer:** "It stays 100 per second, the load balancer just spreads it out."

**Strong answer:**
*"It depends entirely on where the counter lives. If each of the 5 instances keeps its own independent counter, the system-wide limit is now effectively 500 per second, not 100 — every instance is correctly enforcing its own local cap, but the load balancer has just made it easy to spread traffic evenly enough that all 5 caps get hit simultaneously. The rate-limiting algorithm itself — fixed window, sliding window, token bucket, whatever — is orthogonal to this problem; a perfectly correct algorithm run independently N times can enforce up to N times the intended limit, in the worst case where the load balancer spreads traffic evenly enough for every instance's cap to be hit at once. The only fix is making the counter itself shared, typically via a fast external store like Redis that every instance calls into, so there's exactly one count being checked no matter how many instances are handling requests. That shared store then becomes part of the request's critical path and its own point of failure — which is the real tradeoff a distributed rate limiter is making, not a smarter counting algorithm."*

---

## Key Takeaways

- **A fixed window counter resets its memory at a clock boundary**, which lets roughly 2x the intended rate through in the worst case, right at that boundary.
- **A sliding window log fixes the boundary burst** by keeping an exact timestamp history instead of a single resettable integer — at the cost of memory proportional to request volume.
- **Neither algorithm survives multiple instances unmodified** — a correct per-instance limiter enforces a correct *per-instance* limit, which is a different, larger number than the intended global limit.
- **The fix for multi-instance drift isn't a better algorithm, it's a shared counter** — the same sliding-window-log logic, called from a single shared location instead of duplicated per instance.
- Every rate limiter design question really reduces to two independent choices: which counting algorithm, and where does its state actually live.
