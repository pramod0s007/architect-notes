# Open/Closed Principle

*"Open for extension, closed for modification" sounds like a contradiction. It isn't. This paper shows you the pressure that makes it necessary — and the exact moment you cross the line.*

---

![Cover](diagrams/cover.png)

A payments team I worked with maintained a fee calculation service. It handled three payment methods: credit card, bank transfer, and PayPal. The code was a clean switch statement — twenty lines, well-tested, zero production issues.

Then the company announced expansion into seven new markets, each with local payment providers: Pix in Brazil, UPI in India, Alipay in China, iDEAL in the Netherlands.

The engineer assigned to the expansion opened the fee calculator and froze.

Every new payment method required modifying the same switch statement. Every modification required retesting all existing methods. Every test run took 18 minutes. The compliance team required sign-off on fee calculation changes because errors caused direct financial loss.

For each of seven new payment methods, the team needed to:
1. Modify the core class
2. Retest all existing methods
3. Get compliance sign-off
4. Coordinate deployment

**Seven modifications to a class that was already working correctly.** That is the OCP pressure. Not "switch statements are bad." The pressure is: **working code is being put at risk by extensions.**

---

## Start Simple — As Always

```java
class FeeCalculator {
    double calculate(String paymentMethod, double amount) {
        switch (paymentMethod) {
            case "CREDIT_CARD":   return amount * 0.029 + 0.30;
            case "BANK_TRANSFER": return amount * 0.005;
            case "PAYPAL":        return amount * 0.034 + 0.30;
            default: throw new IllegalArgumentException(paymentMethod);
        }
    }
}
```

Three payment methods. Works perfectly. No abstraction needed.

**Leave it alone.**

The switch is the right structure here. The fee logic for each method is trivial — one formula per case. No shared state. No complex interaction.

The pressure hasn't arrived yet.

---

## The Pressure: Extensions Breaking Existing Behavior

Eight months later, same class, four new payment methods added:

```java
class FeeCalculator {
    double calculate(String paymentMethod, double amount) {
        switch (paymentMethod) {
            case "CREDIT_CARD":   return amount * 0.029 + 0.30;
            case "BANK_TRANSFER": return amount * 0.005;
            case "PAYPAL":        return amount * 0.034 + 0.30;
            case "PIX":           return amount * 0.0099;
            case "UPI":           return amount > 1000 ? amount * 0.009 : 0.0;
            case "ALIPAY":        return amount * 0.006 + 0.15;
            case "IDEAL":         return amount < 5000 ? amount * 0.008 + 0.25 : amount * 0.006;
            default: throw new IllegalArgumentException(paymentMethod);
        }
    }
}
```

Now the UPI case has a conditional. iDEAL has a tiered rate. Two more providers are coming next quarter: Klarna (installment-based fees) and SEPA (capped at 5 EUR).

Every new payment method:
- Modifies a class that is working correctly
- Requires re-running the full test suite
- Requires compliance re-review of fee calculation logic

**The existing cases (credit card, PayPal, bank transfer) are at risk every time a new method is added.** A typo in the iDEAL case can corrupt a credit card fee if the switch fall-through logic is wrong. In Java, it won't — but the test infrastructure treats the whole switch as one unit of change.

This is the line. Adding new behavior should not put existing behavior at risk.

---

## The Principle Applied

![OCP — Closed for Modification, Open for Extension](diagrams/diagram-21-1.png)

Each payment method becomes its own class. The switch becomes a registry:

```java
interface FeeStrategy {
    double calculate(double amount);
}

class CreditCardFee implements FeeStrategy {
    public double calculate(double amount) { return amount * 0.029 + 0.30; }
}

class BankTransferFee implements FeeStrategy {
    public double calculate(double amount) { return amount * 0.005; }
}

class PayPalFee implements FeeStrategy {
    public double calculate(double amount) { return amount * 0.034 + 0.30; }
}

class PixFee implements FeeStrategy {
    public double calculate(double amount) { return amount * 0.0099; }
}

class UpiFee implements FeeStrategy {
    public double calculate(double amount) {
        return amount > 1000 ? amount * 0.009 : 0.0;
    }
}

class IdealFee implements FeeStrategy {
    public double calculate(double amount) {
        return amount < 5000 ? amount * 0.008 + 0.25 : amount * 0.006;
    }
}

class FeeCalculator {
    private final Map<String, FeeStrategy> strategies;

    public FeeCalculator(Map<String, FeeStrategy> strategies) {
        this.strategies = strategies;
    }

    public double calculate(String paymentMethod, double amount) {
        FeeStrategy strategy = strategies.get(paymentMethod);
        if (strategy == null) throw new IllegalArgumentException(paymentMethod);
        return strategy.calculate(amount);
    }
}
```

