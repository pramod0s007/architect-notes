# I/O Parallelism — Thread-per-Request vs Event Loop

*Paper 32 covered the server side: one event loop thread servicing many inbound connections. This paper covers the other direction — a service that itself needs to call out to many downstream dependencies concurrently — and the sizing mistake that quietly caps your throughput at a fraction of what the hardware can do.*

---

![Cover](diagrams/cover.png)

A service needed to enrich a response by calling 8 downstream APIs concurrently for every request. The thread pool doing the fan-out was sized the way CPU-bound pools usually are:

```java
int poolSize = Runtime.getRuntime().availableProcessors(); // 8 cores -> pool size 8
ExecutorService pool = Executors.newFixedThreadPool(poolSize);
```

Under load — 50 concurrent incoming requests, each fanning out to 8 downstream calls — throughput flattened hard. CPU usage sat under 10%. The bottleneck wasn't the CPU; it was that only 8 of the 400 needed downstream calls (50 requests × 8 calls) could be in flight at any moment, because the pool had exactly 8 threads and every one of them spent nearly all its time blocked waiting on network I/O, not computing anything.

**That is the pressure**: `availableProcessors()` sizes a pool correctly for CPU-bound work, where a thread doing anything besides waiting for the CPU is wasted. For I/O-bound work, a thread spends most of its life waiting on something else entirely — and a pool sized for CPU count leaves that capacity almost entirely idle.

---

## The Actual Definition

Brian Goetz's *Java Concurrency in Practice* (2006, §8.2) gives the sizing formula this is a simplified case of: `N_threads = N_cpu × U_cpu × (1 + W/C)`, where `U_cpu` is a target CPU utilization between 0 and 1 (a deliberate headroom knob the book discusses at length). Setting `U_cpu = 1` — full utilization, no headroom reserved — collapses it to the version used here: pool size scales with how much of a task's time is spent waiting versus computing —

```
threads = cores * (1 + wait_time / compute_time)
```

For CPU-bound work, `wait_time` is near zero, so the formula collapses to roughly `threads = cores` — which is exactly why `availableProcessors()` is the right sizing for CPU-bound pools, and exactly why it's the wrong sizing for anything that spends most of its time blocked on I/O.

---

## Start Simple — CPU-Bound Work: Pool Size = Core Count

```java
int poolSize = Runtime.getRuntime().availableProcessors();
ExecutorService cpuBoundPool = Executors.newFixedThreadPool(poolSize);
// e.g. computing a hash, sorting, image transformation math — no blocking calls inside
```

For work that's genuinely CPU-bound — no blocking I/O anywhere inside the task — more threads than cores doesn't add throughput, it adds context-switching overhead for threads that all want the CPU at once. **`availableProcessors()` is correct here.** The mistake in the opening story wasn't using this formula; it was using it for the wrong kind of work.

---

## The Pressure: Measuring the Gap

![Thread pool sizing — CPU-bound formula applied to I/O-bound work leaves capacity idle](diagrams/diagram-36-1.png)

Simulate the downstream calls as blocking I/O (a `Thread.sleep` standing in for a network round-trip) and measure wall-clock time to complete a fixed batch of calls, at two different pool sizes:

```java
int callCount = 400; // 50 requests x 8 downstream calls each
long ioWaitMs = 50;  // simulated network round-trip per call

long elapsedSmallPool = timeBatch(callCount, ioWaitMs, /* poolSize */ 8);
long elapsedLargePool = timeBatch(callCount, ioWaitMs, /* poolSize */ 64);

System.out.println("Pool size 8:  " + elapsedSmallPool + "ms");
System.out.println("Pool size 64: " + elapsedLargePool + "ms");
```

With 8 threads, 400 calls each blocking ~50ms complete in batches of 8 at a time — roughly `(400/8) * 50ms` = 2500ms in theory; measured across repeated runs, ~2650-2900ms with real scheduling overhead. With 64 threads, the same 400 calls complete in roughly `(400/64) * 50ms` ≈ 313ms in theory, ~370-405ms measured — still a consistent 7x-plus improvement across every run, from a sizing change alone, with zero change to the actual work being done.

---

## The Principle Applied

