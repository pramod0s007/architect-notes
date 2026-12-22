# Task vs Data Parallelism — Decision Tree

*"Just parallelize it" is not a plan. There are two structurally different ways to split concurrent work, they scale differently, and picking the wrong one either leaves throughput on the table or serializes a stage that didn't need to be sequential. This paper shows both, measured, on the same pipeline.*

---

![Cover](diagrams/cover.png)

An image-processing service ran four stages per image: decode, resize, watermark, encode. The first attempt at "parallelizing" it ran three of the four stages for a single image on three different threads at once:

```java
CompletableFuture<byte[]> decoded  = CompletableFuture.supplyAsync(() -> decode(raw));
CompletableFuture<byte[]> resized  = CompletableFuture.supplyAsync(() -> resize(raw));   // wrong: needs decoded output
CompletableFuture<byte[]> watermarked = CompletableFuture.supplyAsync(() -> watermark(raw)); // wrong: needs resized output
```

This doesn't work, because `resize()` needs `decode()`'s output, and `watermark()` needs `resize()`'s output — the four stages have a dependency order, not four independent chunks of the same work. Running them "in parallel" on the same image is meaningless; there's nothing to parallelize within one image's pipeline except by overlapping *different images'* stages, or splitting *within* a stage.

**That's the pressure**: there are two genuinely different shapes of concurrent work here, and treating one as the other either does nothing useful or produces wrong output.

---

## The Actual Definition

- **Task parallelism**: different, heterogeneous operations run concurrently. Decode, resize, watermark, and encode are four *different kinds* of work; running stage N of image A alongside stage N+1 of image B (a pipeline) is task parallelism — different operations, running at the same time, on different data.
- **Data parallelism**: the *same* operation runs concurrently across partitions of *homogeneous* data. Resizing 1,000 independent images with the identical `resize()` call is data parallelism — one operation, split across many data items, no dependency between them.

The distinguishing question is not "are these things happening at the same time" — it's **"is the concurrency across different operations, or across partitions of the same operation?"**

---

## Start Simple — Sequential Is Correct at Low Volume

```java
byte[] process(byte[] rawImage) {
    byte[] decoded = decode(rawImage);
    byte[] resized = resize(decoded);
    byte[] watermarked = watermark(resized);
    return encode(watermarked);
}
```

At low volume — a handful of images, an interactive request — a straight sequential pipeline is simpler to write, simpler to debug, and fast enough. **Parallelism of either kind adds real complexity: task parallelism adds pipeline coordination, data parallelism adds partition/merge overhead.** Neither is worth it until volume is high enough that sequential processing is the actual bottleneck.

---

## The Pressure: Data Parallelism for Bulk Independent Work

![Data parallelism — same operation, partitioned data, no dependency between chunks](diagrams/diagram-35-1.png)

1,000 independent images need the identical four-stage pipeline applied, with zero dependency between images. This is homogeneous, embarrassingly parallel work — a textbook fit for data parallelism via `parallelStream()` or an explicit `ForkJoinPool`:

```java
List<byte[]> rawImages = loadImages(); // 1,000 independent images

List<byte[]> results = rawImages.parallelStream()
        .map(raw -> encode(watermark(resize(decode(raw)))))
        .collect(Collectors.toList());
```

The same operation (`decode->resize->watermark->encode`) is applied to every element; the JVM's common `ForkJoinPool` partitions the list across available cores and merges the results. There is no coordination needed between images, because there's no dependency between them — this is what makes it "embarrassingly" parallel rather than merely parallelizable.

---

## The Principle Applied: Task Parallelism for a Pipeline

![Task parallelism — different stages, running concurrently, on a stream of items](diagrams/diagram-35-2.png)

A second, genuinely different scenario: a continuous stream of incoming images (not a fixed batch), where you want stage N of image 3 running while stage N+1 of image 2 is *also* running — a pipeline, not a batch:

