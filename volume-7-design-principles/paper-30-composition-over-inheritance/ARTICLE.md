# Composition Over Inheritance

*Inheritance answers one question well: "is this a specialized version of that?" It answers almost every other question badly, and the failure mode is always the same shape — a class hierarchy that doubles every time a new independent variation shows up. This paper shows the doubling happen, and the fix that stops it.*

---

![Cover](diagrams/cover.png)

A reporting service started with one class:

```java
class ReportGenerator {
    String generate(Report data) {
        return data.getContent();
    }
}
```

Then PDF output was needed: `PdfReportGenerator extends ReportGenerator`. Then encryption, for financial reports: `EncryptedPdfReportGenerator extends PdfReportGenerator`. Then compression, to keep emailed reports under attachment size limits: now the team needed `CompressedPdfReportGenerator`, `CompressedEncryptedPdfReportGenerator`, and `EncryptedCompressedPdfReportGenerator` (encryption before compression behaves differently than compression before encryption — these are not the same class).

Format, encryption, and compression do not combine additively through inheritance. They combine **multiplicatively — and worse, when order matters, the multiplication isn't even a clean power of two.** Two order-dependent concerns already forced 5 classes on the PDF side alone (plain, encrypted-only, compressed-only, and the two orderings of both). A second format doesn't add one class — it doubles that whole set. A fourth concern doesn't add one class either — it multiplies again, and if it's order-dependent with the existing two, the orderings alone triple from 2 to 6.

**That is the pressure inheritance creates.** Not "inheritance is bad" — the pressure is specific: **every new independent variation multiplies the number of classes needed, instead of adding one.**

---

## The Actual Definition

Composition over inheritance is not "never use `extends`." It's a test: **is the relationship "is-a" (a specialization that never needs to un-specialize) or "has-a"/"does-a" (a capability that could be swapped, combined, or removed independently)?**

`EncryptedPdfReportGenerator IS-A PdfReportGenerator` is grammatically true and structurally wrong — the moment "IS-A" needs to become "IS-A, except when it also needs to be a CSV report," inheritance can't express it, because a class has exactly one superclass, and reality has four independent axes of variation.

---

## Start Simple — Inheritance Is Correct Here

```java
abstract class Shape {
    abstract double area();
}

class Circle extends Shape {
    double radius;
    double area() { return Math.PI * radius * radius; }
}

class Rectangle extends Shape {
    double width, height;
    double area() { return width * height; }
}
```

`Circle IS-A Shape` and it never needs to also be a `Rectangle`, or a `Circle` that's sometimes not a `Shape`. There's exactly one axis of variation (which shape), and it never combines with a second axis. **Inheritance is the right tool when there is exactly one dimension of "kind," and every subtype is permanently, unambiguously that one kind.** The problem isn't inheritance itself — it's reaching for it when a second independent dimension is coming.

---

## The Pressure: Multiplying Classes

![Composition — Class Explosion vs. Composed Capabilities](diagrams/diagram-30-1.png)

Six months after the first `PdfReportGenerator`, the actual requirement list is: format (PDF or CSV), encryption (on or off), compression (on or off) — and encrypt-then-compress behaves differently than compress-then-encrypt, so "both on" needs two classes, not one. Through inheritance, the PDF side alone is already 5 classes, on top of the one shared base every format inherits from:

```java
class ReportGenerator { String generate(Report data) { return data.getContent(); } }
class PdfReportGenerator extends ReportGenerator { /* override generate */ }
class EncryptedPdfReportGenerator extends PdfReportGenerator { /* + encrypt */ }
class CompressedPdfReportGenerator extends PdfReportGenerator { /* + compress */ }
class EncryptedCompressedPdfReportGenerator extends EncryptedPdfReportGenerator { /* + compress, order matters */ }
class CompressedEncryptedPdfReportGenerator extends CompressedPdfReportGenerator { /* + encrypt, different order */ }
// ...and CSV needs this entire 5-class set written again.
```

A third format-independent requirement — digital signing — doesn't add one class either. If it's order-dependent with the two that already exist (a reasonable assumption — "sign before encrypt" and "sign after encrypt" are not the same signature), the number of orderings for "all three on" doesn't grow by one, it grows to every permutation: **six**, not two. **The tree doesn't grow by addition. It grows by re-deriving every existing combination against the new axis.**

---

## The Principle Applied

Replace "is a variant of" with "has a capability, applied in sequence." Each concern becomes an independent object; the report generator composes them instead of inheriting from a specific combination:

```java
interface OutputTransform {
    String apply(String input);
}

class Encryptor implements OutputTransform {
    public String apply(String input) { return "[ENCRYPTED]" + input + "[/ENCRYPTED]"; }
}

class Compressor implements OutputTransform {
    public String apply(String input) { return "[GZIP]" + input + "[/GZIP]"; }
}

class ReportGenerator {
    private final ReportFormat format;          // PDF or CSV — a capability, not a subclass
    private final List<OutputTransform> transforms; // applied in the order given

    ReportGenerator(ReportFormat format, List<OutputTransform> transforms) {
        this.format = format;
        this.transforms = transforms;
    }

    String generate(Report data) {
        String output = format.render(data);
        for (OutputTransform t : transforms) {
            output = t.apply(output);
        }
        return output;
    }
}
```

