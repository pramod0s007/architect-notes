# DRY — Don't Repeat Yourself

*DRY is the most misapplied principle in software engineering. Engineers use it to justify premature abstractions, wrong extractions, and accidental coupling. This paper shows you what the principle actually means — and the pressure that makes it necessary.*

---

![Cover](diagrams/cover.png)

A discount calculation bug was discovered in production. A customer who qualified for both a loyalty discount and a promotional discount received neither — they cancelled each other out.

The engineer investigating found the discount calculation logic in seven different places:

- `CartService.applyDiscounts()`
- `OrderSummaryController.calculateTotal()`
- `InvoiceGenerator.computeDiscountedPrice()`
- `RefundService.calculateRefundAmount()`
- `PriceQuoteService.generateQuote()`
- `ReportingService.computeRevenue()`
- `AnalyticsService.trackDiscountedSales()`

Each had been written by a different engineer at a different time. Five of the seven were identical. Two had subtle variations.

The fix required touching six files. The business rule — "loyalty and promotional discounts stack additively, not multiplicatively" — was encoded in none of them as a named concept. It existed only as arithmetic scattered across the codebase.

**That is DRY pressure.** Not "I see duplicated code." The pressure is: **a single business rule exists in multiple places, so changing it requires finding and updating all of them — and missing one causes production defects.**

---

## The Actual Definition

Andy Hunt and Dave Thomas in *The Pragmatic Programmer* (1999):

> *"Every piece of knowledge must have a single, authoritative, unambiguous representation within a system."*

The key word is **knowledge**. Not code. Not text. Not lines.

DRY is about knowledge representation — **a business rule, a policy, a formula, a decision** having one canonical home.

This is why copy-pasting a loop is not a DRY violation, but duplicating a discount formula is.

---

## Start Simple — DRY Does Not Mean "Extract Everything"

```java
class CartService {
    double applyLoyaltyDiscount(double price, int loyaltyYears) {
        return price * (1 - loyaltyYears * 0.01);
    }
}

class OrderController {
    double applyLoyaltyDiscount(double price, int loyaltyYears) {
        return price * (1 - loyaltyYears * 0.01);
    }
}
```

Two methods. Same formula. Is this a DRY violation?

**It depends.** Ask: does this formula represent a shared piece of knowledge?

If both are independently derived from their domain contexts and there is no business rule that "loyalty discount = 1% per year" — they happen to be the same calculation but for unrelated reasons — then they are not the same knowledge. Extracting them would create **accidental coupling**: a future change to cart pricing would silently affect order pricing.

If "loyalty discount = 1% per year" is a named business rule that both use — then yes, it is a DRY violation. One change point should govern both.

**Ask the question:** if this logic changes, should all copies change? If yes — one source of truth. If no — keep them separate.

---

## The Pressure: A Business Rule in Multiple Places

Six months in, the discount formula becomes business-critical:

```java
// CartService
double computeDiscount(Order order) {
    double discount = 0;
    if (order.getCustomer().getLoyaltyYears() >= 1)
        discount += order.getTotal() * 0.01 * order.getCustomer().getLoyaltyYears();
    if (order.hasPromoCode())
        discount += order.getTotal() * 0.10;
    return Math.min(discount, order.getTotal() * 0.30); // cap at 30%
}

// InvoiceGenerator — copied 3 months later
double computeDiscount(Order order) {
    double discount = 0;
    if (order.getCustomer().getLoyaltyYears() >= 1)
        discount += order.getTotal() * 0.01 * order.getCustomer().getLoyaltyYears();
    if (order.hasPromoCode())
        discount += order.getTotal() * 0.10;
    return Math.min(discount, order.getTotal() * 0.30); // cap at 30%
}

// RefundService — copied 5 months later, cap changed to 25% by mistake
double computeDiscount(Order order) {
    double discount = 0;
    if (order.getCustomer().getLoyaltyYears() >= 1)
        discount += order.getTotal() * 0.01 * order.getCustomer().getLoyaltyYears();
    if (order.hasPromoCode())
        discount += order.getTotal() * 0.10;
    return Math.min(discount, order.getTotal() * 0.25); // BUG: should be 0.30
}
```

Business decides: "Add a new 'first-time buyer' discount of 15%."

Update required in 6 places. The engineer updates 5. The reporting service still uses the old formula. Reports are wrong for three months before anyone notices.

This is the cost: **the business rule is not owned anywhere, so it is honored inconsistently everywhere.**

---

## The Principle Applied

![DRY — Single Source of Truth: four places vs one DiscountCalculator](diagrams/diagram-25-1.png)

Name the rule. Give it one owner.