```java
ExecutorService decodeStage = Executors.newFixedThreadPool(2);
ExecutorService resizeStage = Executors.newFixedThreadPool(2);
ExecutorService watermarkStage = Executors.newFixedThreadPool(2);
ExecutorService encodeStage = Executors.newFixedThreadPool(2);

CompletableFuture<byte[]> pipeline(byte[] raw) {
    return CompletableFuture
            .supplyAsync(() -> decode(raw), decodeStage)
            .thenApplyAsync(this::resize, resizeStage)
            .thenApplyAsync(this::watermark, watermarkStage)
            .thenApplyAsync(this::encode, encodeStage);
}
```

Four different, heterogeneous operations, each on its own dedicated pool — this is task parallelism (more precisely, this specific shape — heterogeneous stages overlapping across a stream — is sometimes called *pipeline parallelism*, a named special case of task parallelism in the parallel-computing literature). While image 3 is being decoded, image 2 can simultaneously be resized, and image 1 can simultaneously be watermarked. Throughput comes from overlapping *different kinds of work*, not from splitting one kind of work across more data.

---

## The Wrong Direction, Revisited

The opening story's bug is the general failure mode, not a one-off: **any time steps have a real dependency, treating them as independent "parallel" tasks doesn't just fail to help — it silently produces wrong output**, because a later step ends up reading a version of the data from before an earlier step ran. There's no separate example needed here; the opening snippet already is that example. The fix is never "add more parallelism" — it's recognizing that a dependency chain isn't a partitionable unit of either kind of parallelism in the first place.

---

## Decision Tree

![The test: same operation on partitions, or different operations overlapped?](diagrams/diagram-35-3.png)

| Question | Answer | Use |
|----------|--------|-----|
| Does step B depend on step A's output for the *same* item, but you're tempted to run them "in parallel" anyway? | Yes | Neither — that's sequential dependency, not parallelizable at all for a single item |
| Is volume low enough that sequential processing already meets latency/throughput needs? | Yes | Neither — added complexity has no payoff yet |
| Is the same operation applied to many independent items, with no dependency between them? | Yes | Data parallelism (`parallelStream`, `ForkJoinPool`) |
| Are there different, heterogeneous operations that need to run concurrently on a continuous stream? | Yes | Task parallelism (a pipeline of stages, each with its own pool) |

---

## When NOT to Reach for Either

- **Low volume, adequate latency** — see "Start Simple." Sequential is simpler and correct.
- **A true sequential dependency chain for a single unit of work** — decode must finish before resize can start for the *same* image; no amount of parallelism changes that for one item (only pipelining across *multiple* items overlaps this).
- **CPU-bound work already saturating available cores** — adding more parallel tasks beyond core count doesn't add throughput, it adds context-switching overhead.

---

## Interview: Task vs. Data Parallelism at Depth

**Question:** When would you use `parallelStream()` versus a pipeline of executors?

**Weak answer:** "`parallelStream()` for simple stuff, executors for complex stuff."

**Strong answer:**
*"I look at whether the concurrency is across partitions of the same operation, or across different operations. If I have 1,000 independent images all needing the identical resize-and-encode treatment, that's data parallelism — `parallelStream()` or a `ForkJoinPool` partitions the data and there's no coordination needed, because there's no dependency between items. If I have a continuous stream of images going through decode, resize, watermark, encode — different kinds of work that need to overlap across items — that's task parallelism: a pipeline with a dedicated pool per stage, so stage N of one item runs while stage N+1 of another item also runs. The failure mode I actually watch for is applying data-parallel thinking to steps that have a real dependency — that doesn't just underperform, it silently produces wrong output, because a later stage ends up operating on the wrong version of the data."*

---

## Key Takeaways

- **Data parallelism**: same operation, independent data partitions, no dependency between them — `parallelStream()`/`ForkJoinPool`.
- **Task parallelism**: different operations, overlapped across a stream of items — a pipeline with a pool per stage.
- **A dependency chain within a single item is neither** — it's sequential, and only overlaps across *multiple* items via pipelining.
- **Applying data parallelism to dependent steps doesn't just underperform — it can silently produce wrong output** by operating on stale/wrong input.
- Don't reach for either until sequential processing is the actual, measured bottleneck.

---

*All papers and runnable Java samples: [github.com/pramod0s007/architect-notes](https://github.com/pramod0s007/architect-notes)*
