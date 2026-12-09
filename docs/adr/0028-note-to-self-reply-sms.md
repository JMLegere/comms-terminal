# The capture agent answers a Note to self by SMS (second exception to "Nothing sends from an agent")

Status: proposed (2026-12-09). Extends ADR 0026. Builds on ADR 0024.

Jeremy wants to tell Comms Terminal what he needs to remember from his phone, by texting the Work number from his own mobile (a Note to self). Calls and voicemails are left out for now (Jeremy, 2026-12-09): Quo has never delivered a Call transcript. The 2-hourly promise-capture run turns each item into a Promise, with his words as the Origin, and must tell him what it recorded, which time it inferred, and any question it has. A Reply Draft he sends from the console would never reach him on the phone, which is the point.

Decision:

- After a run that handled any Note to self, the agent hands one reply text to the Service, and the Service sends it from the Work number to the mobile set by `comms-terminal alerts --mobile`. One SMS per run, covering every change and question from that run.
- The Service refuses any other destination. Agents still never message anyone else, and still never send a Draft.
- Only Activities from that mobile count as a Note to self; anything else on the Work number is an ordinary Text or Phone call.

## Considered Options

- **Reply Draft that Jeremy sends.** Keeps the rule whole, but the answer never reaches his phone.
- **No reply.** Silent; an inferred time or a misread item stays wrong until he looks at the console.

## Consequences

- With alerts off (no mobile set), no Activity is a Note to self and nothing replies.
- Replies arrive up to 2 hours after the Note to self, at the capture run's cadence.
