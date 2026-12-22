# Dependency Inversion Principle

*Dependency Inversion is the principle that makes testing possible, plugins feasible, and infrastructure swappable. Almost every engineer uses it daily without knowing the name. This paper shows you what breaks without it — and why "inversion" is the right word.*

---

![Cover](diagrams/cover.png)

An order service had a single database: MySQL. Business logic, persistence logic, and email delivery were all wired together in one class. The code was readable. The feature worked.

Then the team needed to run tests.

Every test that touched `OrderService` required:
- A running MySQL instance
- Test data seeded and cleaned after each test
- Unique IDs to avoid test isolation failures
- 3-4 seconds per test for database round-trips

The test suite grew to 400 tests. Runtime: 22 minutes. Engineers stopped running it locally. It ran in CI only. Feedback loop: commit → 22-minute wait → discover the test you broke.

The root cause: **`OrderService` directly instantiated `MySQLOrderRepository`**. The business logic was coupled to the infrastructure. You could not test one without the other.

That is the DIP pressure. Not "databases are bad" or "MySQL is slow." The pressure is: **high-level business logic is directly dependent on low-level infrastructure, and that dependency makes the business logic untestable, unswappable, and fragile.**

---

## Start Simple — As Always

```java
class OrderService {
    void placeOrder(Order order) {
        order.validate();
        double fee = order.calculateTotal();
        // save to DB
        new MySQLOrderRepository().save(order);
        // notify
        new SmtpEmailService().sendConfirmation(order);
    }
}
```

Works perfectly. One class, clear flow. No tests yet.

**Leave it alone** — until you need to test it, swap infrastructure, or reuse the business logic in a different context.

The pressure hasn't arrived.

---

## The Pressure: High-Level Depending on Low-Level

Three months later. The team grows. Tests are required. The service has evolved:

```java
class OrderService {
    void placeOrder(Order order) {
        order.validate();

        // Business rules: premium customers skip fraud check
        if (!order.getCustomer().isPremium()) {
            FraudCheckResult result = new StripeClient().fraudCheck(order);
            if (result.isRisky()) throw new FraudDetectedException(order.getId());
        }

        MySQLOrderRepository repo = new MySQLOrderRepository(
            "jdbc:mysql://prod-db:3306/orders", "user", "pass"
        );
        repo.save(order);

        SmtpEmailService email = new SmtpEmailService("smtp.company.com", 587);
        email.sendConfirmation(order.getCustomer().getEmail(), order);
    }
}
```

To test `placeOrder()`:
- Need a real MySQL instance at prod-db:3306
- Need a live SMTP server
- Need Stripe credentials
- Network calls in every test run
- No way to test "fraud detected" path without triggering real Stripe

The business logic (validate, fraud check premium bypass, save, notify) is correct and testable in isolation. But it can't be isolated because it directly depends on the concrete infrastructure classes.

**High-level policy depends on low-level details.** When `SmtpEmailService` changes to `SesEmailService`, `OrderService` changes. When MySQL moves to PostgreSQL, `OrderService` changes. The business logic is coupled to infrastructure choices it should know nothing about.

---

## The Principle Applied

![DIP — Inverting the Dependency Direction](diagrams/diagram-24-1.png)

Introduce abstractions. Both high-level and low-level modules depend on them:

```java
// Abstractions — neither high-level nor low-level
interface OrderRepository {
    void save(Order order);
}

interface EmailService {
    void sendConfirmation(String email, Order order);
}

@FunctionalInterface  // single-method interface — enables lambda assignment in tests
interface FraudDetectionService {
    boolean isFraudulent(Order order);
}

// High-level module depends on abstractions, not concretions
class OrderService {
    private final OrderRepository repository;
    private final EmailService emailService;
    private final FraudDetectionService fraudDetection;

    OrderService(OrderRepository repo, EmailService email, FraudDetectionService fraud) {
        this.repository = repo;
        this.emailService = email;
        this.fraudDetection = fraud;
    }

    void placeOrder(Order order) {
        if (order.getTotal() <= 0)
            throw new IllegalArgumentException("Order total must be positive");

        if (fraudDetection.isFraudulent(order))
            throw new IllegalStateException("Order flagged as fraudulent: " + order.getId());

        repository.save(order);
        emailService.sendConfirmation(order.getCustomerEmail(), order);
    }
}

// Low-level modules depend on the same abstractions
class MySQLOrderRepository implements OrderRepository {
    public void save(Order order) { /* JDBC */ }
}

class SesEmailService implements EmailService {
    public void sendConfirmation(String email, Order order) { /* AWS SES */ }
}

class StripeFraudDetection implements FraudDetectionService {
    public boolean isFraudulent(Order order) { /* Stripe API */ return false; }
}
```

Now testing `OrderService`:

