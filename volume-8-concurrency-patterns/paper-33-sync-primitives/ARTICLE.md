# Sync Primitives — Locks, Semaphores, and When They Lie to You

*`volatile` looks like it should fix a race condition. It doesn't — not for the race that actually shows up in production. This paper shows the lost-update bug that `volatile` cannot fix, the two primitives that can, and the mental model for choosing between them.*

---

![Cover](diagrams/cover.png)

A request-counting middleware tracked in-flight requests with a plain field:

```java
class RequestCounter {
    private int inFlight = 0;

    void requestStarted() {
        inFlight++;
    }

    void requestFinished() {
        inFlight--;
    }

    int getInFlight() {
        return inFlight;
    }
}
```

Under load testing at 50,000 start-then-finish request pairs across 20 threads, the counter should return to exactly 0 once every request finishes. It didn't — it drifted by anywhere from a few dozen to several hundred, sometimes even negative, differently on every run. Nothing threw. No exception, no log line. The count was just quietly wrong.

**That is a lost update**, and it happens because `inFlight++` is not one operation — it's three: read the current value, add one, write it back. If two threads both read `inFlight` as 5 before either writes back 6, one increment is silently lost. Under real load, this happens constantly.

---

## The Actual Definition

The Java Language Specification separates two concerns that this bug conflates — happens-before ordering in JLS §17.4, and the non-atomicity of compound operators like `++` on shared variables in JLS §15.26 (a distinction spelled out in practical terms in Brian Goetz's *Java Concurrency in Practice*, 2006):

- **Visibility** — when one thread writes a value, when does another thread see it?
- **Atomicity** — when an operation has multiple steps (read-modify-write), can it be interrupted partway by another thread?

`volatile` solves visibility only. It guarantees every read sees the latest write, with a defined happens-before ordering. It does **nothing** for atomicity — a `volatile int` being incremented by two threads at once still loses updates, because `++` is still three separate steps regardless of the field's visibility guarantee.

---

## Start Simple — Single-Threaded, No Primitive Needed

```java
class SingleThreadedCounter {
    private int count = 0;

    void increment() {
        count++;
    }
}
```

No synchronization primitive of any kind is needed here — there's exactly one thread, so there's no concurrent access to race against. **The need for a sync primitive appears the instant a second thread can observe or mutate the same mutable state concurrently** — not before, and the specific primitive you need depends on exactly what kind of race that second thread introduces.

---

## The Pressure: volatile Doesn't Fix This

![volatile fixes visibility, not atomicity — the increment still races](diagrams/diagram-33-1.png)

The instinctive first fix — add `volatile` — looks reasonable and is completely insufficient:

```java
class RequestCounterVolatile {
    private volatile int inFlight = 0; // visibility: fixed. atomicity: still broken.

    void requestStarted() {
        inFlight++; // still read-modify-write, still three separate steps
    }
}
```

Run the same 20-thread, 50,000-request test against this version and the drift is still there. `volatile` guarantees that when a thread reads `inFlight`, it sees the most recent write from any thread — it says nothing about whether two threads can interleave their read-modify-write sequences. The bug was never about visibility. It was always about atomicity, and `volatile` was never going to fix it.

---

## The Fix: Atomicity, Not Just Visibility

Two independent, correct fixes exist. The first: make the whole operation exclusive with a lock.

```java
class RequestCounterSynchronized {
    private int inFlight = 0;

    synchronized void requestStarted() {
        inFlight++;
    }

    synchronized void requestFinished() {
        inFlight--;
    }

    synchronized int getInFlight() {
        return inFlight;
    }
}
```

`synchronized` gives both visibility (it establishes a happens-before edge on lock release/acquire) and atomicity (only one thread executes the block at a time). The second fix: use a primitive whose increment is atomic by construction, without ever taking a lock.

```java
class RequestCounterAtomic {
    private final AtomicInteger inFlight = new AtomicInteger(0);

    void requestStarted() {
        inFlight.incrementAndGet(); // a single hardware compare-and-swap loop, not read-then-write
    }

    void requestFinished() {
        inFlight.decrementAndGet();
    }

    int getInFlight() {
        return inFlight.get();
    }
}
```

`AtomicInteger.incrementAndGet()` is guaranteed atomic via an underlying compare-and-swap: conceptually, read the value, compute the new value, and retry if someone else changed it first. (On x86, the JIT typically compiles this down to a single hardware fetch-and-add instruction rather than an actual software retry loop — the CAS-retry model is the correct mental model and the documented Java-level guarantee, even when the compiled result is a single non-looping instruction.) Either way, no thread ever blocks waiting for a lock; contention shows up as a retry at worst, not a wait.

![Two ways to make read-modify-write atomic: a lock, or a hardware CAS loop](diagrams/diagram-33-2.png)

---

## The Wrong Direction: A Lock Per Field Instead of Per Invariant

The overcorrection: wrapping every individual field access in its own separate lock, rather than protecting the invariant that spans them.

```java
class BrokenTransferCounter {
    private final Object inFlightLock = new Object();
    private final Object completedLock = new Object();
    private int inFlight = 0;
    private int completed = 0;

    void requestFinished() {
        synchronized (inFlightLock) { inFlight--; }
        // <-- a second thread can observe inFlight decremented but completed not yet incremented
        synchronized (completedLock) { completed++; }
    }
}
```

Each individual field update is now "thread-safe" in isolation, but the invariant "`inFlight` + `completed` always equals total requests started" can be observed broken by another thread reading between the two synchronized blocks. **Locking per-field doesn't protect the relationship between fields — only locking the entire operation that must appear atomic does.** This is a more subtle version of the same lesson: know what invariant you're actually protecting before deciding what to put inside the lock.

![Locking each field separately doesn't protect their relationship](diagrams/diagram-33-3.png)

---

## Semaphores — Bounded Concurrency, Not Just Exclusive Access

A lock (via `synchronized` or `ReentrantLock`) permits exactly one holder. Sometimes the correct number isn't one — it's N, some fixed pool size:

```java
class ConnectionPool {
    private final Semaphore permits;

    ConnectionPool(int maxConcurrent) {
        this.permits = new Semaphore(maxConcurrent);
    }

    void useConnection(Runnable work) throws InterruptedException {
        permits.acquire();
        try {
            work.run();
        } finally {
            permits.release();
        }
    }
}
```

With `new Semaphore(3)`, 20 concurrent callers measured a maximum of exactly 3 simultaneous holders, every run — the 4th caller blocks in `acquire()` until one of the first 3 calls `release()`. A lock here would have meant one caller at a time; a semaphore lets you say "up to N," which is the actual shape of most real resource limits (a connection pool, a rate limit, a fixed worker count) — a lock is really just `Semaphore(1)` with reentrancy and ownership semantics layered on top.

---

## Sync Primitives at a Glance

| Primitive | What it guarantees | When to reach for it |
|-----------|----------------------|------------------------|
| `volatile` | Visibility only — no atomicity for compound operations | A single flag or reference read/written as one atomic step, e.g. a shutdown flag |
| `synchronized` / `ReentrantLock` | Visibility + atomicity via mutual exclusion | Multi-step invariants spanning more than one field, or when a block must run exclusively |
| `Atomic*` (CAS-based) | Visibility + atomicity for a single variable, no blocking | High-contention counters/flags where lock-free retry beats blocking |
| `Semaphore` | Bounded concurrent access — N permits, not just 0 or 1 | Limiting concurrent access to a resource pool (e.g., max 10 concurrent DB connections) |
| `ConcurrentHashMap` / `BlockingQueue` | Internally-synchronized collections with documented atomicity boundaries | Shared collections — safer and usually faster than externally locking a plain `HashMap` |

---

## When NOT to Reach for a Heavier Primitive

- **A single flag checked once per loop iteration** — `volatile boolean shutdownRequested` is correct and sufficient; the read is already one atomic step, so there's no compound operation to protect.
- **Immutable data shared across threads** — an object that's never mutated after construction and safely published needs no synchronization at all to read.
- **Already-safe concurrent collections** — wrapping a `ConcurrentHashMap.put()` call in your own external lock adds contention without adding correctness; the collection already protects its own invariants internally.

---

## Interview: Sync Primitives at Depth

**Question:** Why doesn't `volatile` fix a race condition on a counter?

**Weak answer:** "`volatile` isn't thread-safe, you need `synchronized`."

**Strong answer:**
*"`volatile` and thread-safety solve two different problems. `volatile` guarantees visibility — every thread sees the latest write. It says nothing about atomicity — whether a multi-step operation like `count++` can be interrupted by another thread partway through. `count++` is a read, a computation, and a write; making the field `volatile` doesn't turn those three steps into one. To fix atomicity, you need either mutual exclusion — `synchronized` or a `ReentrantLock`, which also happens to give you visibility as a side effect — or a primitive built for atomic compound operations, like `AtomicInteger`'s compare-and-swap loop, which never blocks and instead retries on conflict. The question I actually ask when picking between them is whether the invariant spans more than one variable — if it does, a single `Atomic*` field can't protect it, and you need a lock around the whole multi-field operation."*

---

## Key Takeaways

- **`volatile` fixes visibility, not atomicity.** A compound read-modify-write operation on a `volatile` field still races.
- **`synchronized`/locks give you both** visibility and atomicity, at the cost of blocking under contention.
- **`Atomic*` types give you both for a single variable**, without blocking — contention shows up as a CAS retry, not a wait.
- **Lock the invariant, not the field** — protecting each field independently doesn't protect a relationship that spans multiple fields.
- **Prefer already-synchronized collections** (`ConcurrentHashMap`, `BlockingQueue`) over externally locking a plain collection — they're both safer and usually faster.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