Adding digital signing means writing **one new `OutputTransform` implementation** — `Signer` — not doubling a class tree. Encrypt-then-compress vs. compress-then-encrypt is now just the order of a list, not two separately-written classes.

```java
new ReportGenerator(new PdfFormat(), List.of(new Encryptor(), new Compressor()));
new ReportGenerator(new PdfFormat(), List.of(new Compressor(), new Encryptor()));
```

![Same 2 concerns, different order = same behavior via a list, not 2 classes](diagrams/diagram-30-2.png)

---

## The Wrong Direction: Composing Away All Structure

The overcorrection: inject so many tiny collaborators that the class that assembles them becomes unreadable, and every behavior requires tracing eight constructor arguments to find out what actually happens.

```java
// technically "composition," actually just obscured control flow
new ReportGenerator(formatStrategy, transformChain, validatorChain, loggerChain,
                     retryPolicy, cacheStrategy, metricsCollector, auditLogger);
```

If most of these always travel together and are never independently swapped, they were never really independent capabilities — they're one cohesive concept (a `ReportPipeline`) that got needlessly atomized. **Composition solves multiplying variation. It doesn't mean every collaborator must be its own injected object regardless of whether it ever varies.**

---

![The test: how many independent axes of variation exist?](diagrams/diagram-30-3.png)

## Inheritance vs. Composition — the Actual Test

| Question | Favors inheritance | Favors composition |
|----------|---------------------|----------------------|
| How many independent dimensions of variation exist? | One | Two or more |
| Can this "kind" ever need to combine with another "kind"? | No, permanently one thing | Yes, or likely eventually |
| Does the relationship hold for the object's entire lifetime? | Yes (`Circle` never stops being a `Shape`) | No — capabilities can be composed differently per instance, at construction/wiring time (or at runtime too, if the collaborator list is made mutable) |
| What happens when a new variant is added? | One new leaf class | One new capability object |

---

## Relationship to Other Patterns

- **Strategy Pattern (Paper 04):** each individual `OutputTransform` implementation — `Encryptor`, `Compressor`, `Signer` — is Strategy-shaped: one interchangeable algorithm, swapped in as a single variation.
- **Decorator Pattern (Paper 17):** stacking multiple transforms together — not just swapping one — is functionally equivalent to a Decorator chain: the same "wrap, don't subclass" idea, applied to output post-processing instead of I/O streams. It isn't structurally identical (canonical Decorator nests wrapper objects that delegate to each other; this composes via a loop over a list), but the effect — layered behavior without a combinatorial subclass tree — is the same.

---

## When Inheritance Is Still the Right Call

- **Exactly one axis of variation, permanently** — the `Shape`/`Circle`/`Rectangle` case above.
- **Framework-mandated extension points** — some frameworks require subclassing a base class to hook into their lifecycle; that's a constraint, not a design choice.
- **Shared, stable implementation with no risk of a second axis appearing** — a small number of template-method-style base classes where the "variation" is genuinely singular and unlikely to combine with anything else.

---

## Interview: Composition at Depth

**Question:** Why prefer composition over inheritance, concretely?

**Weak answer:** "Inheritance creates tight coupling. Composition is more flexible."

**Strong answer:**
*"I look at how many independent dimensions of variation exist. Inheritance models exactly one — is-a, permanently. The failure I've hit is when a second independent dimension shows up after the hierarchy already exists: format, then encryption, then compression. Each one doesn't add a class, it multiplies the existing tree, because a class can only extend one thing but reality needed to vary on multiple axes at once. The fix is to make each dimension its own object — a strategy or a transform — and have the main class hold a list of them instead of extending a specific combination. The test I use: if 'is a variant of' could ever need to become 'is a variant of, and also needs this other independent thing,' it's composition. If it's genuinely one permanent kind with no risk of a second axis, inheritance is fine — Circle is a Shape and will never need to not be one."*

---

## Key Takeaways

- **Composition over inheritance is a test, not a ban** — is-a, permanently, on exactly one axis → inheritance is fine.
- **The failure mode is multiplicative, not additive**: a new independent concern doesn't add a class, it doubles the existing tree.
- **The fix**: model each independent concern as its own object (Strategy/Decorator-shaped), and compose a list of them instead of extending a specific combination.
- **Don't over-atomize**: if collaborators never vary independently, they're one cohesive concept, not five injected parameters.
- Order-dependent subclass pairs (`EncryptedCompressed...` vs. `CompressedEncrypted...`) are a concrete tell that inheritance picked the wrong axis.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