```java
class OrderServiceTest {
    @Test
    void fraudCheckBlocksRiskyOrder() {
        // In-memory stubs — no database, no network
        OrderRepository mockRepo = new InMemoryOrderRepository();
        EmailService mockEmail = new NoOpEmailService();
        FraudDetectionService mockFraud = order -> true;  // lambda — always flags as fraudulent

        OrderService service = new OrderService(mockRepo, mockEmail, mockFraud);

        assertThrows(IllegalStateException.class,
            () -> service.placeOrder(new Order("ORD-1", 100.0, "user@example.com", false)));
    }
}
```

Test runs in 12 milliseconds. No database. No SMTP. No Stripe. Pure business logic verification.

---

## Why "Inversion"?

The name is precise. Before DIP:

```
OrderService  →  MySQLOrderRepository  (high-level depends on low-level)
OrderService  →  SmtpEmailService
OrderService  →  StripeClient
```

After DIP:

```
OrderService  →  OrderRepository  ←  MySQLOrderRepository
OrderService  →  EmailService     ←  SesEmailService
OrderService  →  FraudDetection   ←  StripeClient
```

The dependency arrows between `OrderService` and the concrete implementations are **inverted**. `MySQLOrderRepository` now depends on `OrderRepository` (it must implement the contract). The business logic depends on nothing concrete.

The control hasn't moved. The dependency direction has reversed.

---

## DIP and Dependency Injection

Dependency Injection (DI) is the mechanism that makes DIP practical at scale.

Without DI, you still construct the concrete implementations somewhere:

```java
// Manual wiring — correct but tedious at scale
OrderService service = new OrderService(
    new MySQLOrderRepository(dataSource),
    new SesEmailService(sesClient),
    new StripeFraudDetection(stripeKey)
);
```

With a DI container (Spring, Guice, CDI):

```java
@Service
class OrderService {
    private final OrderRepository repository;
    private final EmailService emailService;
    private final FraudDetectionService fraudDetection;

    @Autowired
    OrderService(OrderRepository repo, EmailService email, FraudDetectionService fraud) {
        this.repository = repo;
        this.emailService = email;
        this.fraudDetection = fraud;
    }
}

@Repository
class MySQLOrderRepository implements OrderRepository { ... }
```

The container builds the object graph. `OrderService` never references any concrete class. Switching from MySQL to PostgreSQL is a one-line change in configuration.

**DIP is the principle. DI is the tool that applies it.**

---

## DIP, Factory Pattern, and Proxy Pattern

DIP is the foundation that makes several patterns from this series necessary:

- **Factory Pattern (Paper 12):** When creation of the concrete implementation varies by context, a factory provides the right concrete instance to the caller without the caller naming the concrete type.
- **Proxy Pattern (Paper 18):** A proxy implements the same interface as the real service. The caller depends on the interface. The proxy can add caching, logging, or rate limiting transparently.
- **Adapter Pattern (Paper 19):** An adapter wraps a concrete external library to implement the interface your code depends on. The business logic never knows the external library exists.

In each case, the abstraction boundary created by DIP is what makes the pattern possible. The pattern lives in the space between the interface and the concrete implementation.

---

## When NOT to Apply DIP

- **Simple scripts and utilities** — a 40-line data migration script that runs once has no testing requirement and no infrastructure swap. Direct instantiation is correct.
- **Configuration classes** — a `DatabaseConfig` that creates a connection pool is legitimately concrete. It exists to wire infrastructure. DIP doesn't apply to it.
- **Leaf nodes in the dependency graph** — `LocalDate.now()`, `UUID.randomUUID()` — these don't need abstraction unless you need deterministic testing for time/ID.
- **Tiny services** — a microservice with one endpoint and one database table. The business logic is trivial. Abstraction adds more complexity than it removes.

**The rule:** Apply DIP when you need to test business logic independently of infrastructure, or when infrastructure needs to be swappable without touching business logic. Not as a default for all code.

---

## Interview: DIP in Practice

**Question:** What is Dependency Inversion and how have you used it?

**Weak answer:** "Depend on abstractions, not concretions. Use interfaces everywhere."

**Strong answer:**
*"DIP says high-level business logic should not depend on low-level infrastructure. In practice, I've used it most critically for testability. A payment service that directly instantiates a Stripe client can't be tested without Stripe credentials and network access. When I extract a `PaymentGateway` interface and inject the `StripePaymentGateway` concrete class, the payment service becomes testable in milliseconds with a stub. The word 'inversion' is key — the infrastructure class now depends on the interface the business logic owns, not the other way. This means infrastructure can change (Stripe to Braintree) without the business logic knowing. DI frameworks like Spring apply DIP at scale, but you can do it manually with constructor injection in any codebase."*

---

## Key Takeaways

- **DIP signal:** Business logic classes contain `new ConcreteInfrastructure()` or `new ExternalService()` calls.
- **The inversion:** Infrastructure depends on the interface your business logic defines.
- **Primary benefit:** Business logic is testable independently of infrastructure.
- **DI frameworks** apply DIP at scale. DIP is the principle; DI is the tool.
- **Don't over-apply:** Simple scripts, utilities, and wiring classes don't need abstraction layers.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
