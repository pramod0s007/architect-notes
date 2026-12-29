# The Recipe With Blanks — Fix the Order, Let the Steps Vary

*Copy-paste is the fastest way to make a second version of a job and the slowest way to change a rule that applies to all of them. This paper shows a rule that reached two of three copies, the job it silently missed, and how to write a sequence once so every job has to follow it.*

---

![Cover](diagrams/cover.png)

A platform team runs three nightly export jobs. One sends invoices to the finance warehouse, one sends customers to the CRM, one sends usage to billing. The invoice job was written first. The customer job was a copy of it with a different query. The usage job was a copy of the customer job with a different transform.

Then compliance sends a rule: every export run must leave an audit record, even a failed run, and must always release the export lock. A developer opens the invoice job, adds a `catch` for the audit record and a `finally` for the lock. Then opens the customer job and does the same. Two jobs, two clean pull requests, two green builds.

The usage job still looks like this:

```java
void run(boolean diskFull) {
    if (state.locked) throw new IllegalStateException("export already running");
    state.locked = true;
    List<String> out = new ArrayList<>();
    for (String row : List.of("U-1:340", "U-2:12")) {
        out.add(row.split(":")[1] + " units");
    }
    if (diskFull) throw new IllegalStateException("disk full");
    state.audit.add("usage exported " + out.size() + " rows");
    state.locked = false;
}
```

Nothing in this code is wrong in the sense a reviewer would catch. It is simply the version from before the rule existed. The first night the disk fills up, the usage export throws, writes no audit record, and keeps its lock. The next night's run finds the lock held and refuses to start. Billing stops receiving usage, and the only trace is one line in a scheduler log that nobody reads.

The question I ask in a design review is simple: **when this rule changes again, how many places do I have to find?** If the answer is "as many as there are copies, and I hope someone remembers all of them," the design has a problem. It is not a problem in any single file. It is a problem in how the files relate.

---

## The Actual Definition

This is the **Template Method** pattern from the Gang of Four book (Gamma, Helm, Johnson, Vlissides, *Design Patterns*, 1994). The book's intent line reads: define the skeleton of an algorithm in an operation, deferring some steps to subclasses. Template Method lets subclasses redefine certain steps of an algorithm without changing the algorithm's structure.

Three parts matter:

- **The skeleton**, one method in a base class that fixes the order of the steps: check the lock, fetch, transform, write the audit record, release the lock.
- **The blanks**, the steps that differ per job, declared abstract so a subclass has to supply them.
- **The guarantee**, anything the whole family must always do, such as the audit record and the unlock, lives in the skeleton and nowhere else.

The pattern also lives inside the JDK. `HttpServlet.service()` decides which of `doGet` or `doPost` to call. The default `InputStream.read(byte[], int, int)` loops over the abstract single-byte `read()`. Both give the caller a fixed procedure and let the subclass fill in the one step it knows about.

![Template Method: one skeleton, steps that vary](diagrams/diagram-281-1.png)

---

## Start Simple — One Service, One Switch

The first version has no hierarchy at all. One `ExportService` knows the order and branches on the kind of export:

```java
String run(String kind) {
    if (locked) throw new IllegalStateException("export already running");
    locked = true;
    try {
        List<String> out = new ArrayList<>();
        for (String row : fetch(kind)) {
            out.add(transform(kind, row));
        }
        audit.add(kind + " exported " + out.size() + " rows");
        return String.join(";", out);
    } finally {
        locked = false;
    }
}
```

Running it for invoices and customers gives exactly what you would hope:

```text
invoice  -> INV-1,120,USD;INV-2,75,USD
customer -> C-9:ASHA;C-4:RAVI
audit    -> [invoice exported 2 rows, customer exported 2 rows]
locked after both runs: false
```

This is fine for two kinds. The order lives in one method, so a rule change is a one-place change. The cost is that `fetch` and `transform` each grow a branch per kind, and every new export means editing the shared service, which belongs to whoever owns the first export. That ownership friction is how the copies start. A second team wants its own deploy cadence, copies the class, and the skeleton now exists twice.

---

