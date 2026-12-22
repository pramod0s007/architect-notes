# Reactor Pattern — Non-Blocking I/O Done Right

*Thread-per-connection works perfectly at 50 connections and falls over at 2,000 — not because the code is wrong, but because the model is wrong. This paper shows the actual cost of one thread per connection, measured, and the single-threaded event loop that replaces thousands of blocked threads with one.*

---

![Cover](diagrams/cover.png)

A notification service held one long-lived connection per subscribed client, each handled by its own thread blocked in a read call, waiting for the next message. It worked fine in staging with 200 connections. In production, with 8,000 concurrent subscribers, the service started missing its SLA — not from CPU load, but from memory: 8,000 threads, most of them doing nothing but waiting, still each holding a full OS thread stack.

```java
class BlockingConnectionHandler implements Runnable {
    private final InputStream connection;

    BlockingConnectionHandler(InputStream connection) {
        this.connection = connection;
    }

    public void run() {
        try {
            int data;
            while ((data = connection.read()) != -1) {
                process(data);
            }
        } catch (IOException e) {
            // connection closed
        }
    }
}

// One thread per connection:
for (InputStream connection : incomingConnections) {
    new Thread(new BlockingConnectionHandler(connection)).start();
}
```

Every one of those 8,000 threads is doing the exact same thing: sitting inside `read()`, blocked, waiting for bytes that mostly never come. **That is the pressure thread-per-connection creates**: the cost of holding a connection open scales with the number of connections, even when almost none of them are doing anything.

---

## The Actual Definition

The Reactor pattern was documented by Douglas C. Schmidt (*Pattern-Oriented Software Architecture, Volume 2*, Schmidt, Stal, Rohnert, Buschmann, 2000): a small number of threads — often just one — wait on a single demultiplexer for *readiness* events across many I/O channels at once, and dispatch only to the channels that actually have something to do. Doug Lea's "Scalable IO in Java" (2006) is the canonical description of applying this to Java's `java.nio` `Selector` API specifically.

The core move: **stop paying a thread for each connection's idle time. Pay one thread to ask "which of these thousands of channels actually has data right now?" and only touch those.**

---

## Start Simple — One Thread, One Connection Is Fine

```java
InputStream connection = acceptOneConnection();
new Thread(new BlockingConnectionHandler(connection)).start();
```

