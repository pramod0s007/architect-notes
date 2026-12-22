# Abstraction — Choosing the Right Level

*Abstraction is not "make it generic." It's a promise about what callers don't need to know — and every abstraction that promises too little, or too much, breaks in a specific, predictable way. This paper shows both failure directions and how to find the level that actually holds.*

---

![Cover](diagrams/cover.png)

A "simple" refund calculation turned into a three-day incident. The `PaymentGateway` interface looked clean:

```java
interface PaymentGateway {
    boolean charge(double amount);
}
```

One implementation, `StripeGateway`, worked fine for eighteen months. Then a second processor, `WireTransferGateway`, was added for large B2B invoices. Wire transfers don't confirm instantly — they take 1-3 business days and the caller needs to know the payment is *pending*, not just success-or-fail.

There was no way to express "pending" through `boolean charge(double amount)`. The engineer who added `WireTransferGateway` had two bad options: return `true` immediately and hope, or make `charge()` block for three days. They chose to return `true` immediately. Refunds processed against payments that hadn't actually cleared. Finance caught it three days later when a wire transfer bounced.

**That is an abstraction-level failure.** Not "we didn't have an interface" — they had one. The interface promised less than callers actually needed to know, so the missing information got smuggled in as a lie (`true` for "probably, we hope").

---

## The Actual Definition

Abstraction is a **promise about what the caller does not need to know**, not a generic word for "using an interface." Barbara Liskov's original framing (in the context of abstract data types, 1974) is the useful one: an abstraction is correct when every implementation behind it can be swapped without the caller's reasoning about correctness changing.

The `PaymentGateway` interface violates this the moment a caller *has* to ask "which implementation is this?" to write correct code. That question means the abstraction chose the wrong level — it hid information the caller actually needed (settlement is async) and exposed information the caller didn't (a boolean that looks synchronous).

---

## Start Simple — Not Every Method Needs an Interface

```java
class TaxCalculator {
    double calculate(double amount, String stateCode) {
        return amount * rateFor(stateCode);
    }
}
```

One implementation. One tax jurisdiction model. No planned second implementation. Does this need an `interface TaxCalculator` extracted above it?

**No — not yet.** An abstraction with exactly one implementation and no variation on the horizon isn't hiding anything; it's just a name. Extracting an interface here adds a file and a lookup with no caller benefit. **The moment to introduce the abstraction is when a second, genuinely different implementation is about to exist** — not before, on the speculation that one might.

---

## The Pressure: An Abstraction That Promises Too Little

