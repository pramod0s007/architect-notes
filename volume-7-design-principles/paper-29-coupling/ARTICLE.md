# Coupling — Hidden Dependencies and How They Spread

*Coupling is the quality attribute nobody names until it costs a release. This paper shows the taxonomy of coupling types, the incident each one causes, and how to measure whether a fix actually reduced coupling — or just moved it.*

---

![Cover](diagrams/cover.png)

A Friday deploy of the pricing service broke checkout in a completely unrelated fulfillment service. Nobody had touched fulfillment code that week.

The on-call engineer traced it to this:

```java
class PricingEngine {
    public List<LineItem> pendingAdjustments = new ArrayList<>();

    public double computeTotal(Order order) {
        double total = order.getSubtotal();
        for (LineItem item : pendingAdjustments) {
            total -= item.getAdjustment();
        }
        return total;
    }
}

// FulfillmentService — written by a different team, 8 months later
class FulfillmentService {
    void reserveInventory(Order order, PricingEngine engine) {
        engine.pendingAdjustments.clear(); // "just resetting state before reserving"
        // ... reservation logic
    }
}
```

`FulfillmentService` reached directly into `PricingEngine`'s public mutable field and cleared it — mid-checkout, before pricing had finished applying adjustments. The fulfillment team had no idea pricing was still reading that list. The pricing team had no idea fulfillment existed.

**That is coupling pressure.** Not "these two classes know about each other." The pressure is: **a change in one module breaks a module its own team has never seen, and neither team can predict it without reading the other's source.**

---

## The Actual Definition

Coupling was formally defined by W.P. Stevens, G.J. Myers, and L.L. Constantine in "Structured Design," *IBM Systems Journal* (1974). The now-standard five-type table below was later popularized by Meilir Page-Jones in *The Practical Guide to Structured Systems Design* (1980). Coupling is not one thing — it's a spectrum of *how* one module depends on another:

| Type | What's shared | Example |
|------|---------------|---------|
| **Content coupling** | One module reaches into another's internals | `engine.pendingAdjustments.clear()` above |
| **Common coupling** | Both modules read/write the same global/shared mutable state | A static `AppConfig.currentDiscountRate` field mutated from two services |
| **Control coupling** | One module passes a flag that dictates another's internal behavior | `invoice.generate(true)` — `true` meaning what, exactly? |
| **Stamp coupling** | One module passes a whole data structure but only needs part of it | Passing a full `Customer` object to a function that only reads `.zipCode` |
| **Data coupling** | Modules share only the exact primitive/data needed, nothing more | `computeTax(zipCode, subtotal)` |

The pressure decreases as you move down this table. **Data coupling is the goal, not zero coupling** — two modules that never communicate can't collaborate either.

![The coupling spectrum — data coupling is the goal, not zero coupling](diagrams/diagram-29-3.png)

---

## Start Simple — Passing Exactly What's Needed Is Not a Coupling Problem

```java
class RateCalculator {
    double quote(double weightKg, String destinationZip) { ... }
}

class LabelPrinter {
    void print(String destinationZip) { ... }
}
```

Two classes, both needing shipping data. Is this a coupling problem?

**No — this is data coupling, the goal state.** `RateCalculator` receives exactly the two primitives it uses. `LabelPrinter` receives exactly the one primitive it uses. Neither has to accept a field it ignores, and neither exposes anything about the other's internals.

