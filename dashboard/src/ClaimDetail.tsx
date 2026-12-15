import { useState } from "react";
import { LIVE_REFRESH_MS, useResource } from "./api";
import type { Claim, Decision } from "./api";
import { date, money, words } from "./format";
import { LoadState, Status } from "./presentation";
import { ActivityPanel, SignOff } from "./ClaimActions";

const outcomes: Record<Decision["outcome"], string> = {
  approve: "Approved",
  decline: "Declined",
  refer: "Referred",
};

function DecisionPanel({
  claim,
  onSignOffChange,
}: Readonly<{ claim: Claim; onSignOffChange: () => void }>) {
  const { decision, payment, sign_off: signOff } = claim;
  return (
    <section className="panel decision" aria-labelledby="decision">
      <h2 id="decision">Agent decision</h2>
      {decision ? (
        <>
          <p className="outcome">{outcomes[decision.outcome]}</p>
          <p>{decision.explanation}</p>
          <p className="policy-cite">
            Policy section {decision.policy_section}
          </p>
          {decision.approved_amount_cents !== null && (
            <dl className="facts payment">
              <div>
                <dt>Approved payout</dt>
                <dd className="money">
                  {money(decision.approved_amount_cents / 100)}
                </dd>
              </div>
              <div>
                <dt>Simulated payment</dt>
                <dd className={payment ? "money" : undefined}>
                  {payment ? money(payment.amount_cents / 100) : "Unpaid"}
                </dd>
              </div>
              {signOff && (
                <div>
                  <dt>Signed off by</dt>
                  <dd>{signOff.name}</dd>
                </div>
              )}
            </dl>
          )}
        </>
      ) : (
        <p className="muted">No decision recorded.</p>
      )}
      {claim.status === "waiting_for_sign_off" && (
        <SignOff claimId={claim.claim_id} onChange={onSignOffChange} />
      )}
    </section>
  );
}

