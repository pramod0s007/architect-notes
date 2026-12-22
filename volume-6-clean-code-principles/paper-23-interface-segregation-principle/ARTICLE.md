# Interface Segregation Principle

*"Fat interfaces" don't start fat. They grow that way, one method at a time, until every implementor is carrying methods that don't apply to them. This paper shows you the moment that growth becomes a problem — and what to do about it.*

---

![Cover](diagrams/cover.png)

A notification service grew over three years. The initial interface was clean: send a message, check if delivery succeeded.

By year three, the interface had eight methods: send, getDeliveryStatus, scheduleDelivery, cancelScheduled, getAnalytics, exportAnalytics, updateTemplate, previewTemplate.

Every notification channel — email, SMS, in-app, Slack — implemented this interface.

The SMS provider could not produce analytics. It implemented `getAnalytics()` and `exportAnalytics()` returning null and throwing `UnsupportedOperationException`. The in-app notification channel had no concept of templates. It implemented `updateTemplate()` and `previewTemplate()` as no-ops.

When the analytics team asked for a new metric method `getClickThroughRate()`, every channel implementation required a code change — even the four channels that had no click tracking.

**That is ISP pressure.** An interface that forces implementors to carry methods they cannot meaningfully implement.

---

## What ISP Says

Robert Martin's definition:

> *"No client should be forced to depend on methods it does not use."*

Practical reading: **if an implementor must write a no-op or throw `UnsupportedOperationException` for a method, the interface has forced a dependency on something it doesn't use.**

The pressure is not the interface being large. The pressure is: **changes to one client's needs force code changes in all other clients' implementations.**

---

## Start Simple — As Always

```java
interface NotificationSender {
    void send(String recipient, String message);
    DeliveryStatus getDeliveryStatus(String messageId);
}

class EmailSender implements NotificationSender {
    public void send(String recipient, String message) { /* smtp */ }
    public DeliveryStatus getDeliveryStatus(String id) { /* check smtp log */ }
}

class SmsSender implements NotificationSender {
    public void send(String recipient, String message) { /* twilio */ }
    public DeliveryStatus getDeliveryStatus(String id) { /* check twilio */ }
}
```

Two methods. Both implementors can honor them fully. No pressure yet.

**Leave it alone.**

---

## The Pressure: Methods One Implementor Cannot Honor

The interface grows to support the email analytics dashboard:

```java
interface NotificationSender {
    void send(String recipient, String message);
    DeliveryStatus getDeliveryStatus(String messageId);
    void scheduleDelivery(String recipient, String message, String scheduledTime);
    void cancelScheduled(String scheduleId);
    String getAnalytics();
    void exportAnalytics(String format);
    void updateTemplate(String templateId, String content);
    String previewTemplate(String templateId);
}
```

Now:

```java
class SmsSender implements NotificationSender {
    public void send(String recipient, String message) { /* twilio */ }
    public DeliveryStatus getDeliveryStatus(String id) { /* twilio */ }
    public void scheduleDelivery(String r, String m, String t) { /* twilio supports this */ }
    public void cancelScheduled(String id) { /* twilio supports this */ }

    // SMS has no analytics dashboard
    public String getAnalytics() { return null; }
    public void exportAnalytics(String format) {
        throw new UnsupportedOperationException("SMS does not support analytics");
    }

    // SMS has no templates
    public void updateTemplate(String id, String content) { /* no-op */ }
    public String previewTemplate(String id) { return ""; }
}
```

`SmsSender` implements 8 methods but can only meaningfully implement 4. When analytics adds `getClickThroughRate()`, `SmsSender` must add another no-op.

The `SmsSender` engineer now receives PRs for interface changes that have nothing to do with SMS. Their code changes. Their tests change. Their deployment is coordinated with the email analytics team's work.

This is the ISP violation: **one client's interface needs are forcing code changes on all other clients**.

---

## The Principle Applied

![ISP — Fat Interface Split into Segregated Interfaces](diagrams/diagram-23-1.png)

Split the interface by client need:

```java
// All channels implement this — the minimal shared contract
interface NotificationSender {
    void send(String recipient, String message);
    DeliveryStatus getDeliveryStatus(String messageId);
}

// Only channels with scheduling implement this
interface ScheduledSender extends NotificationSender {
    void scheduleDelivery(String recipient, String message, String scheduledTime);
    void cancelScheduled(String scheduleId);
}

// Only channels with analytics implement this
interface AnalyticsSender extends NotificationSender {
    String getAnalytics();
    void exportAnalytics(String format);
}

// Only channels with templates implement this
interface TemplateSender extends NotificationSender {
    void updateTemplate(String templateId, String content);
    String previewTemplate(String templateId);
}
```

