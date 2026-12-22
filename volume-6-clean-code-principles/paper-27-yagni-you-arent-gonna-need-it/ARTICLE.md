# YAGNI — You Aren't Gonna Need It

*Every feature you build that no one uses is a liability. It has maintenance cost, test cost, documentation cost, and cognitive cost — for zero benefit. YAGNI is the principle that requires you to justify what you build right now.*

---

![Cover](diagrams/cover.png)

A checkout service was being redesigned. The team had four engineers and a technical lead. The lead opened the design doc and listed the requirements:

1. Accept a cart, validate items in stock
2. Apply discounts from the discount calculator
3. Charge the payment method
4. Create the order record
5. Send confirmation email

Straightforward. Two-week estimate.

The lead then added "future considerations" to the design:

- Multi-currency support (planned for "Q4 maybe")
- A/B test framework for discount strategies
- Plugin system for payment providers
- Event sourcing for order history
- GraphQL API alongside REST

"We should build this right so we don't have to redo it when we need these."

The estimate became three months. The plugin system took two weeks alone. The event sourcing schema needed five migrations before launch. The A/B testing framework was never configured. The GraphQL endpoint had no consumers for eleven months.

At month four, the business killed the A/B testing strategy. The framework was removed. Two weeks of work deleted.

At month six, multi-currency was scoped differently — it required a different approach than the framework had assumed. The framework was rewritten.

**That is YAGNI pressure.** Not "don't think about the future." The pressure is: **building features before you need them produces code you maintain for months, code that's often wrong when you finally need it, and code that gets deleted when requirements change.**

---

## What YAGNI Says

Ron Jeffries, one of the creators of Extreme Programming, defined it:

> *"Always implement things when you actually need them, never when you just foresee that you need them."*

The rule is binary: does the requirement exist *right now*? Build it. Does it not exist right now? Don't build it.

YAGNI is not "never plan ahead." It is "don't write code for requirements that haven't been specified."

---

## The Three YAGNI Traps

**Trap 1: Premature generalization**

```java
// Requirement: calculate 10% loyalty discount
// YAGNI violation:
interface DiscountStrategy {
    double apply(Order order, DiscountContext ctx);
}
class LoyaltyDiscount implements DiscountStrategy { ... }
class DiscountStrategyRegistry { ... }
class DiscountStrategyFactory { ... }
```

If there is currently one discount type, the interface and registry solve a problem that doesn't exist. When the second discount type arrives, the interface can be introduced then — with full knowledge of both types and how they should relate.

```java
// Correct for one discount type:
class DiscountCalculator {
    double calculate(Order order) {
        return order.loyaltyYears >= 1 ? order.total * 0.10 : 0;
    }
}
```

**Trap 2: Hook points for unknown future behavior**

```java
// "We might need to intercept orders in the future"
class OrderService {
    private final List<OrderInterceptor> preProcessInterceptors = new ArrayList<>();
    private final List<OrderInterceptor> postProcessInterceptors = new ArrayList<>();
    private final Map<String, Object> extensionPoints = new HashMap<>();

    void placeOrder(Order order) {
        preProcessInterceptors.forEach(i -> i.before(order));
        // ... actual logic ...
        postProcessInterceptors.forEach(i -> i.after(order));
    }

    void registerExtensionPoint(String key, Object handler) { ... }
}
```

No interceptors exist. No extension points are registered. The framework handles a use case that hasn't been requested. When the actual future requirement arrives, it may not fit the interceptor model at all.

**Trap 3: Flexibility parameters that never vary**

```java
class DatabaseConnectionPool {
    // These parameters were added "in case we need to tune them"
    private int minConnections = 5;
    private int maxConnections = 20;
    private int acquireTimeoutMs = 3000;
    private int idleTimeoutMs = 60000;
    private int maxLifetimeMs = 1800000;
    private boolean testOnBorrow = true;
    private boolean testOnReturn = false;
    private boolean testWhileIdle = true;
    private String validationQuery = "SELECT 1";
    private int numTestsPerEvictionRun = 3;
    private boolean logAbandoned = false;
    private boolean removeAbandoned = false;
    private int removeAbandonedTimeout = 300;
}
```

In three years of operation, the team has tuned exactly one parameter: `maxConnections`, from 20 to 50. The rest are defaults that no one understands, and changing any of them requires understanding all of them.

---

## The Principle Applied

![YAGNI — Add Abstraction When the Requirement Arrives](diagrams/site-diagram-27-1.png)