## The Pressure — Three Copies, One Rule

By the time there are three exports, each lives in its own class with a full `run()` method. The skeleton is repeated in every one. The compliance rule arrives and lands in `InvoiceExport` and `CustomerExport`, but nobody touches `UsageExport`. This is the program output when a full disk hits all three:

```text
invoice           -> threw 'disk full' | audit=[invoice FAILED: disk full] | locked=false
customer          -> threw 'disk full' | audit=[customer FAILED: disk full] | locked=false
usage             -> threw 'disk full' | audit=[] | locked=true
usage, next night -> threw 'export already running' | audit=[] | locked=true
```

Look at the third and fourth lines. The usage job failed with an empty audit trail and a held lock, and the following night it refuses to run at all. The compliance gap and the outage have the same cause.

![Three copies of the skeleton: the rule reached two](diagrams/diagram-281-2.png)

Copied skeletons drift in a predictable way. The first copy matches the original. Each later fix reaches the copies somebody remembers. After a year the three jobs are no longer three versions of one procedure. They are three different procedures that happen to look alike, and the differences have no owner.

Test coverage does not rescue you either. Each job has its own tests, and each passes against its own code. Nobody has a test that says "all exports behave the same on failure", because the design has no place where "all exports" exists as a single thing.

---

## The Fix — Write the Skeleton Once

Move the order of the steps into a base class and make the steps that differ abstract:

```java
abstract class ExportJob {
    final JobState state = new JobState();   // the audit list and the lock flag

    protected abstract String name();
    protected abstract List<String> fetch();
    protected abstract String transform(String row);

    public final void run(boolean diskFull) {
        if (state.locked) throw new IllegalStateException("export already running");
        state.locked = true;
        try {
            List<String> out = new ArrayList<>();
            for (String row : fetch()) {
                out.add(transform(row));
            }
            if (diskFull) throw new IllegalStateException("disk full");
            state.audit.add(name() + " exported " + out.size() + " rows");
        } catch (RuntimeException e) {
            state.audit.add(name() + " FAILED: " + e.getMessage());
            throw e;
        } finally {
            state.locked = false;
        }
    }
}
```

Each job is now three small methods. There is no skeleton to copy, so there is none to forget:

```java
class UsageExport extends ExportJob {
    protected String name() { return "usage"; }
    protected List<String> fetch() { return List.of("U-1:340", "U-2:12"); }
    protected String transform(String row) { return row.split(":")[1] + " units"; }
}
```

The same disk-full run now gives one answer for every job, and a fourth job (refunds) added later gets the guarantee for free:

```text
invoice           -> threw 'disk full' | audit=[invoice FAILED: disk full] | locked=false
customer          -> threw 'disk full' | audit=[customer FAILED: disk full] | locked=false
usage             -> threw 'disk full' | audit=[usage FAILED: disk full] | locked=false
refund            -> threw 'disk full' | audit=[refund FAILED: disk full] | locked=false
usage, next night -> threw 'disk full' | audit=[usage FAILED: disk full] | locked=false
usage, next night -> ok | audit=[usage FAILED: disk full, usage exported 2 rows] | locked=false
```

The last line is the one that matters. After a failed night, the next night runs normally because the lock was released.

![One skeleton, four jobs, the same guarantee](diagrams/diagram-281-3.png)

Two details carry most of the value:

- **`final` on the skeleton.** A subclass may fill in steps. It may not rewrite the order. Without `final`, the template is a suggestion.
- **The guarantee is in the skeleton, not in a step.** The audit record and the unlock are not abstract methods that subclasses must remember to implement. They are lines in the one method nobody can replace. The `catch` here covers the runtime failures these jobs can raise. An `Error` such as running out of memory would skip the audit record (the `finally` still releases the lock), so decide deliberately how far your own guarantee has to reach.

This is also the real answer to "where do rule changes go?" The next compliance rule is one edit in `ExportJob.run()`, and every job has it on the next deploy.

---

## The Wrong Fix — A Template That Can Be Overridden

The same base class, written without `final`, looks identical on the first day:

```java
public void run(boolean diskFull) { ... }   // not final
```