Adding Klarna next quarter:

```java
class KlarnaFee implements FeeStrategy {
    public double calculate(double amount) {
        // installment-based: 3% + fixed 0.30 per transaction
        return amount * 0.030 + 0.30;
    }
}
```

Register it. Done.

`CreditCardFee` is untouched. Its tests are unchanged. Compliance reviews only `KlarnaFee`. The risk surface is exactly the new code, nothing more.

---

## What "Open for Extension, Closed for Modification" Means

The principle is about **risk management**, not architecture aesthetics.

- **Open for extension** = new behavior can be added without touching existing code
- **Closed for modification** = existing, working code is not put at risk by extensions

The mechanism is always the same: **introduce an abstraction boundary that separates the stable from the variable**.

| Before OCP | After OCP |
|------------|-----------|
| Add method → modify switch | Add method → add new class |
| Test everything | Test new class only |
| Compliance reviews all | Compliance reviews new class |
| Deploy full service | Deploy new class |

The abstraction is not the goal. Risk isolation is the goal.

---

## OCP and Strategy Pattern

If you read Paper 04 (Strategy Pattern), this will look familiar.

It should. **Strategy Pattern is the implementation of OCP for behavior variation.**

The pressure described in Paper 04 — behavior varying faster than the caller can absorb it — is exactly the OCP pressure. The solution is the same: an interface that separates the stable caller from the variable implementations.

OCP is the *why*. Strategy Pattern is the *how*.

When someone asks "why did you use Strategy here?", the answer grounded in principles is: "Because fee calculation varies across payment methods, and each variation change should be isolated. OCP demanded the abstraction."

---

## Other Mechanisms for OCP

The interface + class approach is the most common, but not the only one.

**Configuration-driven behavior:**
```java
// Add behavior by adding config, not code
Map<String, Double> feeRates = configService.load("fee-rates.yaml");
```

**Plugin / SPI pattern:**
```java
// Add behavior by deploying a new JAR, not modifying the core
ServiceLoader<FeeStrategy> loader = ServiceLoader.load(FeeStrategy.class);
```

**Decorator Pattern (Paper 17):**
```java
// Extend behavior by wrapping, not modifying
FeeStrategy withLogging = new LoggingFeeStrategy(creditCardFee);
FeeStrategy withCaching = new CachingFeeStrategy(withLogging);
```

Each mechanism makes the core closed to modification while remaining open to extension. The choice depends on how the extension arrives: at compile time (interface), at deploy time (plugin), or at runtime (config).

---

## When NOT to Apply OCP

- **Stable domains** — if your payment methods haven't changed in three years and won't change, the switch statement is correct. Don't abstract what doesn't vary.
- **Single extension ever** — if the system will go from one payment method to two and stop there, the interface adds indirection without value.
- **Premature abstraction** — adding an interface before you know what varies. This produces abstract factories for things that never actually vary. (Paper 13 covers this exact anti-pattern.)
- **Simple conditionals with unrelated concerns** — a conditional that checks for a null vs a type variation is not OCP territory.

**The rule:** Apply OCP when the extension pattern is established and the modification risk is real. Not before.

---

## Interview: The OCP Question

**Question:** What is the Open/Closed Principle and why does it matter?

**Weak answer:** "Classes should be open for extension and closed for modification. You use inheritance for this."

**Strong answer:**
*"OCP is about risk isolation when behavior needs to extend. When you add a new payment method, you want to write new code, not modify tested code. Modifying tested code means re-running its test suite, re-getting compliance sign-off, and taking risk on something that was working. The principle says: design your abstractions so extension is additive — a new class, a new config entry, a new plugin — rather than a modification to existing code. I apply it when I see an extension pattern: three or more variants of the same behavior that will grow independently. Before that threshold, a switch statement is often cleaner."*

---

## Key Takeaways

- **OCP signal:** Adding new behavior requires modifying code that was working correctly.
- **The abstraction boundary** isolates change. New behavior = new class.
- **OCP and Strategy Pattern** are the same insight at different abstraction levels.
- **Don't pre-abstract.** OCP responds to an established extension pattern, not hypothetical future growth.
- The goal is **risk isolation**, not avoiding conditionals.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
