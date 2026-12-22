# Liskov Substitution Principle

*LSP is the most violated principle nobody talks about. Engineers add inheritance freely — then quietly add null checks and empty method bodies for the cases that "don't apply." This paper shows you what that costs.*

---

![Cover](diagrams/cover.png)

A document management system had a clean class hierarchy. `Document` was the base class. `ReadOnlyDocument` and `EditableDocument` were subclasses. The hierarchy modeled the domain accurately — some documents were editable, some weren't.

An engineer writing the export service did what any reasonable person would do:

```java
void exportDocument(Document doc) {
    doc.save();       // save latest version before exporting
    exportPdf(doc);
}
```

Works fine for `EditableDocument`. Throws `UnsupportedOperationException` for `ReadOnlyDocument`.

The engineer added a check:

```java
void exportDocument(Document doc) {
    if (doc instanceof EditableDocument) {
        doc.save();
    }
    exportPdf(doc);
}
```

Six months later, a `VersionedDocument` subclass was added. It overrode `save()` to throw a different exception. A second check appeared:

```java
void exportDocument(Document doc) {
    if (doc instanceof EditableDocument editableDoc) {
        editableDoc.save();
    } else if (!(doc instanceof ReadOnlyDocument) && !(doc instanceof VersionedDocument)) {
        doc.save();
    }
    exportPdf(doc);
}
```

This is what Liskov Substitution Principle violation looks like in production. **The caller knows the subclasses.** The hierarchy promised substitutability and delivered type checks.

---

## What LSP Actually Says

Barbara Liskov introduced the concept in her 1987 OOPSLA keynote. The formal behavioral definition was published in 1994 with Jeannette Wing ("A Behavioral Notion of Subtyping," ACM TOPLAS). The commonly cited paraphrase:

> *If S is a subtype of T, then objects of type T may be replaced with objects of type S without altering any of the desirable properties of the program.*

Plain English: **if you write code against a base class, every subclass must work correctly in that code without the caller knowing which subclass it has.**

The caller should never need to check `instanceof` to handle a subclass differently. If they do, the hierarchy is broken.

---

## Start Simple — As Always

```java
interface Document {
    String getTitle();
    String getContent();
    void save();
}

class EditableDocument implements Document {
    private String title, content;

    public String getTitle()   { return title; }
    public String getContent() { return content; }
    public void save()         { repository.save(this); }
    void setContent(String c)  { this.content = c; }
}
```

One subclass. `save()` works. No problem.

The hierarchy is fine with one concrete subclass. The issue emerges when a second subclass is added that cannot honor the contract.

---

## The Pressure: Subclass That Cannot Honor the Contract

Requirements change. The system needs to support read-only documents (regulatory filings, archived contracts). An engineer adds:

```java
class ReadOnlyDocument implements Document {
    private final String title, content;

    public String getTitle()   { return title; }
    public String getContent() { return content; }

    public void save() {
        throw new UnsupportedOperationException("Read-only documents cannot be saved");
    }
}
```

`ReadOnlyDocument` extends `Document`. But `save()` throws. Any code written against `Document` that calls `save()` will break at runtime when handed a `ReadOnlyDocument`.

This is the LSP violation: **`ReadOnlyDocument` cannot be substituted for `Document` because it changes the contract of `save()`.**

The `instanceof` checks spread from there. Every caller that calls `save()` must now guard against `ReadOnlyDocument`. The guard spreads to every new subclass that can't save.

---

## The Principle Applied

![LSP — Restructure the Hierarchy at the Capability Boundary](diagrams/diagram-22-1.png)

The fix is not to remove `save()` from `ReadOnlyDocument`. The fix is to **restructure the hierarchy to reflect actual substitutability**.

```java
// What all documents share — read contract only
interface Document {
    String getTitle();
    String getContent();
}

// Subtype that adds write capability — callers who need save() ask for this
interface MutableDocument extends Document {
    void save();
}

class EditableDocument implements MutableDocument {
    private String title, content;

    public String getTitle()   { return title; }
    public String getContent() { return content; }
    public void save()         { repository.save(this); }
}

class ReadOnlyDocument implements Document {
    private final String title, content;

    public String getTitle()   { return title; }
    public String getContent() { return content; }
    // No save() — correct. Read-only documents don't have this capability.
}
```

Now:

```java
void exportDocument(Document doc) {
    exportPdf(doc);          // works for all Document — no save needed
}

void autoSave(MutableDocument doc) {
    doc.save();              // only called with MutableDocument — always works
}
```

No `instanceof`. No runtime exceptions. Every caller asks for exactly what it needs.

---

## The Classic Square/Rectangle Trap

The textbook LSP example is Square extends Rectangle.

```java
class Rectangle {
    void setWidth(int w)  { this.width = w; }
    void setHeight(int h) { this.height = h; }
    int area()            { return width * height; }
}

class Square extends Rectangle {
    void setWidth(int w)  { this.width = w; this.height = w; }  // forces square
    void setHeight(int h) { this.width = h; this.height = h; }  // forces square
}
```

