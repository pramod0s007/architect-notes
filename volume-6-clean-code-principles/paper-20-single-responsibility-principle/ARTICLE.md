# Single Responsibility Principle

*Most engineers know SRP as "a class should have one reason to change." That definition is useless in a code review. This paper gives you the signal that makes it actionable.*

---

![Cover](diagrams/cover.png)

In Q2 of last year, our team inherited a payment service codebase from a team that had been acquired. The class we received was called `OrderProcessor`. It was 620 lines long. It validated order data, applied discount rules, charged the payment gateway, sent confirmation emails, updated inventory, and wrote an audit log entry.

Everything in one class.

It worked perfectly. Thousands of orders per day. No production incidents.

When the business decided to switch email providers, the engineer who made the change accidentally introduced a bug in the payment gateway call. The email and payment code were interleaved across three private methods. The test suite covered the whole flow, not the individual concerns.

The fix took 20 minutes. The investigation took 4 hours.

That is the SRP pressure. Not "the class does too much." The pressure is: **unrelated reasons to change are sharing the same code surface.**

---

## Start Simple — As Always

```java
class OrderProcessor {
    void processOrder(Order order) {
        // validate
        if (order.getItems().isEmpty()) throw new IllegalArgumentException("No items");
        if (order.getCustomer() == null) throw new IllegalArgumentException("No customer");

        // charge
        paymentGateway.charge(order.getCustomer().getPaymentMethod(), order.getTotal());

        // notify
        emailService.send(order.getCustomer().getEmail(), "Order confirmed: " + order.getId());

        // persist
        orderRepository.save(order);
    }
}
```

This is fine. Four concerns in 10 lines. Readable. Testable as a unit.

**Do not touch it.**

The class has one reason to change today: the order processing flow changed. All four steps change together because the business rule changes: "when an order is processed, do these four things."

This is the correct starting point.

---

## The Pressure Builds

Six months in. The business grows. Now:

- Payment can use Stripe, Braintree, or PayPal based on region
- Email confirmation includes dynamic content (order summary, estimated delivery, product images)
- Validation rules differ for digital vs physical products
- Audit logging is now a compliance requirement that Legal reviews quarterly
- Inventory update must be idempotent and retried on failure

The class grows to accommodate all of this. Each concern pulls in its own dependencies:

```java
class OrderProcessor {
    private final StripeClient stripeClient;
    private final BraintreeClient braintreeClient;
    private final PayPalClient payPalClient;
    private final EmailTemplateEngine templateEngine;
    private final HtmlRenderer htmlRenderer;
    private final ImageResizer imageResizer;
    private final ProductValidator productValidator;
    private final DigitalProductValidator digitalValidator;
    private final AuditLogger auditLogger;
    private final ComplianceFormatter complianceFormatter;
    private final InventoryService inventoryService;
    private final RetryPolicy retryPolicy;

    void processOrder(Order order) {
        validateOrder(order);         // 80 lines, 3 validators
        chargePayment(order);         // 90 lines, 3 payment clients
        sendConfirmation(order);      // 120 lines, template + render + resize
        updateInventory(order);       // 60 lines, idempotency + retry
        writeAuditLog(order);         // 70 lines, compliance format
    }

    // 420 more lines...
}
```

Now count the reasons this class changes:

1. Payment provider added or removed
2. Email template redesigned
3. New product type requires different validation
4. Legal changes the audit format
5. Inventory retry policy adjusted

**Five unrelated teams now own pieces of this one class.** A change by the compliance team breaks the payment team's tests. A refactor of email rendering requires re-testing payment charging.

This is the SRP signal: **when a class has multiple stakeholder teams, it has multiple reasons to change.**

---

## The Principle Applied

![SRP — One Class, Five Owners: violation vs fixed](diagrams/diagram-20-1.png)

Split by reason to change — not by method count, not by line count:

```java
class OrderValidator {
    void validate(Order order) {
        if (order.getItems().isEmpty()) throw new IllegalArgumentException("No items");
        if (order.getCustomer() == null) throw new IllegalArgumentException("No customer");
        getValidator(order.getType()).validate(order);
    }
    private OrderTypeValidator getValidator(OrderType type) { ... }
}

class PaymentProcessor {
    void charge(Order order) {
        PaymentClient client = clientSelector.select(order.getCustomer().getRegion());
        client.charge(order.getCustomer().getPaymentMethod(), order.getTotal());
    }
}

class OrderConfirmationService {
    void sendConfirmation(Order order) {
        String html = templateEngine.render("order-confirmation", order);
        emailService.send(order.getCustomer().getEmail(), html);
    }
}

class InventoryUpdater {
    void updateInventory(Order order) {
        retryPolicy.execute(() -> inventoryService.update(order.getItems()));
    }
}

class OrderAuditLogger {
    void log(Order order, OrderEvent event) {
        AuditEntry entry = complianceFormatter.format(order, event);
        auditRepository.save(entry);
    }
}

class OrderProcessor {
    void processOrder(Order order) {
        validator.validate(order);
        paymentProcessor.charge(order);
        confirmationService.sendConfirmation(order);
        inventoryUpdater.updateInventory(order);
        auditLogger.log(order, OrderEvent.PROCESSED);
    }
}
```

