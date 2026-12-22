# Load Balancing Strategies

*A fleet of three backends had capacities 10, 5, and 1 units of work per tick. The load balancer in front of them split traffic evenly across all three anyway. The slowest backend took ten times longer than the fastest to drain its share — and the whole batch waited on it. Splitting traffic "fairly" and splitting it "well" turned out to be two different things.*

---

![Cover](diagrams/cover.png)

A round-robin load balancer cycled through backends in fixed order, handing each one the next request regardless of what came before:

```java
/** Cycles through backends in fixed order, ignoring how much work each one can actually do. */
public class RoundRobinBalancer {
    private final Backend[] backends;
    private int next = 0;

    RoundRobinBalancer(Backend[] backends) {
        this.backends = backends;
    }

    void assign(int requests) {
        for (int i = 0; i < requests; i++) {
            backends[next].assigned++;
            next = (next + 1) % backends.length;
        }
    }
}
```

Against three identical backends this is fine — each one gets exactly a third of the traffic, and a third of the traffic is exactly what each one can handle. Against three backends with capacities 10, 5, and 1, it hands out 10 requests to each regardless, and the backend with capacity 1 needs ten ticks to work through its share while the backend with capacity 10 finishes in one tick and then sits idle for nine. **Fair distribution of *requests* is not the same as fair distribution of *load*.**

---

## The Actual Definition

A load balancer's job is to decide, for each incoming request, which backend instance should handle it. The strategies differ in what information they use to decide:

- **Round robin** — no information at all beyond "whose turn is it." Assumes every backend is identical.
- **Weighted round robin** — a static number per backend (its rated capacity), fixed once and used forever.
- **Dynamic / least-connections (or least-load)** — live state per backend (how much work is it holding right now), re-read on every decision.

Each strategy is a genuine improvement over the one before it *only when the assumption it removes was actually the thing causing failures.* Round robin fails once backends are heterogeneous. Weighted round robin fails once a backend's real capacity can change after the balancer was configured — a JVM under GC pressure, a downstream dependency degrading, a node partially failing. The strategies form a ladder, and skipping straight to the top rung for a problem that doesn't need it is its own kind of mistake — see "When NOT To" below.

---

## Start Simple — When Round Robin Is Exactly Right

```java
/** A backend server with a fixed processing capacity (requests it can finish per tick). */
public class Backend {
    final int id;
    final int capacity;
    int assigned;

    Backend(int id, int capacity) {
        this.id = id;
        this.capacity = capacity;
    }

    int ticksToFinish() {
        return (int) Math.ceil((double) assigned / capacity);
    }
}
```

If every backend in the pool has identical capacity — same instance type, same configuration, same everything — round robin's "ignore differences" assumption is simply true, not a bug. It's the cheapest possible strategy (no state beyond a single counter, no per-backend bookkeeping) and it produces the same outcome a weighted algorithm would produce anyway, since all the weights would be equal. **The failure only shows up once the backends genuinely differ**, which is exactly the case the opening scenario sets up.

---

## The Pressure: Heterogeneous Capacity, One Counter

![Round robin: same 10 requests per backend, capacities 10 / 5 / 1](diagrams/diagram-38-1.png)

Three backends, three different real capacities, 30 requests split by round robin:

```java
public class Main {
    static final int REQUESTS = 30;
    // Heterogeneous backend capacities: units of work each backend finishes per tick.
    static final int[] CAPACITY = {10, 5, 1}; // Backend 0 (fast), 1 (medium), 2 (slow)

    public static void main(String[] args) {
        Backend[] backends = new Backend[CAPACITY.length];
        for (int i = 0; i < CAPACITY.length; i++) {
            backends[i] = new Backend(i, CAPACITY[i]);
        }

        RoundRobinBalancer balancer = new RoundRobinBalancer(backends);
        balancer.assign(REQUESTS);
        // ... prints per-backend assigned count and ticks to finish
    }
}
```

Verified output:

```
Round robin across 3 backends with capacities [10, 5, 1]:
Backend 0: assigned=10, capacity=10, ticks to finish=1
Backend 1: assigned=10, capacity=5, ticks to finish=2
Backend 2: assigned=10, capacity=1, ticks to finish=10
Makespan (ticks until all requests complete): 10

CONFIRMED FAILURE: each backend received the same 10 requests regardless of how fast it can actually process them, so the slowest backend alone determines how long the whole batch takes, while the fastest backend sits idle most of that time.
```

Every backend gets exactly 10 requests — round robin did its one job perfectly. The problem is that "its one job" was the wrong job. The batch's total completion time (the *makespan*) is bounded by the slowest backend, and round robin handed that backend exactly as much work as it handed the fastest one.

---

## The Fix: Weight the Split by Real Capacity

![Weighted round robin: shares proportional to capacity](diagrams/diagram-38-2.png)

