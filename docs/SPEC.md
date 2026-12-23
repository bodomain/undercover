# The claims pilot

From the head of claims operations at UnderCover Travel Insurance.

## How claims work today

UnderCover sells travel insurance on three plans: Economy, Premium and First. Our three claims handlers work through a queue of claims by hand. For each claim, a handler reads the customer's story and documents and checks them against the policy and our policy wording. Then they approve the claim with a payout, decline it or refer it. A claim is referred when it needs someone's judgment or more information, as the claims manual explains.

## The pilot

We want an AI agent, the UnderCover Agent, to work the queue the way a handler does. For each claim it should:

- read the claim, the customer's policy and claim history, and the sections of the policy wording and the claims manual it needs
- approve, decline or refer the claim
- work out the payout when it approves
- explain the decision in two or three sentences, along with the relevant section of the policy

Our goal is to handle claims straight through, as accurately as our handlers do.

## Working the queue on its own

Handlers start a dispatch from the queue and choose how many claim agents work at once, from 1 to 25. The dispatcher takes waiting and recoverable claims in submission order and builds its summary from the claim records. A single named claim can still be worked from the command line.

- Each claim has its own saved progress and records its work on the claim. An approval within the limit can be paid right away. An approval over the limit waits for sign-off, then its agent picks it back up and pays it.
- A claim agent looks up the sections of the policy wording and claims manual it needs and works out a payout with our payout rules.
- A rate limit or timeout retries on the same saved attempt. If it still cannot finish, the next dispatch can continue it. Another error returns the claim to waiting for one more attempt in the same dispatch. A second failed attempt leaves it for a handler.
- A dispatch or evaluation runs one at a time. Evaluations use copies of the selected claims, while handlers can continue to review and sign off queue claims.

## What the team needs to see

- The queue and each claim's status, decision, payment and reasons. The claim page shows the agent's steps, sections read and failed attempts.
- The dispatch's claims and their progress, along with approved, declined and referred counts, held payouts, and claims that need more work. The panel shows estimated model cost and run time.
- A Scoreboard for starting evaluations, seeing their scores and comparing the agent's decisions and payouts with the handlers' on each copy.
- The claim agent's instructions, read only.

## Rules

- A payout over $1,000 needs a handler's sign-off. The agent can approve such a claim, but the payment waits until a handler signs off. The system must block the payment until then, even if the agent tries to pay.
- Decisions follow the policy wording and the claims manual. The wording comes first, and the manual says how to read it.
- Our handlers' own decisions on these claims are in `data/evals/`. We use them to check the agent's work. The agent must never see them.
- Amounts are in US dollars.

## Our records

Everything is in `data/`, described in `data/README.md`: the claims queue, the policies, the customers, the plans, the handlers, the policy wording and the claims manual. The held-out claims in `data/evals/` are for checking the agent later and stay out of the queue.

## Not for now

- No sign-in. Everyone who uses the screens sees everything.
- No real payments.
- No messages to customers.