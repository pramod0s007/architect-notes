# Cancellation & Graceful Shutdown

*A deployment rollout hung for six minutes waiting for a service that should have stopped in milliseconds. Nobody had written a bug — they'd written a worker loop that never checked whether it had been asked to stop. This paper shows the difference between a thread that can be cancelled and one that can only be killed.*

---

![Cover](diagrams/cover.png)

A background worker pulled jobs from a queue and processed them in a loop:

```java
class Worker implements Runnable {
    private final BlockingQueue<Job> queue;

    Worker(BlockingQueue<Job> queue) {
        this.queue = queue;
    }

    public void run() {
        while (true) {
            try {
                Job job = queue.take();
                process(job);
            } catch (InterruptedException e) {
                // "just in case" — swallow it and keep going
            }
        }
    }
}
```

During a rolling deployment, the orchestrator called `ExecutorService.shutdown()`, waited for graceful termination, and — when the workers didn't stop — escalated to `shutdownNow()`, which interrupts every running thread. The worker's `catch` block caught the `InterruptedException` from `queue.take()` and did nothing with it. The loop's condition is `while (true)` — it never checks anything that an interrupt could change. **The thread cannot be cancelled. It can only be killed with the whole JVM.**

---

## The Actual Definition

Java's cooperative cancellation model, as documented in Brian Goetz's *Java Concurrency in Practice* (2006, chapter 7): interruption is a *request*, not a command. Calling `Thread.interrupt()` sets a flag and, for a thread blocked in certain methods (`Thread.sleep`, `Object.wait`, `BlockingQueue.take`, and similar), causes an `InterruptedException` to be thrown. **Nothing forces the thread to actually stop.** A thread that catches the exception and does nothing — or a thread that's never blocked in an interruptible call in the first place — simply ignores the request and keeps running.

Cancellation only works if the code checks for it and chooses to stop. That's why it's called cooperative: the interrupted thread has to cooperate.

---

## Start Simple — A Loop That Already Cooperates

```java
class SimpleWorker implements Runnable {
    private final AtomicBoolean stopRequested = new AtomicBoolean(false);

    public void run() {
        while (!stopRequested.get()) {
            doWork();
        }
    }

    void requestStop() {
        stopRequested.set(true);
    }
}
```

If a loop never blocks — `doWork()` returns quickly and control comes right back to the `while` condition — a plain flag checked every iteration is enough. **The failure mode only appears once the loop blocks on something** (a queue, a socket, a lock) for longer than one iteration's worth of time, because that's exactly when a flag check between iterations isn't enough — the thread needs to react *while it's blocked*, not just before the next check.

---

## The Pressure: A Blocking Call That Swallows the Signal

![Two ways a thread ignores an interrupt: the wrong catch block, and a loop that never checks](diagrams/diagram-37-1.png)

The opening `Worker` has two independent bugs, either one alone would be enough:

```java
public void run() {
    while (true) { // bug 1: no exit condition ever checked
        try {
            Job job = queue.take(); // this DOES throw InterruptedException on interrupt...
            process(job);
        } catch (InterruptedException e) {
            // bug 2: ...but this catches it and does nothing with it
        }
    }
}
```

Calling `interrupt()` on this thread does exactly what the JVM promises: it wakes `queue.take()` with an `InterruptedException`. Everything after that is up to the code, and the code throws the information away. Verified: this worker keeps consuming jobs from the queue after `interrupt()` is called, indistinguishable from a worker that was never interrupted at all.

---

## The Fix: Check the Flag, Restore on Catch, Stop the Loop

![A cooperating worker: interrupted status checked, restored, and actually exits](diagrams/diagram-37-2.png)

```java
class CooperativeWorker implements Runnable {
    private final BlockingQueue<Job> queue;

    CooperativeWorker(BlockingQueue<Job> queue) {
        this.queue = queue;
    }

    public void run() {
        while (!Thread.currentThread().isInterrupted()) {
            try {
                Job job = queue.take();
                process(job);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt(); // restore the flag — the catch cleared it
                break; // and actually stop
            }
        }
    }
}
```

