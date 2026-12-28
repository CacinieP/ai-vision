---
rfc: null
title: "Isolate Trace delivery, retries and backpressure across ingestion and storage"
kind: architecture
status: draft
implementation_status: not_started
created: "2026-12-29"
decision_record: null
---

# Isolate Trace delivery, retries and backpressure across ingestion and storage

**Proposed decision.** Treat one Trace as the unit of failure for valid, independently deliverable work. A provider may commit part of a retryable request only if replay cannot undo a later update. Bound waiting work from the collector to the database and report exactly what an acknowledgement guarantees.

## Problem and goals

Suppose the collector receives two Traces from the same Agent. A is being deleted. B is a normal request. Holding both until A resumes delays unrelated work. Committing B and returning a retryable error for the entire envelope creates a different problem. If B changes before redelivery, a simple upsert can restore its old value.

A similar dependency appears on reads when one old Trace needs more memory than a list or projection worker can use. The [existing list and Span checks](../testing/trace-isolation-20261215.md) cover selected read paths. [Issue #348](https://github.com/antgroup/ai-vision/issues/348) tracks more work on projections, dashboards and body access. This RFC asks what guarantees the **write, retry and admission paths** must provide so downstream components can rely on the accepted data.

The [layered capacity ADR](../adr/trace-data-flow/layered-capacity-isolation.md) remains proposed. The [current query contract](../../ai-vision/docs/traces/query-performance-contract.md) describes implemented behavior. The [OceanSeek experiments](../testing/trace-capacity/README.md) motivate this draft. No product default, schema, public deletion API or storage backend changes here.

## Proposal

### Separate the outcomes a caller can observe

| Situation | Proposed behavior |
|---|---|
| Invalid framing, failed authentication or an envelope that exceeds its own limit | Reject the request before any mutation. Do not try to recover individual records from an untrusted envelope. |
| Valid input, deterministic item failure | Reject just the offending item. Deliver independent work. A terminal OTLP partial success must report the actual rejected Span count. Never silently drop the item. |
| Temporary fence, overload or unknown commit outcome | Keep a retryable outcome and respect its deadline and retry guidance. Never represent an uncertain commit as permanent rejection or full success. |
| Provider cannot protect partial commits | Preserve request atomicity, or make delivery units independent **before** sending. Refuse a stronger delivery mode if the provider cannot guarantee it. |
| Accepted data exceeds a read budget | Keep authorized metadata and unaffected items available. Label incomplete coverage. Exact totals and complete-evidence consumers must fail explicitly when required input is unavailable. |

Queue admission, durable commit and projection readiness are distinct states. An asynchronous gateway can acknowledge admission only. A future synchronous mode must wait for durable outcomes across all accepted items and propagate permanent rejection counts through HTTP and gRPC. Do not add selective retry semantics to a standard OTLP partial-success response. The sender needs its own delivery units or an explicitly negotiated internal protocol.

### Make replay safety testable

Scope work to the authenticated organization, Space, Agent and Trace. Check conflicts across the bounded input before splitting it. Collapse identical occurrences for storage, account for every input occurrence and reject conflicting versions of the same Span in one input. In each bounded transaction, persist the accepted data, counters, source revision and replay evidence together. Record a committed version even if it later ceases to be current. An unknown commit must remain safe to retry.

| Sequence for a protected receiver | B value | B source revision |
|---|---|---:|
| Prepare deletion of A, deliver A + B₁ | B₁ | 1 |
| Lose the response and retry the same envelope | B₁ | 1 |
| Commit a new B₂ through another writer | B₂ | 2 |
| Cancel preparation of A and retry the old envelope | B₂ | 2 |
| Retry B₁ alone | B₂ | 2 |

This example assumes that replayed B₁ identifies the earlier committed version. Distinguishing an intentional return to the same content from replay needs a producer version or delivery identity. A content fingerprint alone cannot order writes the receiver has never seen. Do not promise globally ordered or exactly-once delivery.

Fence a deletion by Trace and ownership generation. Recheck before commit and publication, including stale workers and reservations for missing IDs. Revoke derived access before asynchronous cleanup. Test cancellation, restoration and stale replay before expiring receipts or deletion markers. A diagnosis explicitly requiring A+B can remain blocked while a diagnosis of B proceeds. See [RFC 0004](0004-trace-deletion.md) for the public deletion proposal.

### Bound work at each layer

The values below are starting points from the proposed ADR for discussion. They use different units and need independent tests. A response limit cannot establish a storage limit.

| Boundary | Candidate limit | What to isolate |
|---|---|---|
| Intake and forwarding | 8 MiB each on wire and expanded, 4 MiB and 256 Spans per native export | Count while decoding, including unknown lengths. Pack complete records with their wrappers. |
| Accepted storage | 2 MiB canonical Span and 4 MiB normalized row, 128 MiB current normalized bytes and 100,000 Span IDs per Trace | Serialize concurrent growth under the source lock. Charge replacements by their actual delta. Keep existing oversized sources readable through bounded paths. |
| Projection | 128 MiB complete source, 192 MiB cumulative transfer per attempt | Defer one source revision with a reason. Continue unrelated work. Fence publication against revision changes. |
| Query | 1 MiB catalog or topology page, 128 KiB header, 2 MiB encoded content response | Load headers first and fetch exact fields on demand. Bind continuations to the actual authorized reader, scope and query or revision. |
| Browser | 8 MiB accounted per Trace, 24 MiB retained and reserved across views | Reserve before loading, check decoded bytes before parsing and cancel stale work. Keep the tree usable on a body error. |

An old 156 MiB Trace can exceed a new ingest budget. Its presence must not force the list to materialize its body. Search and summary consumers need a coverage signal when membership is unresolved. A missing projection cannot establish zero usage or a negative literal match.

### Keep retries and bulk work from filling the ordinary queue

Reserve independent capacity for first attempts, retries and bulk transactions. A waiting retry retains its byte budget, identity and deadline while releasing its worker. Apply admission limits before decoding or allocating more work. If progress stops, propagate refusal upstream within a bounded wait. Include every earlier queue when testing this guarantee.

For an ordinary arrival rate of 20 requests/s and 100 ms of propagation, two HTTP requests are already in flight before allowing for any storage time. Experiment with up to four independent HTTP exchanges while holding ordinary database concurrency at two. The receiver owns classification. Optional timing feedback from successful ordinary requests can guide dispatch. Missing or stale feedback restores conservative scheduling. On overload, reduce concurrency and honor retry delays. A per-Trace fence must not stop unrelated first attempts. A status code alone cannot distinguish a local fence from a service-wide outage.

## Alternatives and tradeoffs

* **Atomic whole requests** are a safe compatibility option when replay evidence is unavailable. A single temporary fence then delays the entire envelope. Splitting earlier reduces this coupling at the cost of more transport work.
* **Increasing queue depth or database slots** can absorb bursts but raises memory or lock contention and cannot prevent a stale overwrite. Measure time before dispatch, HTTP duration and receiver service separately.
* **Expiry or packing of receipts** reduces some costs. Expiry can reopen the replay window. Packing reduced compacted bytes in the trial while increasing total visible bytes. Retention needs a stated recovery horizon and a way to reject stale deliveries after it.

## Impact and compatibility

Keep current providers usable without new capabilities. Require explicit negotiation before enabling stronger ACK semantics. A prototype path that can commit B, return a retryable response for A+B and run without receipts is a **release blocker**. Test it with protection disabled. Per-Trace splitting in one exporter cannot protect all other senders.

Test shared collector pipelines explicitly. In the prototype, enabling bounded writes can bypass Trace batching and change compression for other OTLP/HTTP Trace exporters in the process. Scope that behavior before rollout. Validate HTTP and gRPC, older receivers, custom queues, multiple exporters and unchanged log and metric routes. A packed receipt layout requires an exclusive new namespace and a compatible reader until migration and rollback are proven.

OceanSeek is one evaluation backend. Keep online metadata and revision checks transactional. Evaluate selective body blocks and time-based placement against ordinary reads under contention. Test database-local writes and revalidate the maintenance generation under lock before commit. A separate namespace alone gives no CPU reservation. Logical tables, forks of redacted test data and multimodal indexes remain separate investigations. Each would need independent authorization, deletion and restore tests before serving data. This proposal requires none of them.

## Validation and implementation scope

The draft has no accepted implementation. The [experiment report and offline replay](../testing/trace-capacity/README.md) cover an earlier prototype. Separate follow-ups can proceed in this order.

| Reviewable change | Acceptance check |
|---|---|
| Provider compatibility and replay fixtures | Run the five deliveries above with receipts on and off, including a lost ACK after commit and a receiver restart. The protected path must keep B₂. A provider without protection must avoid unsafe partial commits. |
| Collector delivery and admission | Mix malformed envelopes, permanent item failures, temporary fences and overload. Inspect actual OTLP responses. Check byte reservations, drain, bounded refusal and retry deadlines. |
| Projection and read compatibility with [#348](https://github.com/antgroup/ai-vision/issues/348) | Mix an oversized historical source with ordinary Traces. Check confirmed rows, partial coverage, exact searches and two authorized readers. Reject swapped cursors and stale publications. |
| Scheduling and storage qualification | Repeat short and long paths in alternating order with multiple senders and sustained background work. Report P99 including late ACKs, pending work, 429s, lock waits, confirmed throughput and total retained bytes. |

No trial should expand on the current evidence. The 100 ms case improved sharply while the 20 ms case regressed. Resolve the short-path regression and agree on the treatment of requests still in flight at cutoff before changing performance criteria.

## Open questions and related records

Track this proposal in [the delivery RFC issue](https://github.com/antgroup/ai-vision/issues/615). Related discussions cover [capacity errors](https://github.com/antgroup/ai-vision/issues/585), [outline reuse](https://github.com/antgroup/ai-vision/issues/586) and [on-demand messages](https://github.com/antgroup/ai-vision/issues/587).

1. Which producer identity can distinguish intentional rewrites from retries, and how long can a delivery be replayed?
2. Where should an older provider split work, and when should it require atomicity?
3. Should steady throughput and a bounded drain supplement the fixed cutoff? Which ordinary P99 tolerance is acceptable across repeated runs?