![Abstraction — When a Boolean Return Can't Express Reality](diagrams/diagram-28-1.png)

Six months after `WireTransferGateway` shipped its `true`-and-hope fix, a third processor arrives: `CryptoGateway`, which settles asynchronously too — a confirmation can take long enough that "pending" is the honest answer for most of its lifetime, and the business wants room to represent an outright failure as a third state, not just success-or-not. The interface now needs to express states the type system currently has no room for:

```java
// v1 — the abstraction promises less than reality requires
interface PaymentGateway {
    boolean charge(double amount); // true = ??? (success? pending? we don't know)
}
```

Every caller of `charge()` across the codebase has learned to treat `true` as "done" — because that's what the interface promises. The promise is wrong, and nothing in the type signature says so.

```java
// v2 — the abstraction promises what callers actually need to know
enum SettlementStatus { CONFIRMED, PENDING, FAILED }

interface PaymentGateway {
    SettlementStatus charge(double amount);
}

class StripeGateway implements PaymentGateway {
    public SettlementStatus charge(double amount) {
        return SettlementStatus.CONFIRMED; // card payments settle synchronously
    }
}

class WireTransferGateway implements PaymentGateway {
    public SettlementStatus charge(double amount) {
        return SettlementStatus.PENDING; // truthfully — settlement takes 1-3 business days
    }
}
```

`PENDING` is now representable, not smuggled in as a lie. A caller who ignores it is making a visible choice a reviewer can catch — not being told by the interface that everything is already settled.

---

## The Wrong Direction: An Abstraction That Promises Too Much

The overcorrection looks like this — an interface designed to cover every possible future payment method, including ones nobody has built yet:

```java
interface PaymentGatewayBloated {
    SettlementStatus charge(double amount);
    SettlementStatus chargeRecurring(double amount, String scheduleId);
    void registerWebhookForSettlementUpdates(String url); // only crypto needs this
    double getExchangeRate(String fromCurrency, String toCurrency); // only crypto needs this
}
```

`StripeGateway` now has to implement `registerWebhookForSettlementUpdates()` and `getExchangeRate()` even though neither means anything for card payments — dead methods that throw `UnsupportedOperationException`, which is Paper 22's LSP violation wearing an abstraction's clothing. **An abstraction that promises capabilities only one implementation actually has is not abstract — it's a leaky union of every implementation's concerns, forced onto all of them.**

The fix is the same lesson as Interface Segregation (Paper 23): split by capability, not by "everything payment-related."

```java
interface PaymentGateway {
    SettlementStatus charge(double amount);
}

interface RefundCapable {
    boolean refundPartial(String transactionId, double amount, String reason);
}

interface RecurringCapable {
    SettlementStatus chargeRecurring(double amount, String scheduleId);
}
```

`StripeGateway implements PaymentGateway, RefundCapable, RecurringCapable`. `CryptoGateway implements PaymentGateway` only — and the type system now tells callers, correctly, that crypto payments can't be scheduled recurringly, instead of that call silently no-op-ing or throwing at runtime.

![Too much abstraction: capability split fixes the leak](diagrams/diagram-28-2.png)

---

## Finding the Right Level

| Signal | Too little abstraction (leaky) | Right level | Too much abstraction (leaky in the other direction) |
|--------|-------------------------------|--------------|--------------------------------------------------------|
| Caller behavior | Callers ask "which impl is this?" before calling | Callers write against the interface only | Callers call methods that throw for their specific impl |
| Type signature | Doesn't have room to express real outcomes (e.g. `boolean` for a 3-state outcome) | States/outcomes map 1:1 to what callers must branch on | Signature includes methods only one implementation can honor |
| New implementation cost | Requires hacking around missing states (the `true`-and-hope fix) | Implement the interface, done | Requires implementing or stubbing methods irrelevant to this implementation |
| Test cost | Tests need implementation-specific `instanceof` branches | Tests run against the interface with any implementation | Tests need to know which methods are "real" per implementation |

---

![Finding the right level — a promise that holds in both directions](diagrams/diagram-28-3.png)

## Abstraction vs. Generalization

These get conflated constantly:

- **Abstraction** — hiding implementation detail behind a stable contract. `PaymentGateway.charge()` is an abstraction over Stripe/wire/crypto.
- **Generalization** — writing code to handle cases that don't exist yet. A `charge(Map<String, Object> params)` signature is generalized (it *could* accept anything) but is not more abstract — it actually leaks more, because now every caller has to know which keys matter for which implementation.

Generalizing a signature into `Object` or `Map<String, Object>` is often mistaken for "more abstract." It's the opposite: it removes the compiler's ability to enforce the promise at all. YAGNI (Paper 27) is the check against this — don't generalize for a case you don't have yet.

---

## When NOT to Add an Abstraction

- **One implementation, no second one in sight** — see "Start Simple" above. An interface with one implementer and no test-double need is a name, not a boundary.
- **When the variation is a configuration value, not a behavior** — if the "different implementations" only differ by a constant (a tax rate, a URL), a parameter solves it; you don't need a `TaxCalculator` interface hierarchy for that.
- **Framework seams you don't own** — don't wrap a well-abstracted library type in your own abstraction "just in case" you switch libraries; that's speculative and usually never pays off (see Paper 27, YAGNI).

---

## Interview: Abstraction at Depth

**Question:** How do you know if an abstraction is at the right level?

**Weak answer:** "Use interfaces so the code is more flexible and testable."

**Strong answer:**
*"I check it from both directions. Too little abstraction shows up as callers needing to know which concrete implementation they're talking to before they can call it correctly — that's a sign the interface hid information the caller actually needed, like a boolean standing in for a three-state outcome. Too much abstraction shows up as one implementation having to stub or throw on methods that only exist for a different implementation — that's the interface leaking one implementation's shape onto all of them. The right level is where every implementation can honor every method on the interface truthfully, and no caller ever needs to ask 'which one is this?' to write correct code. I've seen the too-little failure cost real money — a payment gateway abstraction that couldn't express 'pending' led to refunds processing against unsettled payments."*

---

## Key Takeaways

- **Abstraction is a promise about what callers don't need to know** — not a synonym for "has an interface."
- **Too little abstraction**: the type signature can't express real outcomes, so callers get lied to (a boolean standing in for three states).
- **Too much abstraction**: the interface includes capabilities only one implementation has, forcing others to stub or throw — this is LSP (Paper 22) and ISP (Paper 23) violations wearing an abstraction's clothing.
- **Generalization is not abstraction** — widening a signature to `Object`/`Map` removes the compiler's ability to enforce any promise at all.
- **Don't add the abstraction before the second implementation is real** — see YAGNI, Paper 27.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
