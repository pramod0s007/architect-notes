# Deadlock — The Bug That Freezes Production

*A deadlock doesn't crash anything. Nothing throws, nothing logs an error, no stack trace points at the cause. Threads just... stop. This paper shows exactly how a deadlock forms, how to reproduce one on purpose, and the two different fixes that actually work — plus the one that makes it worse.*

---

![Cover](diagrams/cover.png)

A funds-transfer service started timing out under load. No exceptions in the logs. CPU usage was near zero. Thread dumps showed two worker threads, both `BLOCKED`, each waiting on a lock the other one held.

```java
class TransferService {
    void transfer(Account from, Account to, double amount) {
        synchronized (from) {
            synchronized (to) {
                from.debit(amount);
                to.credit(amount);
            }
        }
    }
}
```

Looks correct — lock the source account, lock the destination account, move the money. Then two transfers happened at the same moment, in opposite directions: `transfer(accountA, accountB, 50)` and `transfer(accountB, accountA, 30)`.

Thread 1 locks `accountA`, then waits for `accountB`. Thread 2 locks `accountB`, then waits for `accountA`. Neither can proceed. Neither will ever time out on its own — a plain `synchronized` block waits forever. **That is a deadlock**: not a crash, not an exception — two threads permanently holding what the other one needs.

---

## The Actual Definition

A deadlock requires all four of the Coffman conditions to hold at once (E.G. Coffman, M.J. Elphick, A. Shoshani, "System Deadlocks," *ACM Computing Surveys*, 1971):

| Condition | What it means | In the transfer example |
|-----------|---------------|--------------------------|
| Mutual exclusion | A resource can be held by only one thread at a time | Each account's lock allows one holder |
| Hold and wait | A thread holds one resource while waiting for another | Thread 1 holds `accountA`'s lock, waits for `accountB`'s |
| No preemption | A held resource can't be forcibly taken away | `synchronized` never revokes a lock from another thread |
| Circular wait | A cycle of threads, each waiting on the next | Thread 1 → waits for Thread 2 → waits for Thread 1 |

Break any single one of these four, and the deadlock becomes impossible — not just less likely. That's the entire fix space: there is no fifth option.

![Break any one of the four Coffman conditions](diagrams/diagram-31-3.png)

---

## Start Simple — One Lock Can Never Deadlock

```java
class AccountService {
    void deposit(Account account, double amount) {
        synchronized (account) {
            account.credit(amount);
        }
    }
}
```

Every operation here acquires exactly one lock and releases it before returning. Circular wait requires a cycle of at least two threads each waiting on a different resource the other holds — with one lock in play, there's nothing to form a cycle with. **A single-lock design cannot deadlock, regardless of how many threads call it.** The risk only appears the moment a second lock enters the picture while the first is still held.

---

## The Pressure: Reproducing the Deadlock on Purpose

![Circular wait — Thread 1 and Thread 2 each hold what the other needs](diagrams/diagram-31-1.png)

The transfer code from the opening acquires locks in **argument order** — `from` first, `to` second. That's the entire bug. Two opposite-direction transfers acquire the same two locks in opposite order:

```java
Thread t1 = new Thread(() -> transferService.transfer(accountA, accountB, 50));
Thread t2 = new Thread(() -> transferService.transfer(accountB, accountA, 30));
t1.start();
t2.start();
```

Given a small delay between acquiring the first lock and the second (realistic under any real workload — the `debit()` call, a log statement, anything), this reproduces close to 100% of the time. There's no exception to catch here. The JVM can detect it directly — `jstack` prints "Found one Java-level deadlock" and `ThreadMXBean.findMonitorDeadlockedThreads()` reports it programmatically — but a portable way to detect it from a test or a caller, without relying on JVM tooling, is a timeout:

```java
t1.join(2000);
t2.join(2000);
if (t1.isAlive() || t2.isAlive()) {
    System.out.println("DEADLOCK DETECTED: both threads still blocked after 2s");
}
```

---

## The Fix: Break One of the Four Conditions

![Lock ordering removes the cycle — every thread wants the locks in the same order](diagrams/diagram-31-2.png)

The practical fix is almost always to break **circular wait**, because it's the only one of the four conditions that's usually optional rather than structural (mutual exclusion is often required for correctness; hold-and-wait and no-preemption are properties of `synchronized` specifically — a different lock primitive, like `ReentrantLock`, can break no-preemption instead, shown below). Order every lock acquisition by a stable, global key instead of by argument order:

```java
class TransferService {
    void transfer(Account from, Account to, double amount) {
        Account first  = from.getId() < to.getId() ? from : to;
        Account second = from.getId() < to.getId() ? to : from;

        synchronized (first) {
            synchronized (second) {
                from.debit(amount);
                to.credit(amount);
            }
        }
    }
}
```

Now every thread, regardless of transfer direction, locks the lower-ID account first. Two opposite-direction transfers both try to lock `accountA` first — one waits briefly for the other, then proceeds. No cycle can form, because there's no longer a pair of threads waiting on each other in reverse order.

A second, independent fix breaks **no preemption** instead: use `tryLock()` with a timeout, and back off if the second lock isn't available.

