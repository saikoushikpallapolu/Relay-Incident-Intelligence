import {
  Activity,
  TrendingUp,
  BatteryLow,
  Layers,
  CircleCheck,
  CircleX,
  CircleHelp,
} from 'lucide-react'

type Trial = {
  status: 'passed' | 'failed' | 'unavailable'
  drain_s: number | null
  backlog: number | null
  overload_per_s: number | null
  failed_checks: string[]
}
type Case = {
  id: string
  label: string
  duration_s: number
  added_arrivals_per_s: number
  lost_capacity_per_s: number
}
export type QueueStressStudy = {
  window_s: number
  cases: Case[]
  options: {
    candidate_id: string
    trials: Record<string, Trial>
    probes: { lost_capacity_per_s: number; outcome: Trial }[]
    worst_regret_s: number | null
    blocked_by: string | null
  }[]
  regret_baseline_s: Record<string, number>
  eligible_count: number
  complete: boolean
}

const number = (value: number) =>
  value.toLocaleString(undefined, { maximumFractionDigits: 2 })
function TrialCell({ trial }: { trial: Trial }) {
  if (trial.status === 'unavailable')
    return (
      <span>
        <CircleHelp aria-hidden="true" /> Unavailable
      </span>
    )
  if (trial.status === 'failed')
    return (
      <span className="alarm">
        <CircleX aria-hidden="true" /> Blocked
        {trial.overload_per_s != null && trial.overload_per_s > 0 ? (
          <small>
            {number(trial.overload_per_s)} records/sec over capacity
          </small>
        ) : trial.backlog != null && trial.backlog > 0 ? (
          <small>{number(trial.backlog)} still waiting</small>
        ) : null}
      </span>
    )
  return (
    <span className="safe">
      <CircleCheck aria-hidden="true" /> {trial.drain_s ?? '—'} sec
    </span>
  )
}

export default function QueueStress({
  study,
  names,
  selectedId,
}: {
  study: QueueStressStudy
  names: Record<string, string>
  selectedId: string | null
}) {
  const byId = new Map(
    study.options.map((option) => [option.candidate_id, option]),
  )
  const rows = Object.keys(names).flatMap((id) => {
    const option = byId.get(id)
    return option ? [option] : []
  })
  const chosen = study.options.find(
    (option) => option.candidate_id === selectedId,
  )
  const fastFailure = study.options.find(
    (option) =>
      option.blocked_by &&
      option.blocked_by !== 'normal' &&
      option.trials.normal.status === 'passed',
  )
  return (
    <section className="queueStress" aria-labelledby="queue-stress-title">
      <h3 id="queue-stress-title">What if conditions change?</h3>
      {fastFailure && (
        <p>
          <b>{names[fastFailure.candidate_id]}</b> clears the queue in the
          normal replay and fails when conditions change.
        </p>
      )}
      <div
        className="stressScroll"
        role="region"
        aria-label="Stress test results"
        tabIndex={0}
      >
        <table>
          <thead>
            <tr>
              <th scope="col">Recovery option</th>
              {study.cases.map((item) => (
                <th scope="col" key={item.id}>
                  <div className="stressSymbol">
                    {item.id === 'normal' ? (
                      <Activity />
                    ) : item.id === 'burst' ? (
                      <TrendingUp />
                    ) : item.id === 'dip' ? (
                      <BatteryLow />
                    ) : (
                      <Layers />
                    )}
                  </div>
                  {item.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((option) => (
              <tr
                key={option.candidate_id}
                className={
                  option.candidate_id === selectedId
                    ? 'stressRecommended'
                    : undefined
                }
              >
                <th scope="row">
                  {names[option.candidate_id]}
                  <small>
                    {
                      study.cases.filter(
                        (x) => option.trials[x.id].status === 'passed',
                      ).length
                    }{' '}
                    / {study.cases.length} passed
                  </small>
                </th>
                {study.cases.map((item) => (
                  <td
                    key={item.id}
                    data-outcome={option.trials[item.id].status}
                  >
                    <TrialCell trial={option.trials[item.id]} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {chosen?.worst_regret_s != null ? (
        <p>
          <b>{names[chosen.candidate_id]}</b> passed every required scenario.
          Its largest delay versus the fastest safe option in each scenario was{' '}
          <b>{chosen.worst_regret_s} sec</b> (minimax regret).
        </p>
      ) : !study.complete ? (
        <p>Required measurements are incomplete. Approval stays locked.</p>
      ) : study.eligible_count === 0 ? (
        <p>No option passed all required scenarios.</p>
      ) : null}
      <details>
        <summary>
          Scenario inputs and how close each option came to failing
        </summary>
        <p>
          Each case starts with the same backlog and runs for {study.window_s}{' '}
          seconds. These are synthetic workloads.
        </p>
        <ul>
          {study.cases.slice(1).map((item) => (
            <li key={item.id}>
              {item.label} · first {item.duration_s}s
              {item.added_arrivals_per_s > 0 &&
                ' · ' +
                  number(item.added_arrivals_per_s) +
                  ' extra arrivals/sec'}
              {item.lost_capacity_per_s > 0 &&
                ' · ' +
                  number(item.lost_capacity_per_s) +
                  ' fewer records/sec of capacity'}
            </li>
          ))}
        </ul>
        {study.options
          .filter((option) => option.probes.length)
          .map((option) => {
            const firstFailure = option.probes
              .filter((probe) => probe.outcome.status === 'failed')
              .sort((a, b) => a.lost_capacity_per_s - b.lost_capacity_per_s)[0]
            return (
              <p key={option.candidate_id}>
                <b>{names[option.candidate_id]}</b> ·{' '}
                {firstFailure
                  ? 'Smallest tested capacity loss that failed was ' +
                    number(firstFailure.lost_capacity_per_s) +
                    ' records/sec.'
                  : option.probes.some(
                        (probe) => probe.outcome.status === 'unavailable',
                      )
                    ? 'Boundary search timed out.'
                    : 'No failure found within the search range.'}
              </p>
            )
          })}
      </details>
    </section>
  )
}
