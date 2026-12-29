type SafetyCheck = {
  verdict: string
  code: string
  explanation: string
  evidence_ids: string[]
}
type Replay = {
  result: string
  reason: string
  candidate: Record<string, unknown> | null
}
export type ComparableCandidate = {
  candidate_id: string
  component: string
  change: string
  blockers: string[]
  risk: string
  replay: Replay | null
  safety?: { checks: Record<string, SafetyCheck> } | null
}

const fmt = (s: string) => s.replaceAll('_', ' ')

function replayNumbers(c: ComparableCandidate): string {
  const entries = c.replay?.candidate ? Object.entries(c.replay.candidate) : []
  if (entries.length === 0) return 'Unavailable'
  const names: Record<string, string> = {
    drain_s: 'Clearance (s)',
    backlog: 'Left waiting',
    peak_overload_per_s: 'Over capacity /s',
    min_headroom_per_s: 'Spare /s',
    rows: 'Rows',
    duplicates: 'Duplicates',
    unresolved: 'Unresolved',
    tested: 'Tested',
  }
  const keyMetrics = entries.filter(([k]) => k in names)
  if (keyMetrics.length)
    return keyMetrics
      .map(
        ([k, v]) =>
          names[k] +
          ': ' +
          (typeof v === 'number'
            ? v.toLocaleString(undefined, { maximumFractionDigits: 2 })
            : (v ?? 'Unavailable')),
      )
      .join(' · ')
  return entries
    .filter(([, v]) => typeof v !== 'object')
    .map(([k, v]) => `${fmt(k)}: ${v}`)
    .join(' · ')
}

function gateVerdicts(c: ComparableCandidate): string {
  const entries = c.safety?.checks ? Object.entries(c.safety.checks) : []
  if (entries.length === 0) return 'Unavailable'
  return entries
    .map(([gate, check]) => `${fmt(gate)}: ${fmt(check.verdict)}`)
    .join(' · ')
}

export default function Compare({
  candidates,
  selectedId,
}: {
  candidates: ComparableCandidate[]
  selectedId: string | null
}) {
  if (candidates.length < 2 || candidates.length > 3) return null

  const rows: { label: string; value: (c: ComparableCandidate) => string }[] = [
    { label: 'Change', value: (c) => c.change || 'Unavailable' },
    { label: 'Component', value: (c) => c.component || 'Unavailable' },
    {
      label: 'Replay result',
      value: (c) => (c.replay?.result ? fmt(c.replay.result) : 'Unavailable'),
    },
    { label: 'Replay numbers', value: replayNumbers },
    { label: 'Safety gates', value: gateVerdicts },
    {
      label: 'Disqualifying reason',
      value: (c) => (c.blockers.length > 0 ? c.blockers[0] : 'None'),
    },
    { label: 'Risk', value: (c) => c.risk || 'Unavailable' },
  ]

  return (
    <section className="compareWrap" aria-label="Candidate comparison">
      <h3>Candidate comparison</h3>
      <table className="compareTable">
        <thead>
          <tr>
            <th scope="col">Field</th>
            {candidates.map((c) => {
              const isSelected =
                selectedId !== null && c.candidate_id === selectedId
              return (
                <th
                  key={c.candidate_id}
                  scope="col"
                  className={isSelected ? 'pickedCol' : undefined}
                >
                  {fmt(c.candidate_id)}
                  {isSelected && <span className="selectedTag">Selected</span>}
                </th>
              )
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.label}>
              <th scope="row">{row.label}</th>
              {candidates.map((c) => (
                <td key={c.candidate_id}>{row.value(c)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}
