# Service Discovery

*A rolling redeploy retired one backend instance and brought up a replacement on a new address. Nothing told the caller. It kept dialing the retired address, got connection-refused on every attempt, and never once talked to the replacement that was sitting there ready to serve traffic. The replacement had a working process and zero requests.*

---

![Cover](diagrams/cover.png)

A locator returned the same fixed list of addresses every time it was asked, because that list was all it had ever been given:

```java
import java.util.*;

/**
 * A hardcoded list of backend addresses, fixed at deploy time. Nothing about this class
 * knows whether the addresses it returns are still backed by a running instance.
 */
public class StaticServiceLocator {
    private final List<String> addresses;

    StaticServiceLocator(List<String> addresses) {
        this.addresses = addresses;
    }

    List<String> resolve() {
        return addresses;
    }
}
```

This is completely correct as a data structure — it returns exactly what it was given, every time, with perfect consistency. The bug isn't in the class. It's in the assumption that the list, once correct, stays correct. **A backend address is a fact about the world at a point in time, and the world keeps moving after that point.**

---

## The Actual Definition

Service discovery is the mechanism by which a caller finds the current network location of a callee, instead of having that location baked into configuration ahead of time. Two pieces make it work:

- **Registration** — a running instance announces "I exist, here's my address" (and keeps re-announcing, so the registry knows it's still there).
- **Resolution** — a caller asks "who's currently available to handle this," and gets back addresses that reflect the present, not the last deploy.

The word "discovery" is doing real work in that name: the caller isn't told where to go, it *discovers* where to go, on demand, from a source that's kept current. A hardcoded list is the opposite of discovery — it's a claim made once and never re-checked.

---

## Start Simple — A List That Genuinely Never Changes

If a system has exactly one backend instance, running on a fixed address for the system's entire lifetime — a single on-prem server with a static IP that's never redeployed — a hardcoded address is not a bug, it's an accurate description of a system that has no discovery problem to solve. **The failure only appears once instances can come and go**: autoscaling, rolling deploys, spot instance termination, container rescheduling. Any environment where "the current set of backends" is a variable, not a constant, needs an actual discovery mechanism instead of a snapshot.

---

## The Pressure: A Redeploy the Locator Never Hears About

![Static locator: 1 of 3 calls hits a retired address](diagrams/diagram-39-1.png)

Three backends behind a `StaticServiceLocator`, then a normal rolling redeploy retires one and brings up a replacement:

```java
import java.util.*;

public class Main {
    public static void main(String[] args) {
        // Addresses baked into config at the last deploy.
        StaticServiceLocator locator = new StaticServiceLocator(
            Arrays.asList("10.0.0.1:8080", "10.0.0.2:8080", "10.0.0.3:8080"));

        // A redeploy happens: 10.0.0.1 is torn down and replaced by a new instance at
        // 10.0.0.4 — normal behavior for a rolling deploy on ephemeral infrastructure.
        Set<String> actuallyRunning = new HashSet<>(
            Arrays.asList("10.0.0.2:8080", "10.0.0.3:8080", "10.0.0.4:8080"));
        // ... resolves the static list, checks each address against reality
    }
}
```

Verified output:

```
Static locator still returns: [10.0.0.1:8080, 10.0.0.2:8080, 10.0.0.3:8080]
Actually running right now:  [10.0.0.2:8080, 10.0.0.3:8080, 10.0.0.4:8080]
Call to 10.0.0.1:8080 -> CONNECTION REFUSED
Call to 10.0.0.2:8080 -> OK
Call to 10.0.0.3:8080 -> OK

Failed calls: 1 out of 3

CONFIRMED FAILURE: the locator's address list was fixed at construction time. A normal redeploy retired 10.0.0.1 and brought up 10.0.0.4, but nothing tells the locator that happened — every call to the retired address fails, and the new instance never receives a single request.
```

One-third of calls fail, and the failure has nothing to do with the new instance's health — it's perfectly healthy and gets zero traffic. Both problems (dead-address calls, unused capacity) have the same root cause: a list that was correct once and is trusted forever.

---

## The Fix: A Registry With a Lease, Not a List

![Heartbeat registry: leases expire, new instances self-register](diagrams/diagram-39-2.png)

```java
import java.util.*;

/**
 * A registry where instances register themselves and renew a lease via periodic heartbeats.
 * An instance is only returned by {@code resolve()} while its lease hasn't expired — no
 * hardcoded list, no stale addresses left behind after a redeploy or a crash.
 */
public class HeartbeatRegistry {
    private static final int TTL_TICKS = 3;
    private final Map<String, Integer> lastHeartbeatTick = new LinkedHashMap<>();

    void heartbeat(String address, int currentTick) {
        lastHeartbeatTick.put(address, currentTick);
    }

    List<String> resolve(int currentTick) {
        List<String> live = new ArrayList<>();
        for (Map.Entry<String, Integer> entry : lastHeartbeatTick.entrySet()) {
            if (currentTick - entry.getValue() <= TTL_TICKS) {
                live.add(entry.getKey());
            }
        }
        return live;
    }
}
```

Simulating the same redeploy — 10.0.0.1 crashes after tick 3 and never heartbeats again, 10.0.0.4 starts heartbeating from tick 5 — with a 3-tick TTL:

```
tick | heartbeats sent this tick               | resolve() returns
-----+------------------------------------------+-------------------
1    | [10.0.0.2:8080, 10.0.0.3:8080, 10.0.0.1:8080] | [10.0.0.2:8080, 10.0.0.3:8080, 10.0.0.1:8080]
3    | [10.0.0.2:8080, 10.0.0.3:8080, 10.0.0.1:8080] | [10.0.0.2:8080, 10.0.0.3:8080, 10.0.0.1:8080]
4    | [10.0.0.2:8080, 10.0.0.3:8080]             | [10.0.0.2:8080, 10.0.0.3:8080, 10.0.0.1:8080]
5    | [10.0.0.2:8080, 10.0.0.3:8080, 10.0.0.4:8080] | [10.0.0.2:8080, 10.0.0.3:8080, 10.0.0.1:8080, 10.0.0.4:8080]
7    | [10.0.0.2:8080, 10.0.0.3:8080, 10.0.0.4:8080] | [10.0.0.2:8080, 10.0.0.3:8080, 10.0.0.4:8080]
```
*(abbreviated — full 10-tick table in the repo; 10.0.0.1's last heartbeat was tick 3, so it stays inside its 3-tick lease through tick 6 and drops out starting tick 7)*

```
FIXED: no hardcoded address list anywhere. 10.0.0.1 drops out of resolve() on its own once its lease expires (3 ticks after its last heartbeat, at tick 7), and 10.0.0.4 starts appearing the moment it begins heartbeating at tick 5 — the registry reflects reality instead of a snapshot taken at deploy time.
```

Notice the lease doesn't expire the instant the crash happens — it expires after the TTL window passes with no renewal. **That delay is a deliberate trade-off, not a bug**: a registry with zero tolerance for missed heartbeats would evict instances on a single dropped network packet. The TTL absorbs transient blips; it costs a bounded window of staleness (here, up to 3 ticks) in exchange for not overreacting to noise.

---

## The Next Pressure: Alive Isn't the Same Claim as Healthy

![10.0.0.3 keeps heartbeating while health-sick, ticks 4-7](diagrams/diagram-39-3.png)

The heartbeat registry fixed "does the process still exist" — but a heartbeat only proves the process that sends it is running, not that the process can actually do its job. A backend with a saturated thread pool, or a dead connection to its own database, can keep its heartbeat thread running perfectly while every real request it receives fails or times out:

```java
import java.util.*;

/**
 * Wraps a HeartbeatRegistry with active health checks. An instance can keep heartbeating
 * (the process is alive, the lease never expires) while failing to actually serve requests
 * correctly — a saturated thread pool, a dead downstream dependency. resolve() only returns
 * instances that are both leased (heartbeating) AND have last reported healthy.
 */
public class HealthCheckingRegistry {
    private final HeartbeatRegistry heartbeats;
    private final Map<String, Boolean> lastHealthCheck = new LinkedHashMap<>();

    HealthCheckingRegistry(HeartbeatRegistry heartbeats) {
        this.heartbeats = heartbeats;
    }

    void reportHealthCheck(String address, boolean healthy) {
        lastHealthCheck.put(address, healthy);
    }

    List<String> resolve(int currentTick) {
        List<String> live = new ArrayList<>();
        for (String address : heartbeats.resolve(currentTick)) {
            if (lastHealthCheck.getOrDefault(address, true)) {
                live.add(address);
            }
        }
        return live;
    }
}
```

Verified output — one instance heartbeats every tick without interruption, but fails its independent health check for four ticks in the middle of the run:

```
Instance 10.0.0.3:8080 keeps heartbeating every tick (process is alive), but its own health checks fail during ticks 4-7 (a stand-in for a saturated thread pool or a dead downstream dependency), then recover.

tick | heartbeat-only resolve()               | health-checked resolve()
-----+----------------------------------------+-------------------------
1    | [10.0.0.2:8080, 10.0.0.3:8080]         | [10.0.0.2:8080, 10.0.0.3:8080]
3    | [10.0.0.2:8080, 10.0.0.3:8080]         | [10.0.0.2:8080, 10.0.0.3:8080]
4    | [10.0.0.2:8080, 10.0.0.3:8080]         | [10.0.0.2:8080]
7    | [10.0.0.2:8080, 10.0.0.3:8080]         | [10.0.0.2:8080]
8    | [10.0.0.2:8080, 10.0.0.3:8080]         | [10.0.0.2:8080, 10.0.0.3:8080]

CONFIRMED FAILURE (heartbeat-only registry, reused unchanged from the previous fix): 10.0.0.3:8080 never stops heartbeating, so its lease never expires and it stays in every resolve() call throughout the sick window — callers keep getting routed to an instance that cannot actually serve their requests.
FIXED (health-checked registry): an independent health probe, not the heartbeat channel, decides routability — 10.0.0.3:8080 is excluded the moment its health check fails and reappears the moment it recovers, regardless of what its heartbeat is doing.
```
*(abbreviated — full 10-tick table in the repo)*

The heartbeat-only registry isn't wrong about what it measures — it correctly reports "this process is still running" the entire time, and that's true. The mistake is upstream of the registry: treating "still running" as a proxy for "still able to serve requests," when those are two different facts that can diverge for exactly as long as a dependency stays broken.

---

## Comparing the Three Approaches

| Approach | Detects a redeploy? | Detects alive-but-unhealthy? | Cost |
|----------|----------------------|-------------------------------|------|
| Static locator | No | No | None — but wrong the moment topology changes |
| Heartbeat/TTL registry | Yes | No | Heartbeat channel + bounded staleness window |
| Health-checked registry | Yes | Yes | Independent probe per instance, on top of heartbeats |

---

## When NOT to Add Active Health Checks

- **Topology genuinely never changes** — see "Start Simple." No discovery mechanism is needed at all.
- **The registry's heartbeat channel already reflects real capacity to serve** — if the same code path that sends a heartbeat also verifies the request-handling path is healthy (not just "the process is up"), a separate health-check layer is redundant.
- **The health signal is more expensive or fragile than the failure it prevents** — an aggressive health check that itself times out under load can evict healthy instances during a traffic spike, turning a monitoring mechanism into the outage.

---

## Interview: Heartbeats vs. Health Checks

**Question:** Your service registry uses heartbeats with a TTL. Why would you also add active health checks?

**Weak answer:** "To make sure instances are really alive."

**Strong answer:**
*"A heartbeat proves the process that sends it is running — nothing more. It's usually a lightweight, independent thread, so it can keep firing on schedule even while the request-handling path inside the same process is completely broken: a saturated thread pool, a dead connection pool to the database, an unhandled OOM in one subsystem. I've seen a registry keep routing production traffic to an instance for several minutes after it stopped being able to serve a single request successfully, purely because its heartbeat thread was independent of the code that was actually failing. Active health checks close that gap by probing the thing that actually matters — can this instance handle a real request right now — on its own signal, separate from whether the process is technically alive. The trade-off is you're adding another moving part: the health check itself needs to be cheap and reliable, or an aggressive one that times out under load can start evicting healthy instances during exactly the traffic spike where you need all of them."*

---

## Key Takeaways

- **A hardcoded address list is a claim made once and never re-checked** — correct until the first redeploy, wrong forever after.
- **Registration + lease-based resolution replaces a snapshot with a live view** — instances announce themselves and are trusted only while they keep renewing.
- **A TTL's staleness window is a deliberate trade-off** — it absorbs transient blips at the cost of a bounded delay before eviction.
- **"Still running" and "still able to serve requests" are different facts** — a heartbeat proves the former; only an active health check proves the latter.
- Add complexity (health checks, shorter TTLs, faster probes) only when the failure mode it prevents has actually shown up — see "When NOT To."