```java
/**
 * Splits requests across backends in proportion to each backend's own capacity,
 * using largest-remainder apportionment so the shares sum exactly to the request count.
 */
public class WeightedRoundRobinBalancer {
    private final Backend[] backends;

    WeightedRoundRobinBalancer(Backend[] backends) {
        this.backends = backends;
    }

    void assign(int requests) {
        int totalCapacity = 0;
        for (Backend b : backends) totalCapacity += b.capacity;

        double[] exactShare = new double[backends.length];
        int assignedSoFar = 0;
        for (int i = 0; i < backends.length; i++) {
            exactShare[i] = requests * (double) backends[i].capacity / totalCapacity;
            backends[i].assigned = (int) Math.floor(exactShare[i]);
            assignedSoFar += backends[i].assigned;
        }

        int remainder = requests - assignedSoFar;
        Integer[] order = new Integer[backends.length];
        for (int i = 0; i < order.length; i++) order[i] = i;
        java.util.Arrays.sort(order, (a, b) -> Double.compare(
            exactShare[b] - Math.floor(exactShare[b]),
            exactShare[a] - Math.floor(exactShare[a])));
        for (int i = 0; i < remainder; i++) {
            backends[order[i]].assigned++;
        }
    }
}
```

Verified output, same 30 requests, same three backends:

```
Weighted round robin across 3 backends with capacities [10, 5, 1]:
Backend 0: assigned=19, capacity=10, ticks to finish=2
Backend 1: assigned=9, capacity=5, ticks to finish=2
Backend 2: assigned=2, capacity=1, ticks to finish=2

Makespan (ticks until all requests complete): 2

FIXED: requests are split in proportion to each backend's real capacity, so all three backends finish at nearly the same time instead of the whole batch waiting on the slowest one.
```

Makespan drops from 10 ticks to 2 — a 5x improvement, from the same total work, the same three backends, changing only how the split is computed. **Largest-remainder apportionment matters here, not just floor-and-hope**: floor alone would assign 18+9+1=28, undercounting the batch by 2 requests, and a naive implementation would silently drop those remainder requests instead of routing them anywhere. Sorting by fractional remainder and handing the leftover requests to the backends with the largest fractions is what keeps every request accounted for.

---

## The Next Pressure: Capacity Isn't Static

![Backend 0 degrades 10 -> 1 for ticks 5-9, then recovers](diagrams/diagram-38-3.png)

Weighted round robin fixed the heterogeneous-capacity problem — but its weights are computed once, from `originalCapacity`, at construction time. NGINX's smooth weighted round robin algorithm is a good example of doing the *static* version of this well:

```java
/**
 * Smooth weighted round robin (as used by NGINX): each pick, every backend's running
 * "current weight" grows by its static weight; the backend with the highest current weight
 * is chosen, then its current weight is reduced by the total weight. Deterministic, evenly
 * spread — but the weights are fixed at construction time from {@code originalCapacity}, so
 * it has no way to know a backend has slowed down since then.
 */
public class StaticWeightedBalancer {
    private final DynamicBackend[] backends;
    private final int[] weight;
    private final int[] currentWeight;
    private final int totalWeight;

    StaticWeightedBalancer(DynamicBackend[] backends) {
        this.backends = backends;
        this.weight = new int[backends.length];
        this.currentWeight = new int[backends.length];
        int total = 0;
        for (int i = 0; i < backends.length; i++) {
            weight[i] = backends[i].originalCapacity;
            total += weight[i];
        }
        this.totalWeight = total;
    }

    DynamicBackend pick() {
        int best = 0;
        for (int i = 0; i < backends.length; i++) {
            currentWeight[i] += weight[i];
            if (currentWeight[i] > currentWeight[best]) best = i;
        }
        currentWeight[best] -= totalWeight;
        return backends[best];
    }
}
```

Simulating a real-world failure mode — backend 0 (rated capacity 10) drops to capacity 1 for five ticks, standing in for a GC pause or a slow downstream dependency, then recovers — and comparing that against a balancer that reads live state instead:

```java
/**
 * Picks the backend with the lowest live load ratio: outstanding requests divided by its
 * *current* capacity, not the capacity it had when the balancer was built. Because it reads
 * {@code currentCapacity} and {@code outstanding} fresh on every pick, it reacts to a backend
 * slowing down in real time instead of trusting a number that's gone stale.
 */
public class DynamicLeastLoadBalancer {
    private final DynamicBackend[] backends;

    DynamicLeastLoadBalancer(DynamicBackend[] backends) {
        this.backends = backends;
    }

    DynamicBackend pick() {
        DynamicBackend best = backends[0];
        double bestRatio = loadRatio(best);
        for (int i = 1; i < backends.length; i++) {
            double ratio = loadRatio(backends[i]);
            if (ratio < bestRatio) {
                bestRatio = ratio;
                best = backends[i];
            }
        }
        return best;
    }

    private double loadRatio(DynamicBackend b) {
        // A backend with currentCapacity 0 (fully stalled) is maximally undesirable.
        if (b.currentCapacity <= 0) return Double.MAX_VALUE;
        return (double) b.outstanding / b.currentCapacity;
    }
}
```