Caller written against `Rectangle`:

```java
void testArea(Rectangle r) {
    r.setWidth(4);
    r.setHeight(5);
    assert r.area() == 20;   // fails for Square — area is 25
}
```

`Square` violates LSP because it cannot be substituted for `Rectangle` without changing program behavior.

The fix is not a clever override. The fix is recognizing that **a square is not a rectangle in the behavioral sense, even though it is in the geometric sense.** Inheritance should model behavioral substitutability, not taxonomic classification.

---

## The Formal Contract: Preconditions, Postconditions, Invariants

The Liskov/Wing 1994 paper defines substitutability in terms of behavioral contracts. This is what separates LSP from "just avoid throwing in subclasses":

- **Preconditions cannot be strengthened in a subtype.** If the base class accepts any `Document`, the subclass cannot demand `EditableDocument` only.
- **Postconditions cannot be weakened in a subtype.** If `save()` guarantees the document is persisted, the subclass cannot return without persisting.
- **Invariants must be maintained.** If a `BankAccount` maintains "balance is never negative," a `PremiumAccount` subclass that allows overdraft violates the invariant.

The `ReadOnlyDocument.save()` throws — it weakens the postcondition (no persistence guarantee). The `Square.setWidth()` breaks the width/height independence invariant of `Rectangle`. Both are formal LSP violations by this definition.

In interviews, stating the precondition/postcondition rule directly is the signal that you understand LSP at depth, not just the `instanceof` smell.

---

## LSP and the "Tell, Don't Ask" Principle

LSP violations produce `instanceof` checks. `instanceof` checks are the caller asking "what are you?" before deciding what to do. This is the "Tell, Don't Ask" principle (Hunt and Thomas, *The Pragmatic Programmer*): give the object a command and trust it to respond correctly based on what it is.

When you write `if (doc instanceof EditableDocument)`, you've moved the decision out of the object and into the caller. Every new subclass requires updating every caller. This is the fragility that LSP prevents.

---

## LSP at the Service Level

LSP applies beyond class hierarchies. In microservices, it appears as:

**API contract substitutability:** A v2 endpoint that changes error codes or removes fields breaks callers who expected v1 behavior. The v2 endpoint is not substitutable for v1.

**Interface implementation substitutability:** A `CacheRepository` that returns stale data for writes is not substitutable for a `DatabaseRepository`, even if they implement the same interface.

In both cases, the principle is the same: **substitution must preserve caller expectations**.

---

## When Inheritance Is Wrong

LSP is often the signal that inheritance should not have been used at all.

Use composition instead when:
- The "subclass" needs to suppress or override behavior from the base class
- The subclass requires different input/output contracts
- The "IS-A" relationship is taxonomic (a square IS a rectangle) but not behavioral

```java
// Composition avoids the square/rectangle trap
class SquareFixed {
    private final int side;
    int area() { return side * side; }
}

class RectangleFixed {
    private final int width, height;
    int area() { return width * height; }
}
```

Two separate classes. No inheritance. No contract violation. No `instanceof` guards.

---

## Interview: LSP in Depth

**Question:** Give an example of an LSP violation and how you'd fix it.

**Weak answer:** "Square extending Rectangle is the classic example." (Textbook recitation without depth.)

**Strong answer:**
*"I've seen LSP violations most commonly when adding read-only or restricted variants to a hierarchy. An audit-log entry that extends a mutable log entry but throws on `update()` or `delete()` is a real example. Every service that processes log entries then has to guard against audit entries specifically. The fix is to restructure the hierarchy: extract the read contract that all entries share, and have the mutable contract extend from that. Callers who need mutation ask for `MutableLogEntry`. Callers who only read ask for `LogEntry`. No `instanceof` needed. The hierarchy reflects actual capability, not taxonomic classification."*

---

## Relationship to ISP

When you fix an LSP violation by splitting the interface — `Document` + `MutableDocument` instead of one fat `Document` — you are applying Interface Segregation Principle (Paper 23) to resolve the LSP problem. The two principles are complementary: LSP tells you *when* a subclass can't be substituted; ISP tells you *how* to split the interface to fix it. An LSP violation is often the symptom; a fat interface is often the cause.

---

## Key Takeaways

- **LSP signal:** `instanceof` checks appear in callers to handle specific subclasses differently.
- **Formal definition:** Subclass cannot strengthen preconditions, weaken postconditions, or break invariants.
- **The violation:** A subclass that throws, returns null, or silently breaks the caller's expectations.
- **The fix:** Restructure the hierarchy. Split the interface at the capability boundary (Paper 23).
- **Inheritance models capability substitutability**, not taxonomic classification.
- **Composition** is often the right answer when a subclass can't honor the base contract.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