Now Legal can change `OrderAuditLogger` without a single line touching `PaymentProcessor`. The email team owns `OrderConfirmationService` entirely. Payment routing changes are isolated in `PaymentProcessor`.

Each class has one reason to change, owned by one stakeholder.

---

## What "One Reason to Change" Actually Means

Robert Martin's actor-based definition (Clean Architecture, 2017): *"A module should be responsible to one, and only one, actor."*

"Actor" means stakeholder — a person or team that can request a change.

The signal is not method count. It is not file length. It is: **who can demand this code change?**

| Class | Actor |
|-------|-------|
| `OrderValidator` | Product team (business rules) |
| `PaymentProcessor` | Payments team |
| `OrderConfirmationService` | Marketing team (copy, template) |
| `InventoryUpdater` | Operations team |
| `OrderAuditLogger` | Legal/Compliance team |

If five teams can independently demand a change to the same class, the class has five reasons to change. SRP is violated.

---

## The Common Misreading

Most engineers apply SRP too aggressively, too early.

They read "single responsibility" and split at the first sign of complexity:

```java
// Wrong: splitting before the pressure exists
class OrderItemValidator { ... }
class OrderCustomerValidator { ... }
class OrderTotalValidator { ... }
```

These three validators have the same actor: the product team. When business rules change, all three change together. This is not three responsibilities — it is one responsibility split into three classes for no reason.

The split creates navigation overhead without reducing change coupling.

**The rule:** Split when two pieces of code have different actors. Not before.

---

## SRP at Every Scale

SRP applies at three levels:

**Method level:** A method that validates input AND transforms output AND writes to a log has three reasons to change. Extract the three concerns.

**Class level:** The `OrderProcessor` example above. Multiple stakeholder teams = multiple reasons.

**Module/service level:** A microservice that handles both user authentication AND product catalog AND inventory reporting will require coordinated deployment across three teams for unrelated changes. Split the service.

The pressure is the same at every scale: **unrelated actors causing coordinated change**.

---

## Relationship to Design Patterns

SRP is the pressure that makes several patterns in this series necessary:

- **Strategy Pattern (Paper 04)** — behavior that varies independently across contexts. Multiple actors for multiple algorithms → extract each algorithm.
- **Command Pattern (Paper 06)** — operations that need audit, undo, or queuing. Audit concern splits from execution concern.
- **Specification Pattern (Paper 09)** — business rules that grow independently. Rule changes owned by business, not engineers.
- **Factory Pattern (Paper 12)** — creation logic that varies by actor (ops team changes deployment, not business team).

SRP is not a standalone principle. It is the lens that identifies where the other patterns are needed.

---

## When NOT to Split

- **Same actor, different methods** — `UserService.createUser()` and `UserService.updateUser()` have the same owner (user management team). No split needed.
- **Premature split before actors are clear** — a new service where team ownership isn't defined yet. Add complexity only after the actors emerge.
- **Utility classes with no actor** — `StringUtils`, `DateUtils`. These are not subject to actor-driven change. SRP doesn't apply.
- **Very small systems** — a 3-person startup where everyone owns everything. Organizational pressure doesn't exist yet.

---

## Interview: What SRP Actually Tests

**Question:** How do you decide when to split a class?

**Weak answer:** "When it gets too long." (Line count is not a principle.)

**Strong answer:**
*"I ask who can request a change to this code independently of others. If two different stakeholder teams can each ask for a change that doesn't affect the other's concern, the class has multiple responsibilities and should be split. The split isolates each stakeholder's change surface. I don't split based on line count — a 500-line class owned by one team can be fine. A 50-line class owned by three teams needs to be split."*

**Follow-up:** "Isn't SRP about methods, not teams?"

**Answer:** *"SRP is about 'reasons to change,' which Robert Martin explicitly defines as actors — stakeholders who can demand a change. Teams are the practical proxy for actors in most organizations. A class that three teams touch requires coordinated deployment for unrelated changes. That coordination cost is what SRP exists to eliminate."*

---

## Key Takeaways

- **SRP signal:** Multiple teams can independently request changes to the same class.
- **Split when actors diverge** — not when the class gets long.
- **SRP at every scale:** method, class, service — same pressure, same solution.
- **Premature split defeats SRP's purpose** — one actor's concern split across three classes creates unnecessary coupling without reducing change risk.
- The goal is **isolated change surfaces**, not small files.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