Then someone needs a header row in the usage export. The `transform` hook can only change one row at a time, so they override `run()` itself and paste in the skeleton from an old copy, because that was the nearest example. They add the header and move on. The code review shows a new subclass and one override, which looks reasonable.

```text
usage with header -> threw 'disk full' | audit=[] | locked=true
usage, next night -> threw 'export already running' | audit=[] | locked=true
```

It is the same failure as before, back inside a hierarchy that was meant to prevent it. The pattern did not break. The structure stopped enforcing it.

![An overridable run() lets the drift return](diagrams/diagram-281-4.png)

The honest fix for the header row is a new hook the skeleton calls, such as a `preamble()` step with an empty default. That is a change to the base class, reviewed once and available to every job.

A second wrong fix is the opposite one: adding a hook for every request. A base class with a dozen optional hooks has the same problem as the copies, only quieter, because nobody can tell which combination of hooks a given job really uses. That failure mode belongs to Paper 13.

---

## When NOT to Worry About This

- **Two jobs and no third in sight.** Two copies of ten lines are cheaper than a base class. The pattern pays when the third one arrives or when a rule must hold across all of them.
- **The skeleton itself varies.** If one job needs lock, fetch, write and another needs fetch, diff, notify, the order is not shared. You do not have a template, you have different algorithms. That is Strategy or composition.
- **The variation is picked at runtime.** A template is chosen at compile time by inheritance. If the choice depends on configuration or on a tenant, pass the varying steps in as objects instead.
- **Unrelated teams own the subclasses.** A base class couples every subclass to its shape. The JDK exposes some template-like methods as overridable extension points, and that is a design choice for public libraries, not a rule for your own hierarchies. Inside one codebase, where you can see every subclass, seal the skeleton.

---

## Relationship to Other Papers

- **Paper 4: Strategy Pattern Through Real Refactoring.** Strategy varies the *whole algorithm*, passed in from outside. Template Method keeps the order fixed and varies only the steps. When the order itself has to change, use Strategy.
- **Paper 30: Composition Over Inheritance.** Template Method is the main case where inheritance is the right tool: the base class owns the control flow. The test is whether subclasses really are the same kind of thing.
- **Paper 13: When Patterns Become Anti-Patterns.** A template with twelve hooks and a deep subclass tree is the misuse. Keep the hooks few and the skeleton small.
- **Paper 24: Dependency Inversion Principle.** The skeleton depends on abstract steps, not on concrete jobs, which is the same arrow direction that paper describes.

---

## Interview: "Three Jobs, One Rule Change"

**Question:** You have three nightly export jobs that differ only in the query and the transform. A new rule says every run must write an audit record and release its lock, even on failure. How do you make sure it reaches all three, and keeps reaching them?

**Weak answer:** "I would update all three jobs and add a test for each." This works today. It does nothing for the fourth job, or for the next rule, and every copy has its own test that proves only its own copy.

**Strong answer:** "First I check whether the three are really the same procedure, meaning same order of steps and only the data differing. If so, I move the order into one base class with a `final` method and make the query and the transform abstract. The audit record and the unlock go in the final method, so a subclass cannot skip them. Then I write one test against the base behaviour for failure, with a stub job, and each subclass only tests its own query and transform. If the three turn out to have different orders, I stop and consider Strategy instead, because a template with different skeletons is a lie." The senior part of this answer is the first step: checking whether the shared shape exists before building a hierarchy for it.

---

## Key Takeaways

- A rule that must hold for a family of jobs belongs in one place, not in every copy.
- Template Method puts the order of steps in one `final` method and leaves only the varying steps abstract.
- Put the guarantees (audit, unlock, cleanup) in the skeleton itself, not in a step a subclass has to remember.
- An overridable skeleton lets the drift come back. If the template can be replaced, it is only a convention.
- When one job needs something new, add a hook to the base class rather than overriding the skeleton.
- Two copies are not yet a pattern. Look for the template when the third copy appears or when a rule needs to reach them all.
- If the order of steps differs between jobs, you do not have a template. Use Strategy or composition.
