# Actor Pattern — Concurrency Without Shared State

*Paper 31 showed a funds-transfer deadlock caused by two threads fighting over two locks. This paper rebuilds the same transfer using actors instead — no locks anywhere, because no state is ever shared. Then it shows the one way actors can still deadlock, which has nothing to do with locks at all.*

---

![Cover](diagrams/cover.png)

Every account in the transfer service from Paper 31 was a plain object with a `synchronized` block around it — shared mutable state, protected by locks, and vulnerable to circular wait the moment two threads acquired those locks in different orders.

An actor removes the shared state instead of protecting it:

```java
abstract class Actor {
    private final BlockingQueue<Runnable> mailbox = new LinkedBlockingQueue<>();

    void start() {
        Thread worker = new Thread(this::processLoop);
        worker.setDaemon(true);
        worker.start();
    }

    protected void send(Runnable message) {
        mailbox.add(message);
    }

    private void processLoop() {
        while (true) {
            try {
                mailbox.take().run();
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return;
            }
        }
    }
}
```

One dedicated thread per actor, pulling messages off its own queue, one at a time, forever. **The fundamental guarantee is the entire pattern**: an actor's private state is only ever touched by one logical thread of execution at a time, so no two threads can ever race on it — there's nothing to lock, because there's nothing shared.

The worker thread is deliberately started by `start()`, called *after* construction — never from inside the constructor. Starting a thread that captures `this` from within a constructor publishes an incompletely-constructed object to another thread, since a subclass's own fields may not be initialized yet by the time that thread starts running.

(A production actor runtime — Akka and similar — doesn't literally dedicate one OS thread per actor instance; many actors are multiplexed over a shared dispatcher pool, and an idle actor holds no thread at all. The toy `Actor` class here uses one real thread per instance for clarity, which is simple to reason about but doesn't scale to large numbers of actors. The guarantee that matters — one actor's own state is never touched concurrently — holds either way; "one OS thread per actor" is this implementation's choice, not a property of the model itself.)

---

## The Actual Definition

The actor model was defined by Carl Hewitt, Peter Bishop, and Richard Steiger in "A Universal Modular ACTOR Formalism for Artificial Intelligence" (IJCAI, 1973): computation as independent actors, each with private state and a mailbox, communicating only by sending asynchronous messages — never by directly reading or writing another actor's state.

```java
class AccountActor extends Actor {
    private double balance; // touched ONLY inside messages run on this actor's own thread

    AccountActor(double balance) {
        this.balance = balance;
    }

    void debit(double amount, Runnable onDone) {
        send(() -> { balance -= amount; onDone.run(); });
    }

    void credit(double amount, Runnable onDone) {
        send(() -> { balance += amount; onDone.run(); });
    }
}
```

`balance` needs no lock, no `volatile`, no `AtomicInteger` — every read and write happens on the same single thread, in the order messages arrive. Concurrency correctness comes from the architecture, not from a synchronization primitive layered on top of it.

---

## Start Simple — One Actor, Many Callers, No Race

```java
AccountActor account = new AccountActor(100.0);
account.start();
for (int i = 0; i < 1000; i++) {
    new Thread(() -> account.credit(1.0, () -> {})).start();
}
```

A thousand different threads call `credit()` concurrently. None of them race, because `credit()` doesn't mutate `balance` directly — it enqueues a message, and the account's own single worker thread processes all thousand messages one at a time, in whatever order they arrive. **The calling threads never touch shared state at all; they only ever touch a thread-safe queue.**