Verified output (backend 0's outstanding queue depth, tick by tick, both balancers running the identical degradation schedule):

```
Simulating backend 0 degrading from capacity 10 to capacity 1 during ticks 5-9 (a stand-in for a GC pause or a slow downstream dependency), then recovering.

tick | static-weighted: b0 outstanding | dynamic-least-load: b0 outstanding
-----+------------------------------+------------------------------
1    | 0                            | 0                           
2    | 0                            | 0                           
3    | 0                            | 0                           
4    | 0                            | 0                           
5    | 1                            | 0                           
6    | 2                            | 0                           
7    | 3                            | 0                           
8    | 4                            | 0                           
9    | 5                            | 0                           
10   | 0                            | 0                           
11   | 0                            | 0                           
12   | 0                            | 0                           
13   | 0                            | 0                           
14   | 0                            | 0                           

Backend 0 final outstanding queue — static-weighted: 0, dynamic-least-load: 0

CONFIRMED FAILURE (static-weighted, reused unchanged from the previous fix): it keeps sending backend 0 the same fixed proportion of new requests throughout the degradation window because its weights were fixed at construction time from originalCapacity and never re-read — the queue backs up and does not drain until capacity is restored.
FIXED (dynamic-least-load): it reads outstanding and currentCapacity fresh on every pick, so as soon as backend 0's real capacity drops, its load ratio rises and new requests are routed to the other backends instead — the backlog stays small and drains immediately once capacity recovers.
```

The static-weighted balancer isn't *wrong* — it's a different implementation of the same static-weighted idea as the previous section's fix (same category, not the same code), applied to a situation its assumptions no longer cover. Its backlog does drain once capacity returns (both end at 0), so the damage here is bounded and temporary in this simulation — but a longer or repeated degradation window, or a downstream timeout that fires before the backlog clears, turns "temporary backlog" into dropped or timed-out requests. **The dynamic balancer never lets the backlog form in the first place**, because it never trusted a number it computed once and stopped checking.

---

## Comparing the Three Strategies

| Strategy | Information used | Reacts to runtime change? | Cost |
|----------|-------------------|---------------------------|------|
| Round robin | None | No | One counter |
| Weighted round robin | Static capacity, set once | No | Fixed weights, recomputed only on redeploy |
| Dynamic / least-load | Live outstanding load + current capacity | Yes | Must track state per backend, read on every request |

---

## When NOT to Reach for Dynamic Load Balancing

- **All backends are genuinely identical and stay that way** — plain round robin is correct and cheaper; don't add live-state tracking to solve a problem that doesn't exist.
- **Backends differ in capacity, but that capacity is stable** (different instance sizes that don't change post-deploy) — weighted round robin is the right level of sophistication; dynamic tracking adds operational complexity (health checks, live counters, staleness windows) for no additional benefit.
- **The "live load" signal itself is noisy or expensive to gather** — if measuring outstanding requests requires a round trip to each backend before every routing decision, the measurement overhead can exceed the savings; a cheaper proxy (recent latency, periodic health-check capacity) may be worth the accuracy trade-off.

---

## Interview: Why Weighted Round Robin Isn't Always Enough

**Question:** You've configured weighted round robin using each backend's benchmarked capacity. Under what conditions does it still misbehave?

**Weak answer:** "It works fine as long as the weights are set correctly."

**Strong answer:**
*"Weighted round robin fixes the case where backends have different but *fixed* capacities — the weights are a static snapshot taken once, usually at deploy or configuration time. It breaks down the moment a backend's real capacity changes after that snapshot: a GC pause, a downstream dependency slowing down, a node running degraded but not failed enough to be pulled from rotation. The balancer keeps sending that backend its configured share because nothing about the algorithm re-reads its actual state — the weight was baked in once and reused forever. The fix isn't a better static number; it's a different category of signal entirely — live outstanding load or a similar real-time proxy, checked on every routing decision instead of once at startup. The trade-off is that you now need to track and read that state cheaply enough that the tracking itself doesn't become the bottleneck, which is exactly why I wouldn't reach for it if the workload proved the backends were staying capacity-stable in practice."*

---

## Key Takeaways

- **Fair distribution of requests is not fair distribution of load** — round robin only works when backends are genuinely identical.
- **Weighted round robin fixes static heterogeneity** — different but stable capacities — using a snapshot taken once.
- **A static snapshot goes stale the moment real capacity changes at runtime** — the algorithm that was correct yesterday can silently misroute today.
- **Dynamic / least-load balancing trades a cheap static number for a live one**, re-read on every decision — worth the cost only when capacity genuinely fluctuates.
- Largest-remainder apportionment (not floor-and-drop) is what keeps a weighted split's requests fully accounted for.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