![Goetz's formula — the reasoning, not a number to blindly apply](diagrams/diagram-36-3.png)

Apply Goetz's formula directly. If each downstream call spends roughly 50ms waiting on the network and effectively 0ms computing, the wait-to-compute ratio is enormous, and the formula pushes pool size well above core count — bounded by how much concurrent load you actually expect, not by core count:

```java
int cores = Runtime.getRuntime().availableProcessors();
double waitToComputeRatio = 50.0 / 1.0; // ~50ms waiting per ~1ms of actual CPU work
int ioBoundPoolSize = (int) (cores * (1 + waitToComputeRatio));
// e.g. 8 cores -> ~408 threads theoretically; in practice, cap at the concurrency
// you actually expect (here, up to 64 concurrent downstream calls) rather than
// the formula's raw output, which assumes unlimited downstream capacity too.
ExecutorService ioBoundPool = Executors.newFixedThreadPool(Math.min(ioBoundPoolSize, 64));
```

The formula tells you the *ceiling* worth considering — it doesn't mean you should always use its raw output. Downstream services have their own capacity limits, and an unbounded fan-out can turn your thread-pool fix into a self-inflicted denial-of-service against a dependency.

---

## The Wrong Direction: Unbounded Concurrency

The overcorrection: assume "more threads fixes I/O-bound work" and remove the bound entirely.

```java
ExecutorService unboundedPool = Executors.newCachedThreadPool(); // creates threads as needed, no cap
```

Under a sudden spike — a downstream dependency slows down instead of failing — this creates threads without limit, one per stuck request, until the JVM exhausts memory or the OS refuses to create more native threads. **Sizing for I/O-bound work means finding a number well above core count, not removing the cap.** The number should come from the actual expected concurrent load and the downstream's own capacity, not from an unbounded pool hoping the problem sizes itself.

---

## Thread-per-Request vs. Async/Non-Blocking — a Different Axis

Increasing pool size fixes the sizing mistake without changing the programming model — it's still one blocked thread per in-flight call. A separate, independent option is to remove the blocking altogether:

```java
HttpClient client = HttpClient.newHttpClient();
List<CompletableFuture<HttpResponse<String>>> futures = urls.stream()
        .map(url -> client.sendAsync(HttpRequest.newBuilder(URI.create(url)).build(),
                                       HttpResponse.BodyHandlers.ofString()))
        .collect(Collectors.toList());
```

An async, non-blocking HTTP client doesn't dedicate a thread per in-flight call at all — this is the client-side analogue of Paper 32's server-side reactor, using a small number of threads to manage many concurrent in-flight requests via callbacks instead of one blocked thread per request. **This is a genuinely different axis from pool sizing**: thread-per-request (correctly sized) trades some thread overhead for simple, linear call-site code; async trades that simplicity for far lower thread overhead at very high concurrency — measured (via a `ScheduledExecutorService`-based timer standing in for the async I/O completion, the same way `Thread.sleep` stood in for blocking network waits above, to keep the benchmark network-independent), 400 concurrent calls completed in roughly 55-70ms using just 4 scheduler threads, versus ~399ms using 64 blocked threads.

![Bigger pool vs. async/non-blocking — a different axis entirely](diagrams/diagram-36-2.png)

---

## When NOT to Increase Pool Size

- **Genuinely CPU-bound work** — see "Start Simple." More threads than cores adds scheduling overhead, not throughput.
- **When the downstream dependency can't handle more concurrent load** — a bigger pool just moves your capacity problem onto someone else's service, faster.
- **When request volume is already low enough that pool size was never the bottleneck** — measure before resizing; a pool of 8 handling 8 requests total has no sizing problem to fix.

---

## Interview: I/O Parallelism at Depth

**Question:** How do you size a thread pool for a service that makes many downstream calls?

**Weak answer:** "Set it to the number of CPU cores."

**Strong answer:**
*"That's correct for CPU-bound work, and wrong for I/O-bound work, which is most downstream fan-out. Goetz's formula — threads = cores × (1 + wait time / compute time) — makes the reasoning explicit: if a thread spends most of its life blocked on network I/O rather than computing, a pool sized to core count leaves almost all of that waiting capacity idle. The fix isn't unbounded threads, though — I still cap the pool based on expected concurrent load and what the downstream dependency can actually absorb, because an uncapped pool under a slow-downstream spike just creates threads until the JVM runs out of memory. Separately, if the concurrency needs to go very high, I'd consider an async, non-blocking client instead of scaling thread count further — that's a different axis: fewer threads managing many in-flight requests via callbacks, rather than one thread parked per request no matter how well-sized the pool is."*

---

## Key Takeaways

- **`availableProcessors()` sizes CPU-bound pools correctly and I/O-bound pools badly** — a thread blocked on I/O isn't using the CPU it was allocated for.
- **Goetz's formula — threads = cores × (1 + wait/compute) — gives the reasoning**, not a number to blindly apply; cap the result at actual expected concurrency and downstream capacity.
- **Unbounded pools aren't the fix for undersized ones** — they trade a throughput ceiling for an uncontrolled resource leak under a slow-downstream spike.
- **Bigger pool vs. async/non-blocking is a separate axis** from sizing — one keeps the blocking model and adds threads, the other removes per-request blocking entirely.
- Measure before resizing — a pool that isn't the actual bottleneck doesn't need this fix.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