![No lock, because no thread other than the actor's own ever touches its state](diagrams/diagram-34-3.png)

---

## The Pressure: Synchronous "Ask" Reintroduces the Problem

![Self-deadlock: an actor's own thread can't process the reply it's blocked waiting for](diagrams/diagram-34-1.png)

The tempting shortcut, coming from lock-based code: make a coordinator actor synchronously "ask" another actor for a result and block until it replies, instead of chaining callbacks. This is exactly what a single-threaded `ExecutorService` demonstrates, since an actor's mailbox-plus-worker-thread *is* a single-threaded executor:

```java
ExecutorService singleThreaded = Executors.newSingleThreadExecutor();

Future<?> outer = singleThreaded.submit(() -> {
    System.out.println("outer task running on the only worker thread");
    Future<?> inner = singleThreaded.submit(() -> System.out.println("inner task"));
    try {
        inner.get(); // unconditional block — genuinely permanent: inner is queued behind
                      // THIS very thread, which is now blocked waiting for it
    } catch (Exception e) {
        System.out.println("interrupted (expected during forced shutdown)");
    }
});

outer.get(3, TimeUnit.SECONDS); // the TEST HARNESS bounds the wait — the deadlock itself has no timeout
```

`outer` runs on the actor's one worker thread, submits `inner` behind it in the same queue, then blocks unconditionally waiting for `inner`'s result. `inner` can never run, because the only thread that could ever run it is the one currently blocked waiting for it — "inner task" never prints, on any run. This always deadlocks — deterministically, not probabilistically like the lock-based deadlock in Paper 31. The bounded wait above lives in the *test harness*, exactly like Paper 31's `join(timeout)` — it's how you detect the hang from outside, not something the deadlocked code itself does.

**No lock is involved anywhere in this deadlock.** It's caused by the same underlying shape as Paper 31's — a thread waiting for something that can never arrive — but the mechanism is completely different: a single-threaded executor blocking on its own queue, not two threads racing for two locks in opposite order.

---

## The Fix: Chain Continuations, Never Block

![Async continuation chain — each step enqueues the next, no thread ever blocks](diagrams/diagram-34-2.png)

Replace the blocking "ask" with a chain of "tell" messages, where each step's completion enqueues the next step instead of blocking for it:

```java
class TransferCoordinator extends Actor {
    void transfer(AccountActor from, AccountActor to, double amount, Runnable onComplete) {
        send(() ->
            from.debit(amount, () ->
                send(() ->
                    to.credit(amount, () ->
                        send(onComplete)
                    )
                )
            )
        );
    }
}
```

Every `send()` enqueues work and returns immediately — nothing ever blocks waiting for a reply. Two opposite-direction transfers running through the same coordinator and the same two accounts never contend for a lock (there isn't one) and never block a worker thread waiting for a message that thread itself must process (each `send()` call queues onto a *different* actor's mailbox than the one currently running).

---

## Actor vs. Lock-Based Concurrency — the Trade-off

| Signal | Lock-based (Paper 31) | Actor |
|--------|------------------------|--------|
| How state is protected | Mutual exclusion around shared fields | State is never shared — only one thread ever touches it |
| Deadlock risk | Circular wait on locks, needs ordering discipline | No lock deadlock possible; blocking "ask" can still self-deadlock |
| Debuggability | One call stack per operation | Logic is split across queued continuations |
| Throughput per actor | Multiple threads can pass through serially, one at a time, via the lock | Bounded by one actor processing its own mailbox serially — a hot actor is a bottleneck |
| Cross-cutting invariants (Paper 33's multi-field case) | Needs one lock spanning both fields | Trivial — both fields live on the same actor, same thread, same message |

---

## When NOT to Use Actors

- **CPU-bound work that benefits from real parallelism** — one thread per actor means a single actor never uses more than one core; heavy computation belongs on a thread/task pool, not inside an actor's message handler.
- **When a caller genuinely needs a synchronous result before proceeding** — actors are built for asynchronous message flow; forcing a blocking wait for a reply reintroduces the exact deadlock risk shown above.
- **Simple, low-contention state that a single `synchronized` method already handles cleanly** — actors add a queue, a dedicated thread, and asynchronous control flow; that's not free, and isn't worth it for a single uncontended counter.

---

## Interview: Actor Pattern at Depth

**Question:** Do actors eliminate deadlock?

**Weak answer:** "Yes, actors don't use locks, so there's no deadlock."

**Strong answer:**
*"They eliminate lock-based deadlock specifically, because there's no shared mutable state to put a lock around in the first place — each actor's state is only ever touched by its own single worker thread. But actors can still deadlock through a different mechanism: if a message handler blocks synchronously waiting for a reply, and that reply needs to be produced by a thread that's currently blocked waiting for something else — including, in the simplest case, its own thread — you get a self-deadlock that has nothing to do with locks. The rule that actually prevents this: never block inside a message handler. Chain the next step as another message instead of waiting for a result. The architecture removes one entire class of deadlock and makes you responsible for not reintroducing a different one."*

---

## Key Takeaways

- **An actor's state needs no lock because no other thread ever touches it** — only the actor's own single worker thread does, ever.
- **This eliminates lock-based circular-wait deadlock** — the exact failure mode in Paper 31 — by removing the locks, not by managing them better.
- **It does not eliminate all deadlock.** A blocking "ask" from within an actor's own message handler can self-deadlock a single-threaded executor, deterministically.
- **The fix is always the same shape**: chain continuations ("tell, then queue the next step") instead of blocking for a reply ("ask, then wait").
- Actors trade lock contention for a different bottleneck: one worker thread per actor means one actor never parallelizes its own work across cores.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