```java
class DiscountCalculator {

    public static final double LOYALTY_RATE = 0.01;
    public static final double PROMO_RATE   = 0.10;
    public static final double MAX_RATE     = 0.30;

    public double calculate(double total, int loyaltyYears, boolean hasPromoCode) {
        double rate = 0;

        if (loyaltyYears >= 1)
            rate += LOYALTY_RATE * loyaltyYears;

        if (hasPromoCode)
            rate += PROMO_RATE;

        if (rate > MAX_RATE)
            rate = MAX_RATE;

        return total - (total * rate);
    }
}
```

Now `CartService`, `InvoiceGenerator`, `RefundService`, `ReportingService`, `AnalyticsService` all inject and call `DiscountCalculator`. The business rule has one canonical home.

When the cap changes from 30% to 35%: one line change. One test update. Correct everywhere simultaneously.

---

## The Wrong DRY: Accidental Coupling

The most damaging DRY misapplication is extracting code that looks the same but represents different knowledge.

```java
// Order validation
boolean isValidEmail(String email) {
    return email.contains("@") && email.length() > 5;
}

// Newsletter subscription validation
boolean isValidEmail(String email) {
    return email.contains("@") && email.length() > 5;
}
```

An engineer sees duplication and extracts to `EmailValidator.isValid()`.

Three months later, the newsletter team needs stricter validation (MX record check, disposable email detection). The order validation team cannot afford the latency. They need to diverge.

But now they're coupled. Changing `EmailValidator` for newsletter breaks order processing.

**These were not the same knowledge.** They happened to use the same check. The extraction created false unity between two independent concerns.

DRY: "Do not repeat yourself." The emphasis is *yourself* — your own knowledge about the same thing. Not "do not repeat bytes of code."

---

## DRY at Multiple Levels

| Level | DRY Violation | Fix |
|-------|--------------|-----|
| Constants | Magic numbers repeated | Named constant, one definition |
| Formulas | Business calculation in multiple classes | Single calculator class |
| Validation | Same rule validated in multiple layers | Shared validator, called from each layer |
| SQL | Same query in multiple repositories | Named query method or view |
| Config | Same URL/key in multiple config files | Single source, referenced elsewhere |
| Documentation | Same business rule described differently in API docs, code comments, and README | Single canonical description — in the code if it's a rule, in docs if it's context |

The level changes. The pressure is always the same: one piece of knowledge living in multiple places.

---

## DRY vs WET vs AHA

- **WET** — "Write Everything Twice" or "We Enjoy Typing." Every copy is independent. Changes must be applied everywhere manually. The discount bug scenario.
- **DRY** — one source of truth for each piece of knowledge.
- **AHA** — "Avoid Hasty Abstractions." Kent Dodds' reminder that premature DRY (extracting before the knowledge is stable) is worse than WET.

The sequence:
1. Write it once (no pattern yet)
2. Write it again — it's fine, might be coincidence
3. Write it a third time, feel the pain — now extract

This is the "Rule of Three" — a heuristic attributed to Don Roberts and documented by Martin Fowler in *Refactoring* (1999). Three occurrences of the same knowledge is the threshold where extraction cost is clearly justified.

---

## Relationship to Other Principles

- **SRP (Paper 20):** The discount calculator has one responsibility — computing discounts. SRP and DRY produce the same result from different angles.
- **Strategy Pattern (Paper 04):** When a DRY extraction needs to vary across contexts, Strategy Pattern provides the variation point without breaking the single source of truth.
- **Specification Pattern (Paper 09):** Business rules extracted by DRY become composable specifications. Each rule has one home; they compose into complex policies.

---

## When to Ignore "Duplication"

- **Test code** — test setup code often looks repetitive. Each test should be independent and readable in isolation. Aggressive test abstraction makes tests harder to understand.
- **Different domains** — authentication validation and search input validation may use similar code but evolve independently.
- **Config files** — some repetition in YAML/JSON config is acceptable for clarity. DRY applies to logic, not always to configuration.
- **Generated code** — duplication in generated code is not a DRY violation because the generator is the single source.

---

## Interview: DRY at Depth

**Question:** What is DRY and can you give an example of over-applying it?

**Weak answer:** "Don't repeat yourself. Extract duplicate code into shared functions."

**Strong answer:**
*"DRY is about knowledge — a business rule, a policy, a formula — having one canonical representation. The pressure is: when the rule changes, how many places do you need to update? If the answer is more than one, and those places are supposed to reflect the same rule, you have a DRY violation. The over-application I've seen most: extracting two methods that happen to contain the same code but represent different domain rules. They looked identical. We extracted them into a shared validator. Six months later the rules diverged, and changing the shared validator broke unrelated features. The insight is: ask 'do these represent the same knowledge?' not 'do these look the same?'"*

---

## Key Takeaways

- **DRY = one source of truth for each piece of knowledge.** Not "no repeated code."
- **The signal:** changing a business rule requires finding and updating multiple files.
- **Wrong DRY** couples independent concerns that happen to look alike.
- **Rule of Three:** the third occurrence is the right time to extract, not the first.
- Ask: "if this logic changes, should all copies change?" Yes → extract. No → leave separate.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