At a handful of connections, thread-per-connection is simpler to write, simpler to debug (each connection's logic lives in one straight-line thread, visible in a single stack trace), and cheaper to reason about than an event loop. **The pattern doesn't fail at small scale — it fails at the point where the number of concurrently open, mostly-idle connections starts to dominate the cost**, and that point is lower than most engineers expect.

---

## The Pressure: Measuring the Actual Cost

![Thread-per-connection — cost scales with connection count, even when idle](diagrams/diagram-32-1.png)

Every OS thread carries a stack (commonly 512KB-1MB by default on the JVM) whether or not it's doing anything, plus real cost in thread creation and OS scheduling as the count grows:

```java
int connectionCount = 2000;
long startNanos = System.nanoTime();
List<Thread> threads = new ArrayList<>();

for (int i = 0; i < connectionCount; i++) {
    PipedInputStream in = new PipedInputStream();
    Thread t = new Thread(new BlockingConnectionHandler(in));
    t.start();
    threads.add(t);
}

long elapsedMs = (System.nanoTime() - startNanos) / 1_000_000;
System.out.println(connectionCount + " threads started in " + elapsedMs + "ms");
System.out.println("Approx. stack memory reserved: "
        + (connectionCount * 512L / 1024) + " MB (at 512KB/thread default)");
```

None of these 2,000 simulated connections ever send data. Every one of them is a thread doing nothing except existing — and existing has a real, measurable cost that scales linearly with connection count, independent of actual traffic.

---

## The Principle Applied

![One Selector, one thread, many channels — dispatch only to what's ready](diagrams/diagram-32-2.png)

Replace N blocked threads with one thread that asks the OS which channels are ready, and only acts on those:

```java
Selector selector = Selector.open();
int openChannels = 0;

for (Pipe.SourceChannel channel : incomingChannels) {
    channel.configureBlocking(false);
    channel.register(selector, SelectionKey.OP_READ);
    openChannels++;
}

// A timed select(), not an indefinite one: on macOS, an indefinite select() was
// observed to not reliably deliver the EOF-readiness event for a closed channel,
// leaving the reactor blocked forever after correctly reading all data. A timed
// select() reliably surfaces EOF on the next pass — and doubles as a spot for
// periodic housekeeping in a longer-lived reactor.
while (openChannels > 0) {
    selector.select(1000); // blocks here — but only until SOMETHING is ready (or 1s passes)

    for (SelectionKey key : selector.selectedKeys()) {
        if (key.isReadable()) {
            Pipe.SourceChannel channel = (Pipe.SourceChannel) key.channel();
            ByteBuffer buffer = ByteBuffer.allocate(256);
            int bytesRead = channel.read(buffer);
            if (bytesRead > 0) {
                process(buffer);
            } else if (bytesRead == -1) {
                key.cancel();
                channel.close();
                openChannels--;
            }
        }
    }
    selector.selectedKeys().clear();
}
```

One thread. `select()` blocks efficiently at the OS level across every registered channel simultaneously — it isn't polling in a spin loop, and it isn't paying a stack per idle connection. Whether 50 channels are registered or 50,000, exactly one thread is running. (Termination is tracked with an explicit `openChannels` counter rather than checking whether the selector has any registered keys left — a cancelled key stays registered until the *next* `select()` call, so gating on that would force one extra, pointless wait after the last channel closes.)

---

## The Wrong Direction: Polling Instead of Selecting

The version that looks similar but defeats the purpose: a single thread that loops over every channel checking for data, instead of using the OS-level readiness notification.

```java
while (true) {
    for (Pipe.SourceChannel channel : incomingChannels) {
        ByteBuffer buffer = ByteBuffer.allocate(256);
        int bytesRead = channel.read(buffer); // non-blocking, returns 0 if nothing ready
        if (bytesRead > 0) process(buffer);
    }
    // no select() — just spins, checking every channel, every iteration
}
```

This is single-threaded, so it dodges the thread-count problem, but it burns one full CPU core continuously re-checking channels that almost never have data — and the check cost grows linearly with channel count on every single iteration, not just when something changes. `Selector.select()` exists specifically so the OS tells you what's ready instead of you asking every channel, every loop, forever.

![select() vs. naive polling — both single-threaded, very different cost](diagrams/diagram-32-3.png)

---

## Reactor vs. Thread-per-Connection — the Trade-off

| Signal | Thread-per-connection | Reactor (event loop) |
|--------|------------------------|------------------------|
| Cost per idle connection | One OS thread + stack, permanently | A few bytes in a registration table |
| Debuggability | One connection = one linear stack trace | Logic is split across callback/dispatch boundaries |
| CPU under heavy idle load | Scheduler overhead scales with thread count | Near zero — `select()` blocks until something's ready |
| Handler code complexity | Simple, sequential | Must never block inside a handler — one slow handler stalls everyone |
| Failure isolation | One connection's crash doesn't take down others' threads | A handler that blocks or throws uncaught can stall the whole loop |

---

## When NOT to Use a Reactor

- **Low connection counts with long-running, CPU-heavy per-connection work** — thread-per-connection's simplicity and isolation win when there aren't thousands of mostly-idle connections to begin with.
- **When any handler might block** — a reactor's entire value is one thread never blocking; a single handler that does a blocking DB call stalls every other channel registered on that selector.
- **When debuggability matters more than throughput** — a straight-line thread-per-connection stack trace is far easier to reason about during an incident than a dispatch-table-driven event loop.

---

## Interview: Reactor Pattern at Depth

**Question:** Why would you choose an event loop over thread-per-connection?

**Weak answer:** "Event loops are more scalable because they use less memory."

**Strong answer:**
*"Thread-per-connection's cost is proportional to the number of open connections, regardless of how many are actually active — every idle connection still holds a full thread and stack. A reactor inverts that: one thread asks the OS which of potentially thousands of channels actually has data ready, via `Selector.select()`, and only touches those. The cost becomes proportional to active traffic, not to connection count. The trade-off is real, though — a reactor's single thread must never block inside a handler, because that stalls every other channel on the same selector. That's why reactors are usually paired with a separate thread or pool for anything that can block, like a database call — the event loop thread only ever does non-blocking work."*

---

## Key Takeaways

- **Thread-per-connection's cost scales with connection count, not with actual activity** — every idle connection still holds a full thread stack.
- **A Reactor uses `Selector.select()` to let the OS report readiness across many channels to one thread** — not polling, not spinning.
- **Polling every channel in a loop without `select()` defeats the purpose** — it trades a thread-count problem for a CPU-burning one.
- **A reactor's handlers must never block** — one blocking call in a handler stalls every other channel on that selector.
- Reactor wins when connection count is high and mostly idle; thread-per-connection wins when connection count is low and debuggability matters more than raw scale.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