```java
class TransferServiceWithTimeout {
    void transfer(Account from, Account to, double amount) throws InterruptedException {
        while (true) {
            if (from.getLock().tryLock()) {
                try {
                    if (to.getLock().tryLock(50, TimeUnit.MILLISECONDS)) {
                        try {
                            from.debit(amount);
                            to.credit(amount);
                            return;
                        } finally {
                            to.getLock().unlock();
                        }
                    }
                } finally {
                    from.getLock().unlock();
                }
            }
            Thread.sleep((long) (Math.random() * 10)); // randomized backoff before retrying
        }
    }
}
```

If the second lock isn't available within the timeout, the thread releases the first lock and retries — no lock is ever held forever, so "hold and wait" can't persist into a permanent cycle.

---

## The Wrong Fix: Retrying Without Backoff

The version that looks like a fix but isn't: `tryLock()` retried immediately, with no delay between attempts.

```java
class TransferServiceNaiveRetry {
    final AtomicInteger attempts = new AtomicInteger(0);

    void transfer(Account from, Account to, double amount) {
        while (true) {
            attempts.incrementAndGet();
            if (from.getLock().tryLock()) {
                try {
                    if (to.getLock().tryLock()) {
                        try {
                            from.debit(amount);
                            to.credit(amount);
                            return;
                        } finally {
                            to.getLock().unlock();
                        }
                    }
                } finally {
                    from.getLock().unlock(); // released correctly — the bug isn't a leak, it's the retry rate
                }
            }
            // no sleep, no backoff — retry immediately at full speed
        }
    }
}
```

Both locks are released correctly here — this isn't a leak. The anti-pattern is the retry rate: with 8 threads contending on the same two accounts, this version took **80.6 million attempts and 1.3 seconds** to finish in one measured run. The `tryLock()`-with-backoff version above, under identical contention, finished in **a couple of milliseconds** — several orders of magnitude fewer attempts and faster. No thread is ever blocked — every thread is actively spinning — so this doesn't show up as `BLOCKED` in a thread dump the way a deadlock does. It shows up as 100% CPU and a service that's technically making progress, just spending nearly all of it losing races for a lock. Under the right timing, threads retrying at a similar rate can also fall into a genuine **livelock** — a repeating pattern where each one keeps grabbing its first lock and losing the second, indefinitely. The randomized backoff in the working fix above exists specifically to break that symmetry and to stop burning CPU on doomed attempts.

![Deadlock vs. livelock — same zero progress, different CPU cost](diagrams/diagram-31-4.png)

---

## When NOT to Worry About This

- **Single-lock designs** — see "Start Simple." If a class never holds two locks at once, deadlock via that class is structurally impossible.
- **Message-passing concurrency** — an actor that never shares mutable state, only exchanges messages, has no *locks* to deadlock on (see Actor Pattern, Paper 34, later in this volume). It can still self-deadlock if a message handler blocks synchronously waiting for a reply that needs its own thread to produce — removing locks removes lock-deadlock specifically, not every wait-forever shape.
- **A single global lock protecting everything** — coarse, bad for throughput, but genuinely deadlock-free, since there's only ever one lock to hold.

---

## Relationship to Other Papers

- **Coupling (Paper 29):** not the same taxonomy entry — Paper 29's common coupling is about modules sharing static/global mutable state at design time. This is a runtime concurrency-safety issue instead: two threads racing to acquire the same per-instance locks. The connecting idea is looser than a shared category — both are cases of independent call sites reaching for the same resource without a coordinated protocol.
- **Actor Pattern (Paper 34, this volume):** will show one way to remove the problem at the root — by removing shared locks entirely in favor of messages instead of shared mutable state.

---

## Interview: Deadlock at Depth

**Question:** How do you actually prevent deadlocks in a system with multiple locks?

**Weak answer:** "Use timeouts on locks so they can't wait forever."

**Strong answer:**
*"I think about it through the four Coffman conditions — deadlock needs mutual exclusion, hold-and-wait, no preemption, and circular wait, all at once. You can't usually remove mutual exclusion without breaking correctness, so the practical fixes are: order every lock acquisition by a stable global key to make circular wait structurally impossible, or use tryLock with a timeout and randomized backoff to break no-preemption. Timeouts alone aren't the fix — a naive retry loop with no backoff wastes enormous amounts of CPU respinning through failed acquisitions, and under the right timing can livelock, where threads keep losing to each other indefinitely without ever being blocked. The ordering fix is usually preferable when you control all the call sites, because it prevents the deadlock structurally instead of recovering from it after the fact."*

---

## Key Takeaways

- **A deadlock needs all four Coffman conditions at once** — break any one, and it becomes structurally impossible, not just less likely.
- **Lock ordering by a stable key** removes circular wait — the fix you usually want when you control all the call sites.
- **`tryLock()` with timeout + randomized backoff** removes no-preemption — useful when you don't control every call site.
- **A naive retry loop with no backoff isn't a fix** — measured at 80.6 million attempts vs. a couple of milliseconds with backoff under identical contention, and it risks a genuine livelock under the right timing.
- **One lock at a time, ever, means no deadlock is possible** — the simplest guarantee available.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