Compare that to what happens the moment convenience wins and a single `ShippingQuoteFat` struct (weight, zip, loyalty tier, promo code, warehouse ID) gets passed to both instead — `LabelPrinter` now receives four fields it will never read. **Ask: does this consumer use the whole structure, or a slice of it?** If a slice, the parameter list is a lie about what's actually needed — that's stamp coupling, the row directly above data coupling in the table (runnable version: `shipping-quote/` in this paper's code samples).

---

## The Pressure: Control Coupling Hiding in a Boolean

Six months into the pricing service, a "hotfix" ships:

```java
class InvoiceGenerator {
    String generate(Order order, boolean skipTaxRounding) {
        double total = order.getTotal();
        if (!skipTaxRounding) {
            total = Math.round(total * 100) / 100.0;
        }
        return renderInvoice(order, total);
    }
}

// Three call sites, three different teams, same month:
invoiceGenerator.generate(order, false);              // billing team
invoiceGenerator.generate(order, true);                // refunds team — "refunds don't round, right?"
invoiceGenerator.generate(order, isWholesaleOrder());  // sales team — nobody knows why
```

Nobody calling `generate()` can tell what `true` or `false` means without opening `InvoiceGenerator`'s source. The sales team's call — `isWholesaleOrder()` — was a guess. It was wrong; wholesale orders needed rounding too. The bug shipped for four months before a customer complained about a fractional-cent invoice mismatch.

**This is control coupling's real cost**: every caller must understand the callee's internal branching to use it correctly, and that understanding lives in nobody's head consistently.

---

## The Principle Applied

![Coupling — Collapsing a Boolean Flag Into Named Behavior](diagrams/diagram-29-1.png)

Replace the flag with named behavior. The caller states *what it wants*, not *how to branch internally*:

```java
interface TaxRoundingPolicy {
    double apply(double total);
}

class StandardRounding implements TaxRoundingPolicy {
    public double apply(double total) {
        return Math.round(total * 100) / 100.0;
    }
}

class NoRounding implements TaxRoundingPolicy {
    public double apply(double total) {
        return total;
    }
}

class InvoiceGenerator {
    String generate(Order order, TaxRoundingPolicy policy) {
        double total = policy.apply(order.getTotal());
        return renderInvoice(order, total);
    }
}

// Call sites are now self-documenting:
invoiceGenerator.generate(order, new StandardRounding());
invoiceGenerator.generate(refundOrder, new NoRounding());
```

No caller needs to read `InvoiceGenerator`'s source to know what it's requesting. The policy name *is* the documentation. This is the same fix DIP uses (Paper 24) — but the diagnosis that got us here was coupling analysis, not an abstraction-first design decision. **Coupling names the smell. DIP is one of several fixes for it.**

For the content-coupling case from the opening story, the fix is narrower: stop exposing mutable internals.

```java
class PricingEngine {
    private final List<LineItem> pendingAdjustments = new ArrayList<>();

    public double computeTotal(Order order) { ... }
    public void addAdjustment(LineItem item) { pendingAdjustments.add(item); }
    // no getter that returns the live list — callers get a defensive copy if they need to read it
    public List<LineItem> viewAdjustments() { return List.copyOf(pendingAdjustments); }
}
```

`FulfillmentService` can no longer clear pricing's internal state, because it never had a reference to the real list — only ever a copy.

![Content coupling: exposed internals vs. defensive copy](diagrams/diagram-29-2.png)

---

## The Wrong Fix: Decoupling Into Untraceable Flows

The overcorrection: replace every direct call with an event on a shared bus.

```java
// Everything talks through events now — nothing calls anything directly
eventBus.publish(new InventoryReservationRequested(order.getId()));
```

Six months later, an incident review needs to answer: "what listens to `InventoryReservationRequested`, and in what order do they run?" The answer requires grepping the entire codebase for subscribers, because nothing in the call site says who's listening. The team traded compile-time coupling (visible, IDE-navigable, breaks the build loudly) for runtime coupling (invisible, breaks silently in production).

**Decoupling has a cost too**: traceability. A direct method call you can "Go to Definition" on. A published event you can only find by searching string literals across every service.

---

## Coupling vs Cohesion — Not the Same Axis

- **Coupling** — how much modules depend on each other. Lower is generally better.
- **Cohesion** — how well the contents of a single module belong together. Higher is generally better.

They are not opposites, and one does not guarantee the other. `TaxRoundingPolicy` above is low-coupling (implementations know nothing about `InvoiceGenerator`'s internals) **and** high-cohesion (each implementation does exactly one rounding rule, nothing else). But you can also build a low-coupling system out of low-cohesion god-classes that each do five unrelated things while barely talking to each other — decoupled, and still a mess. Coupling and cohesion have to be evaluated separately. SRP (Paper 20) is really a cohesion argument under a different name — "one reason to change" is another way of asking whether a class's contents belong together — even though that paper doesn't use the word "cohesion" explicitly.

![Coupling vs. Cohesion — two independent axes](diagrams/diagram-29-4.png)

---

## Coupling at the Architecture Scale

The examples above are class-level. The same taxonomy applies to services:

| Level | Coupling type | Real-world signal |
|-------|---------------|--------------------|
| Class | Content | Reaching into another object's exposed internal collection |
| Service | Common | Two services reading the same shared database table directly |
| Service | Control | One service's API takes a mode flag that changes a downstream service's behavior |
| Service | Stamp | Passing an entire customer record over the wire when only a customer ID was needed |
| Service | Temporal | Service B only works correctly if it's deployed *after* service A — coupling through deploy order |

Temporal coupling is the one that doesn't have a class-level analogue on the table above — it's unique to distributed systems, and it's the one architects miss most often because nothing in the code shows it. It shows up only in a deploy runbook or a postmortem.

---

## When NOT to Reduce Coupling Further

- **Within a single team's module boundary** — two classes that are always changed together by the same team, for the same reason, gain nothing from an interface between them. That's ceremony, not decoupling.
- **When the abstraction can't be named** — if you can't name what the interface represents (see Paper 24's fraud-detection example, where every abstraction had a clear name), you're probably hiding coupling behind indirection, not removing it.
- **Startup-critical paths** — a direct call you can step through in a debugger during an incident is sometimes worth more than an event you can't trace, especially in a codebase too young to have mature distributed tracing.

---

## Interview: Coupling at Depth

**Question:** How do you decide whether two components are "too coupled"?

**Weak answer:** "If they call each other directly, that's tight coupling. Use interfaces."

**Strong answer:**
*"I look at what kind of coupling it is before deciding it's a problem. Data coupling — passing the exact primitives needed — is fine and often preferable to an interface, because it's simple and traceable. What I actually flag is content coupling — one module touching another's internals — and control coupling — a flag whose meaning lives only in the callee's source. Those two cause incidents because the caller can be wrong without any compiler error. I also check the fix isn't just moving the coupling into an event bus with no discoverability — that trades a loud, traceable dependency for a silent, undiscoverable one. The real question isn't 'coupled or not,' it's 'can a new engineer read the call site and know what it does, without opening the other file.'"*

---

## Key Takeaways

- **Coupling is a spectrum, not a binary.** Data coupling is the goal — not zero coupling.
- **Content and control coupling are the dangerous ones** — they let a caller be wrong without any compile error.
- **Coupling and cohesion are different axes.** Fixing one doesn't fix the other.
- **Decoupling has a cost**: replacing a direct call with an event trades traceability for flexibility. That trade isn't free.
- At the service level, watch for **temporal coupling** — it doesn't show up in code, only in deploy order.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