Build for the requirements that exist. Design the code to be changeable — not to already contain the changes.

```java
// Right now: one discount type
class DiscountCalculator {
    double calculate(Order order) {
        if (order.loyaltyYears >= 1)
            return order.total * 0.10;
        return 0.0;
    }
}

// When the second type arrives: introduce the interface then
interface DiscountRule {
    double apply(Order order);
}

class LoyaltyDiscountRule implements DiscountRule {
    public double apply(Order order) {
        return order.loyaltyYears >= 1 ? order.total * 0.10 : 0;
    }
}

class PromoCodeDiscountRule implements DiscountRule {
    public double apply(Order order) {
        return order.hasPromoCode ? order.total * 0.15 : 0;
    }
}
```

The interface is introduced with full knowledge of two concrete types — not one hypothetical type and one imagined future type. The design is better because the second requirement is known.

---

## YAGNI and Technical Debt

YAGNI is often confused with "don't worry about quality." They are opposites.

- **Technical debt** = shortcuts taken now that will cost more later (not enough testing, brittle coupling, no error handling)
- **YAGNI** = not building features or abstractions that aren't required now

Good code pays down technical debt (test coverage, clear naming, appropriate abstractions) while respecting YAGNI (not adding features or generalization beyond current requirements).

You can write excellent, clean, well-tested code that fully satisfies YAGNI. The questions are separate:
- Is the code quality high? (Not YAGNI)
- Does the code contain only what's required? (YAGNI)

---

## YAGNI and the Design Patterns in This Series

Several patterns from the design pattern volumes are often applied YAGNI-violating:

- **Factory Pattern (Paper 12)** — built before creation actually varies. One concrete type, one implementation, one factory that just calls `new`.
- **Observer Pattern (Paper 16)** — built for "future event consumers" when zero consumers exist.
- **Strategy Pattern (Paper 04)** — three interfaces for one algorithm, in case more algorithms appear.

YAGNI does not say "never use these patterns." It says: use them when the pressure exists.

**Paper 13 (When Patterns Become Anti-Patterns)** covers exactly this: patterns applied before the pressure arrives become complexity that fights the current codebase.

---

## The Exception: Known Requirements

YAGNI does not apply when requirements are known and near-term.

If the product roadmap has "multi-currency support in Q2" with a product spec, building the currency abstraction now — when you're designing the pricing system — is correct. The requirement exists. YAGNI is satisfied.

What YAGNI prohibits is building multi-currency support for a "maybe Q4" note in a Slack message from nine months ago that has not been re-confirmed.

**The test:** Does a current, confirmed, prioritized requirement ask for this feature? Yes → build it. No → don't.

---

## The Cost of Things Never Used

Code that exists but is never used:

- Must be maintained when surrounding code changes
- Must be tested (or creates a testing gap)
- Must be documented
- Must be understood by engineers reading the codebase
- Adds latency when included in deployments
- Adds cognitive overhead in code reviews

None of these costs produce value if the feature is never used.

Unused code is not neutral. It is a liability. YAGNI exists to prevent liabilities from accumulating.

---

## Interview: YAGNI in Action

**Question:** How do you balance building for the future vs. over-engineering?

**Weak answer:** "I try not to over-engineer and keep things simple."

**Strong answer:**
*"I use the YAGNI test: does a confirmed, current requirement ask for this? If yes, I build it. If no, I don't. The key insight is that code built for imagined future requirements is almost always wrong — the actual requirement, when it arrives, is shaped differently than the assumption. I've seen plugin systems built for extensibility that couldn't accommodate the actual extension when it arrived, because the assumption was wrong. Code that doesn't exist has no maintenance cost, no test burden, no cognitive overhead. When the actual requirement materializes, I can build the right thing for the actual use case — not the hypothetical one. There is one intentional exception to the strict YAGNI test: infrastructure abstraction boundaries — database abstraction, message queue abstraction — where the cost of the interface is low (one interface, injected via DIP) but the cost of retrofitting later is extremely high. For those specific cases, the abstraction is not speculative — it is risk management. That exception is deliberate and bounded. Everything else: build it when the requirement exists."*

---

## Key Takeaways

- **YAGNI signal:** Code exists that no current, confirmed requirement asks for.
- **Unused code is a liability**, not an investment.
- **When the requirement arrives**, build the right thing for the actual use case.
- **YAGNI ≠ low quality.** Clean, tested, simple code can fully satisfy YAGNI.
- **Exception:** Low-cost abstractions for high-cost retrofits (infrastructure swaps) are legitimate.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