Two changes make this cooperate: the loop condition checks `isInterrupted()` so it exits on its own between iterations, and the `catch` block restores the interrupted status. By the time control reaches that `catch` block, the flag is already `false` — it's cleared as part of the blocking call detecting the interrupt and throwing, not by the catch itself — so if nothing restores it here, the information is gone. That's the subtlety many engineers miss. `shutdownNow()` now actually stops this worker within one `take()` call's latency, not never.

---

## The Wrong Direction: Ignoring InterruptedException Entirely

The version that's worse than doing nothing: catching the exception and treating it as if it never happened, without even the (broken) intent to keep working.

```java
try {
    Thread.sleep(200);
} catch (InterruptedException e) {
    // ignored — no restore, no break, no log
}
```

This isn't just a missed cancellation opportunity — it actively destroys information. The interrupted status is already cleared by the time this `catch` runs (that's what `Thread.sleep` throwing the exception does); if this method is called from inside another method that also checks `isInterrupted()` further up the call stack, that caller now sees "not interrupted" even though an interrupt genuinely happened, because nothing restored the flag on the way back up. **Swallowing `InterruptedException` silently doesn't just fail to stop this thread — it can hide the interrupt from every other piece of code that might have handled it correctly.**

---

![shutdown() -> awaitTermination() -> shutdownNow()](diagrams/diagram-37-3.png)

## Shutdown Escalation: shutdown() → awaitTermination() → shutdownNow()

| Step | What it does | What it does NOT do |
|------|---------------|------------------------|
| `shutdown()` | Stops accepting new tasks; already-queued and running tasks continue | Does not interrupt running tasks |
| `awaitTermination(timeout)` | Blocks the caller until termination or timeout | Does not itself request interruption |
| `shutdownNow()` | Interrupts all running tasks, drains the queue, returns undone tasks | Does not guarantee a task actually stops — that's still cooperative |

The standard sequence — call `shutdown()`, wait a bounded time via `awaitTermination()`, then escalate to `shutdownNow()` if tasks haven't finished — gives well-behaved tasks a chance to finish cleanly before force-interrupting the ones that are stuck. **`shutdownNow()` is the request, not the guarantee** — a task that ignores interruption, as shown above, ignores `shutdownNow()` too.

---

## When NOT to Add Cancellation Checks

- **Short, non-blocking loops** — see "Start Simple." If an iteration is already fast, a flag check between iterations is sufficient; there's no need for interruptible blocking calls inside.
- **Code that must run to completion regardless** — a database transaction commit or a resource-cleanup step usually should not be interrupted mid-way; check for cancellation *before* entering such a section, not inside it.
- **One-shot tasks with no loop at all** — a `Runnable` that does one unit of work and returns has nothing to cooperate with beyond checking once at the start, if even that's warranted.

---

## Interview: Cancellation at Depth

**Question:** Why doesn't `Thread.interrupt()` stop a thread immediately?

**Weak answer:** "You have to catch `InterruptedException` and handle it."

**Strong answer:**
*"Interruption in Java is cooperative, not preemptive — calling `interrupt()` sets a flag and, if the thread is blocked in an interruptible call like `queue.take()` or `Thread.sleep()`, throws `InterruptedException`. But nothing forces the thread to stop; if the code catches that exception and keeps looping, or never blocks in an interruptible call at all, the interrupt request is simply ignored. The two things I always check for: does the loop's exit condition actually get checked — `isInterrupted()` in the while condition, not just `while(true)` — and does the catch block restore the interrupted status before doing anything else, since the flag is already cleared by the time you're in that catch block — the blocking call cleared it the moment it threw. Miss either one and `shutdownNow()` becomes a request nobody's listening to, which is exactly what causes a deployment rollout to hang waiting for a thread that was told to stop and never got the memo."*

---

## Key Takeaways

- **Interruption is a request, not a command.** A thread has to check for it and choose to stop.
- **`while (true)` with a swallowed `InterruptedException` cannot be cancelled** — only killed with the whole process.
- **Restore the interrupted flag in the catch block** — the blocking call that threw already cleared it, and if nothing restores it, that can hide the interrupt from callers further up the stack.
- **`shutdownNow()` interrupts; it doesn't guarantee termination** — that's still up to the task cooperating.
- Check cancellation between logical units of work, not in the middle of something that must complete atomically (a commit, a cleanup step).

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
