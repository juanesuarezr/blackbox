# Guarantees

BLACKBOX is a client. It controls when it sends a request, and not what the network and the provider do
with it. So every guarantee has a precondition. How it works inside is in
[architecture.md](architecture.md).

## What holds, and when

| Guarantee | Precondition |
|---|---|
| No write is sent before its intention is committed in Postgres | The write is a tool with `effect="write"` |
| A write with a saved outcome is not sent again by a replay | The journal survives, and the agent and tool keep their names |
| **Idempotent provider:** one effect per business key | The provider honours its keys, and `key_retention` is shorter than it keeps them |
| **Queryable provider:** no duplicate after a crash or a lost answer | `lookup` is right, every request shows up within `settles_within`, and no worker freezes before it sends |
| **Opaque provider:** an action in doubt is not sent again | A person has not said that it did not happen |
| Two runs with the same business key act once | The same as the row of its provider, and both use the same tool name and database |
| Two workers do not write to the journal of one run | None: the database refuses the old one |
| A saved decision or model answer does not change on replay | The code outside wrapped calls is deterministic. If not, the run stops as `NONDETERMINISTIC` when a call differs |
| A denied call is not sent | The policy has a rule for it. Without a matching rule, a call is allowed |

"Once" here means one effect per key. It never covers a request that the provider or the network
repeats without deduplicating.

## Every way we know to get a duplicate

### With any provider, idempotent ones included

- **The key is not the business action.** Without `key`, it is the run and the position of the call: a
  second run, or an agent that asks twice, acts again. A key with a timestamp or an id invented by the
  model has the same problem. The SDK warns only when there is no key.
- **Another identity.** Keys belong to a tool name and a database schema. Rename the function, or use
  another schema, and the old keys are forgotten.
- **Lost journal.** A restored backup, deleted rows, or a failover to a replica that missed the last
  commits forgets intentions and outcomes. Use synchronous replication if you fail over.
- **Work outside a tool.** A direct call is repeated by every replay. One inside `step()`, or in a tool
  declared as a read, is repeated after a crash or an error.
- **Two writes in one tool.** An error is taken to describe the whole call. If the first write works and
  the second is refused, the call counts as failed, and a retry repeats the first. Make them two tools.
- **An error that lies.** A refused connection, a 429, or a 4xx other than 408, 409 and 425, raised by
  httpx, is taken as proof that nothing happened. If a provider or a gateway answers that after acting,
  a retry acts again. After a rejection the next attempt has a new idempotency key, so the provider cannot
  recognize it either.
- **An expired key.** `key_retention` counts from the first send. A resend just before it ends can arrive
  after the provider forgot the key. Declare less than the provider keeps it, by at least the longest
  time a request can take to arrive.
- **A wrong declaration.** `idempotent=True` for a provider that does not deduplicate resends blindly.

### Without idempotency

- **A freeze between the intention and the send.** A paused process, virtual machine or container cannot
  renew its lease. With a queryable provider, another worker takes the run, finds no payment and pays. Then the first one wakes up
  and sends. The same happens if the request was sent but takes effect only after the freeze. A lease
  protects the journal. It cannot call back a request.
- **A late arrival.** `settles_within` counts from just before the call. If the request takes effect
  after it, "not found" was wrong and the action was sent again. Declare the longest time the call can
  take plus the longest time its effect takes to be visible, with a margin.
- **A lookup that is wrong.** It must raise if it cannot tell. One that returns `None` on an error, reads
  a stale replica or searches by another key causes a second send.
- **Delivery twice by the network.** A proxy or a load balancer repeats the request. BLACKBOX sent it once
  and cannot see it.
- **A client that retries by itself.** Many HTTP clients and provider SDKs do. Turn it off in tools that
  write.

### When a person answers

- **"It did not happen", and it did.** The action is sent again. Look in the provider's own records, and
  consider that the request may still be on its way or its worker frozen.

## Other wrong outcomes, without a duplicate

- **"It did happen", and it did not.** The action is never sent, and the agent continues with the result
  that the person typed.
- **A key that is too broad.** Two different purchases with one key are one payment. If the arguments
  differ, BLACKBOX asks a person. If they are equal, the second gets the result of the first.
- **An invented but plausible answer** of a model or a provider passes, if its form and the policy allow it.

## When it stops

A stop is an outcome, not a failure of the guarantee:

- The outcome is unknown and the provider is opaque, the action has not appeared and there is no
  `settles_within`, the lookup failed 5 times, or 5 sends left it unknown.
- The resend is denied by the policy.
- A key is reused with other arguments.

It recognizes only the errors of httpx. An exception of any other client is unknown. That is safe, but an
opaque provider then needs a person more often.

## Security

There is no authentication. Whoever reaches the dashboard can approve calls, and `approved_by` is only
the name they typed. It listens on `127.0.0.1`; keep it there. The input of a run, the results and the
model messages are stored as text in Postgres. `redact` hides chosen tool arguments, but not the same
values in the input or the result of the run. Code of the agent can always go around the SDK.