function ClaimEvidence({ claim }: Readonly<{ claim: Claim }>) {
  return (
    <section className="panel" aria-labelledby="evidence">
      <h2 id="evidence">Claim and evidence</h2>
      <dl className="facts">
        <div>
          <dt>Claim type</dt>
          <dd className="capitalize">{words(claim.claim_type)}</dd>
        </div>
        <div>
          <dt>Incident date</dt>
          <dd>{date(claim.incident_date)}</dd>
        </div>
        <div>
          <dt>Incident location</dt>
          <dd>{claim.incident_location}</dd>
        </div>
        <div>
          <dt>Filed on</dt>
          <dd>{date(claim.submitted_on)}</dd>
        </div>
      </dl>
      <h3>Customer’s account</h3>
      <p>{claim.story}</p>
      <h3>Claimed items</h3>
      <ul className="line-items">
        {claim.items.map((item) => (
          <li key={item.description}>
            <span>
              {item.description}
              <small className="muted">{words(item.category)}</small>
            </span>
            <span className="money">{money(item.amount)}</span>
          </li>
        ))}
      </ul>
      <h3>Supporting documents</h3>
      {claim.documents.length ? (
        <ul className="evidence-list">
          {claim.documents.map((document) => (
            <li key={document.name}>
              <details>
                <summary>{document.name}</summary>
                <small className="muted capitalize">
                  {words(document.type)}
                </small>
                <p>{document.content}</p>
              </details>
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">No supporting documents.</p>
      )}
    </section>
  );
}

const limits = [
  ["trip_cancellation_max", "Trip cancellation and interruption"],
  ["trip_delay_max", "Trip delay"],
  ["baggage_delay_max", "Baggage delay"],
  ["baggage_max", "Baggage and personal effects"],
  ["per_item_limit", "Per item"],
  ["passport_max", "Passport and travel documents"],
  ["emergency_medical_max", "Emergency medical"],
  ["deductible", "Deductible"],
] as const;

function PolicyPanel({ claim }: Readonly<{ claim: Claim }>) {
  const { policy, plan } = claim;
  return (
    <section className="panel" aria-labelledby="policy">
      <h2 id="policy">Policy</h2>
      <p className="policy-name">{plan.name}</p>
      <p className="identifier">{claim.policy_id}</p>
      <dl className="facts policy-facts">
        <div>
          <dt>Status</dt>
          <dd className="capitalize">{policy.status}</dd>
        </div>
        <div>
          <dt>Purchased</dt>
          <dd>{date(policy.purchased_on)}</dd>
        </div>
        <div>
          <dt>Destination</dt>
          <dd>{policy.trip.destination}</dd>
        </div>
        <div>
          <dt>Trip dates</dt>
          <dd>
            {date(policy.trip.departs_on)} to {date(policy.trip.returns_on)}
          </dd>
        </div>
        <div>
          <dt>Trip cost</dt>
          <dd className="money">{money(policy.trip.trip_cost)}</dd>
        </div>
        <div>
          <dt>Travelers</dt>
          <dd>{policy.travelers.join(", ")}</dd>
        </div>
        <div>
          <dt>Sold through</dt>
          <dd>{policy.sold_through}</dd>
        </div>
      </dl>
      <details className="plan-terms">
        <summary>Plan limits and waiting periods</summary>
        <dl className="terms">
          {limits.map(([key, label]) => (
            <div key={key}>
              <dt>{label}</dt>
              <dd className="money">{money(plan[key])}</dd>
            </div>
          ))}
          <div>
            <dt>Trip delay wait</dt>
            <dd>{plan.trip_delay_waiting_hours} hours</dd>
          </div>
          <div>
            <dt>Baggage delay wait</dt>
            <dd>{plan.baggage_delay_waiting_hours} hours</dd>
          </div>
        </dl>
      </details>
      <h3>Add-ons</h3>
      {claim.add_ons.length ? (
        <dl className="add-ons">
          {claim.add_ons.map((addOn) => (
            <div key={addOn.add_on}>
              <dt>{addOn.name}</dt>
              <dd>{addOn.effect}</dd>
              {addOn.electronics_per_item_limit !== undefined && (
                <dd className="money">
                  {money(addOn.electronics_per_item_limit)} per item
                </dd>
              )}
            </div>
          ))}
        </dl>
      ) : (
        <p className="muted">No add-ons.</p>
      )}
    </section>
  );
}

function HistoryPanel({ claim }: Readonly<{ claim: Claim }>) {
  return (
    <section className="panel" aria-labelledby="history">
      <h2 id="history">Claim history</h2>
      <p>
        {claim.customer_name}{" "}
        <span className="identifier">{claim.customer_id}</span>
      </p>
      {claim.previous_claims.length ? (
        <ul className="history-list">
          {claim.previous_claims.map((previous) => (
            <li key={previous.claim_id}>
              <strong>{previous.summary}</strong>
              <p className="identifier">{previous.claim_id}</p>
              <dl className="facts">
                <div>
                  <dt>Claim type</dt>
                  <dd className="capitalize">{words(previous.claim_type)}</dd>
                </div>
                <div>
                  <dt>Incident</dt>
                  <dd>{date(previous.incident_date)}</dd>
                </div>
                <div>
                  <dt>Filed</dt>
                  <dd>{date(previous.filed_on)}</dd>
                </div>
                <div>
                  <dt>Outcome</dt>
                  <dd className="capitalize">{previous.outcome}</dd>
                </div>
                <div>
                  <dt>Paid</dt>
                  <dd className="money">{money(previous.amount_paid)}</dd>
                </div>
              </dl>
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">No previous claims.</p>
      )}
    </section>
  );
}

export function ClaimDetail({ claimId }: Readonly<{ claimId: string }>) {
  const [version, setVersion] = useState(0);
  const resource = useResource<Claim>(
    `/api/claims/${encodeURIComponent(claimId)}`,
    { pollMs: LIVE_REFRESH_MS, version },
  );

  function refreshClaim() {
    setVersion((previous) => previous + 1);
  }

  return (
    <>
      <a className="back" href="/">
        ← Claims queue
      </a>
      {resource.kind === "ready" ? (
        <>
          <header className="detail-heading">
            <div>
              <p className="identifier">{resource.data.claim_id}</p>
              <h1>{resource.data.summary}</h1>
              <p className="muted">{resource.data.customer_name}</p>
            </div>
            <div className="claim-total">
              <Status value={resource.data.status} />
              <span className="money">
                {money(resource.data.amount_claimed)}
              </span>
              <span className="muted">Amount claimed</span>
            </div>
          </header>
          <div className="detail-layout">
            <div className="detail-column">
              <DecisionPanel
                claim={resource.data}
                onSignOffChange={refreshClaim}
              />
              <ActivityPanel claimId={claimId} />
              <ClaimEvidence claim={resource.data} />
            </div>
            <div className="detail-column">
              <PolicyPanel claim={resource.data} />
              <HistoryPanel claim={resource.data} />
            </div>
          </div>
        </>
      ) : (
        <LoadState kind={resource.kind} name="Claim" />
      )}
    </>
  );
}