Implementations only carry what they support:

```java
class EmailSender implements ScheduledSender, AnalyticsSender, TemplateSender {
    // All methods implemented meaningfully
}

class SmsSender implements ScheduledSender {
    // Only send, getDeliveryStatus, scheduleDelivery, cancelScheduled
    // No analytics. No templates. No fake implementations.
}

class SlackSender implements NotificationSender {
    // Only send and getDeliveryStatus
}
```

When analytics adds `getClickThroughRate()`, it goes on `AnalyticsSender`. Only `EmailSender` changes. `SmsSender` and `SlackSender` are untouched.

---

## The Caller Side

ISP matters at the caller too. Callers should depend on the interface they actually need:

```java
// Bad — caller depends on the 8-method fat interface but uses only send()
// FatNotificationSender = send, getDeliveryStatus, scheduleDelivery, cancelScheduled,
//                         getAnalytics, exportAnalytics, updateTemplate, previewTemplate
class NotificationService {
    private final FatNotificationSender sender; // 8 methods — caller needs 1

    void notify(User user, String message) {
        sender.send(user.getEmail(), message);  // only uses one method
        // Every interface change, regardless of which 7 methods changed, forces this class to update
    }
}

// Good — caller declares the minimum interface it needs
interface NotificationSender {
    void send(String recipient, String message);
    DeliveryStatus getDeliveryStatus(String messageId);
}

class NotificationService {
    private final NotificationSender sender; // minimal: 2 methods, exactly what's needed

    void notify(User user, String message) {
        sender.send(user.getEmail(), message);
    }
}

class AnalyticsDashboard {
    private final AnalyticsSender sender; // asks for analytics capability only

    DashboardData buildDashboard(DateRange range) {
        return transform(sender.getAnalytics(range));
    }
}
```

The caller's dependency is as small as possible. It cannot accidentally use methods outside its concern.

---

## ISP and Dependency Injection

ISP works naturally with dependency injection. Each component declares what interface it needs. The DI container wires the concrete implementation.

```java
@Service
class SchedulingJob {
    @Autowired
    private ScheduledSender sender;  // gets EmailSender or SmsSender, both qualify
}

@Service
class AnalyticsDashboard {
    @Autowired
    private AnalyticsSender sender;  // gets only EmailSender — only one qualifies
}
```

The interface boundary is enforced at the DI configuration level, not just at compile time.

---

## The Relationship to SRP

ISP and SRP are the same principle from different viewpoints:

- **SRP** looks at the class: does it have multiple reasons to change?
- **ISP** looks at the interface: does it force clients to depend on methods they don't use?

A fat interface is a violation of both. The interface has multiple responsibilities (analytics AND scheduling AND templating). The implementors have multiple reasons to change (email analytics PR, SMS scheduling PR, Slack template PR).

When you split the interface by ISP, you are also applying SRP to the interface itself.

---

## When NOT to Split

- **Single implementor** — if only one class implements the interface, splitting it adds navigation overhead for no benefit. Wait until a second implementor shows different capabilities.
- **All implementors share all methods** — if every channel does analytics, scheduling, and templates, the interface accurately reflects reality.
- **Methods that belong together semantically** — `open()`, `read()`, `write()`, `close()` form one coherent contract for a stream. Splitting them would make the interface incoherent.

The test: **can every implementor of this interface implement every method meaningfully?** If yes, the interface is correctly sized. If no, it needs to be split.

---

## Interview: ISP in Practice

**Question:** How do you identify when an interface needs to be split?

**Weak answer:** "When it has too many methods."

**Strong answer:**
*"I look for implementors that have to fake methods — returning null, throwing `UnsupportedOperationException`, or writing empty method bodies. That's the signal that the interface forced a dependency on something the implementor doesn't need. The fix is to split the interface at the capability boundary: one interface for what all implementors share, separate interfaces for optional capabilities. Callers then declare dependencies on the minimal interface they need. Changes to one capability don't cascade to implementors who don't have that capability."*

**Follow-up:** "Isn't this just the same as SRP?"

**Answer:** *"They're complementary. SRP is about classes having one reason to change. ISP is about interfaces not forcing clients to depend on what they don't use. A fat interface violates both — the implementors change for multiple reasons because the interface imposed multiple responsibilities. Applying ISP often fixes the SRP violation in the implementors at the same time."*

---

## Key Takeaways

- **ISP signal:** Implementors writing no-ops or throwing `UnsupportedOperationException` for interface methods.
- **Split at capability boundaries** — not by method count.
- **Callers declare the minimum interface they need** — not the fat one.
- **ISP and SRP are the same problem** viewed from different angles.
- One implementor faking methods → split the interface before others accumulate the same fakery.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
