import {
  ArrowRight,
  CircleCheck,
  CircleHelp,
  CircleX,
  LockKeyhole,
  ShieldCheck,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Journey, Recovery, Outcome } from './Recovery'
import type { QueueStressStudy } from './QueueStress'
import './approval.css'

type Version = {
  plan_id: string
  version: number
  review_state: string
  status: string
}
type SafetyCheck = {
  verdict: string
  code: string
  explanation: string
  evidence_ids: string[]
}
type Safety = {
  verdict: string
  valid_until: string | null
  checks: Record<string, SafetyCheck>
  hazards: Record<
    string,
    { severity: string; likelihood: string; band: string; explanation: string }
  >
  impact: {
    measurements?: {
      node_id: string
      metric: string
      unit: string
      evidence_id: string
      value: number
    }[]
    observed_nodes: string[]
    potential: { node_id: string; path: string[]; evidence_ids: string[] }[]
    leads: unknown[]
  }
  challenge: { result: string; window: string; fixture: string } | null
  ranking_notes: string[]
}
type Metrics = Record<string, unknown> & { series?: [number, number][] }
export type Candidate = {
  safety?: Safety | null
  candidate_id: string
  component: string
  change: string
  prerequisite: string
  blockers: string[]
  evidence_ids: string[]
  impact: string
  risk: string
  rollback: string
  validation: string
  replay: null | {
    result: string
    reason: string
    candidate: Metrics | null
    baseline?: Metrics
    fixture_hash?: string
    window?: string
    limitations?: string[]
  }
  parameters?: Record<string, number>
  verified?: boolean
  diff?: {
    path: string
    revision: string
    before: string
    after: string
    reverse: string
    rationale: string
  }
}
type Decision = {
  decision_id?: string
  action: string
  comment?: string
  revision_job_id?: string
}
export type Plan = Version & {
  approval_hold?: string
  parent_plan_id?: string
  package_sha256: string
  decisions: Decision[]
  package?: {
    stress_study?: QueueStressStudy | null
    combined_replay?: {
      trials: { delay_s: number; result: string; metrics?: Metrics }[]
    }
    diagnoses?: { cause?: string; confidence: string; path: string[] }[]
    prior_objections?: {
      candidate_id: string
      gate: string
      resolution: string
      version: number
    }[]
    summary: string
    verified_by_server: boolean
    constraints: string[]
    candidates: Candidate[]
    selected_candidate_id: string | null
    gates: Record<string, string>
    sequence: string[]
    evidence_requests: string[]
    trace: {
      node: string
      candidate_id?: string
      check?: string
      evidence_ids?: string[]
      reason: string
      result: string
      duration_ms: number
    }[]
    usage: {
      mode: string
      attempts?: { status: string; candidate_id?: string; check?: string }[]
      total_model_calls: number
    }
  }
}
class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}
async function call<T>(
  url: string,
  body?: unknown,
  token?: string,
): Promise<T> {
  const res = await fetch('/api/' + url, {
    ...(body ? { method: 'POST', body: JSON.stringify(body) } : {}),
    headers: {
      ...(body ? { 'Content-Type': 'application/json' } : {}),
      ...(token ? { Authorization: 'Bearer ' + token } : {}),
    },
    redirect: 'error',
  })
  const data = await res.json()
  if (!res.ok)
    throw new ApiError(
      res.status,
      data.detail || 'Review unavailable. Refresh the incident.',
    )
  return data
}
const label = (s: string) => s.replaceAll('_', ' ')
export default function Approval({
  incident,
  jump,
  token,
  live,
}: {
  incident: string
  jump: (id: string) => void
  token?: string
  live?: boolean
}) {
  const api = <T,>(url: string, body?: unknown) => call<T>(url, body, token)
  const [old, setOld] = useState<Plan>()
  const [limit, setLimit] = useState('')
  const lastSubmission = useRef({ body: '', key: '' })
  const route = 'runs/' + incident + '/plans'
  const [versions, setVersions] = useState<Version[]>([])
  const [plan, setPlan] = useState<Plan>()
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [constraint, setConstraint] = useState('')
  const [note, setNote] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [clock, setClock] = useState(Date.now)
  const inFlight = useRef(false)
  useEffect(() => {
    const timer = window.setInterval(() => setClock(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])
  useEffect(() => {
    let active = true
    async function load() {
      const { versions: list } = await call<{ versions: Version[] }>(
        route,
        undefined,
        token,
      )
      const last = list.at(-1)
      const target = last ?? (await call<Version>(route, {}, token))
      const current = await call<Plan>(
        'plans/' + target.plan_id,
        undefined,
        token,
      )
      if (active) {
        setVersions(last ? list : [target])
        setPlan(current)
      }
    }
    load()
      .catch((e) => {
        if (active) setError(e.message)
      })
      .finally(() => {
        if (active) setBusy(false)
      })
    return () => {
      active = false
    }
  }, [route, refresh, token])
  async function act(fn: () => Promise<void>) {
    if (inFlight.current) return
    inFlight.current = true
    setBusy(true)
    setError('')
    try {
      await fn()
      setNote('')
      setConstraint('')
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        setError(
          'This package changed. Refresh to load the latest version. ' +
            e.message,
        )
        setRefresh((v) => v + 1)
      } else setError(e instanceof Error ? e.message : 'Review unavailable.')
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }
  useEffect(() => {
    if (!plan?.parent_plan_id) return
    let active = true
    call<Plan>('plans/' + plan.parent_plan_id, undefined, token)
      .then((v) => {
        if (active) setOld(v)
      })
      .catch(() => {
        if (active) setOld(undefined)
      })
    return () => {
      active = false
    }
  }, [plan?.parent_plan_id, token])
  useEffect(() => {
    if (
      !live ||
      !plan?.plan_id ||
      plan.review_state !== 'pending_review' ||
      plan.approval_hold ||
      busy
    )
      return
    let active = true
    const timer = setInterval(() => {
      call<Plan>('plans/' + plan.plan_id, undefined, token)
        .then((v) => {
          if (active) setPlan(v)
        })
        .catch(() => {
          if (active)
            setError('Live checks unavailable. Refresh before reviewing.')
        })
    }, 5000)
    return () => {
      active = false
      clearInterval(timer)
    }
  }, [
    live,
    token,
    plan?.plan_id,
    plan?.approval_hold,
    plan?.review_state,
    busy,
  ])
  const retry = () => {
    setBusy(true)
    setError('')
    setRefresh((v) => v + 1)
  }
  if (!plan?.package)
    return (
      <section className="card">
        {busy ? 'Checking proposal…' : error || 'Planning is still pending.'}{' '}
        {!busy && (
          <button className="outline" onClick={retry}>
            Refresh plan
          </button>
        )}
      </section>
    )
  const p = plan.package
  const path = 'plans/' + plan.plan_id
  const latest = versions.at(-1)?.plan_id === plan.plan_id
  const pending =
    latest && plan.review_state === 'pending_review' && plan.status !== 'closed'
  const selected = p.candidates.find(
    (candidate) => candidate.candidate_id === p.selected_candidate_id,
  )
  const expired =
    !!selected?.safety?.valid_until &&
    Date.parse(selected.safety.valid_until) <= clock
  const ready =
    plan.status === 'ready' &&
    p.verified_by_server &&
    !expired &&
    !plan.approval_hold &&
    !error
  const hasProposal = plan.status === 'ready' && !!p.selected_candidate_id
  const heading = plan.approval_hold
    ? 'Historical proposal'
    : plan.status === 'closed'
      ? 'No change needed'
      : plan.status === 'blocked'
        ? 'Change withheld'
        : ready
          ? 'Recommended change'
          : 'More evidence needed'
  const withheldItems =
    plan.status === 'blocked'
      ? Array.from(
          new Set([
            ...p.evidence_requests,
            ...p.candidates.flatMap((c) =>
              c.blockers.filter((b) => !b.includes(' · ')),
            ),
          ]),
        )
      : plan.status === 'needs_evidence'
        ? p.evidence_requests
        : []
  const fixedQuotaReplay = p.constraints.includes('fixed_quota')
    ? p.candidates.find(
        (c) =>
          c.candidate_id === 'quota-hold' &&
          Number(c.replay?.candidate?.backlog) > 0,
      )
    : undefined
  const diagnosis = p.diagnoses?.[0]
  const revise = async () => {
    await api(route, { parent_plan_id: plan.plan_id })
    retry()
  }
  const decide = (action: string) =>
    act(async () => {
      const value = constraint.endsWith('=') ? constraint + limit : constraint
      const body = {
        action,
        version: plan.version,
        expected_sha256: plan.package_sha256,
        comment: note || null,
        constraints:
          action === 'request_further_investigation' && value ? [value] : [],
      }
      const signature = JSON.stringify(body)
      if (lastSubmission.current.body !== signature)
        lastSubmission.current = { body: signature, key: crypto.randomUUID() }
      try {
        await api(path + '/decisions', {
          ...body,
          idempotency_key: lastSubmission.current.key,
        })
      } catch (e) {
        if (!(e instanceof ApiError) || e.status >= 500) {
          const latest = await api<Plan>(path)
          setPlan(latest)
          if (latest.decisions.length) {
            setRefresh((v) => v + 1)
            return
          }
        }
        throw e
      }
      setPlan(await api<Plan>(path))
      if (action === 'request_further_investigation') await revise()
    })
  return (
    <div className="reviewGrid">
      <section className="card">
        <div className="line">
          <span className="kicker">Remediation</span>
          {hasProposal && (
            <span className="proposalBadge">PROPOSED, NOT APPLIED</span>
          )}
          <select
            aria-label="Package version"
            disabled={busy}
            value={plan.plan_id}
            onChange={(e) => {
              const id = e.target.value
              void act(async () => setPlan(await api<Plan>('plans/' + id)))
            }}
          >
            {versions.map((v) => (
              <option key={v.plan_id} value={v.plan_id}>
                Version {v.version} · {label(v.status)}
              </option>
            ))}
          </select>
        </div>
        <h2 className="planHeading">{heading}</h2>
        <Outcome p={p} active={!!(latest && ready && pending)} />
        {diagnosis?.cause && (
          <section className="recoveryStory" aria-label="What went wrong">
            <h3>What went wrong</h3>
            <p>{diagnosis.cause}</p>
            {diagnosis.path.length > 0 && (
              <ol aria-label="Affected system path">
                {diagnosis.path.map((node, index) => (
                  <li key={node + index}>
                    {index > 0 && <ArrowRight aria-hidden="true" size={15} />}
                    <span>{node.replaceAll('-', ' ')}</span>
                  </li>
                ))}
              </ol>
            )}
          </section>
        )}
        {old?.package && old.plan_id === plan.parent_plan_id && (
          <div className="choiceGrid revision">
            {[old, plan].map((v) => (
              <div key={v.plan_id}>
                <b>
                  Version {v.version} · {label(v.status)}
                </b>
                <p>
                  {v.package?.constraints.map(label).join(', ') ||
                    'Original constraints'}
                </p>
                {v.package?.candidates[0]?.change || v.package?.summary}
                <p>
                  {v.package?.candidates.length} options ·{' '}
                  {v.package?.candidates[0]?.evidence_ids.join(', ')}
                </p>
              </div>
            ))}
          </div>
        )}
        {!!p.prior_objections?.length && (
          <details>
            <summary>Previous objections · {p.prior_objections.length}</summary>
            {p.prior_objections.map((o, i) => (
              <p key={i}>
                {label(o.candidate_id)} · {label(o.gate)} ·{' '}
                {label(o.resolution)}
              </p>
            ))}
          </details>
        )}
        <p>
          {fixedQuotaReplay
            ? 'Keeping the current limit means work arrives faster than it can be processed.'
            : plan.approval_hold
              ? p.summary.replace(
                  'Verified proposal awaiting a human decision.',
                  'Proposal at detection time.',
                )
              : p.summary.replace(
                  /^Verified proposal awaiting a human decision\.\s*/,
                  '',
                )}
        </p>
        {p.constraints.length > 0 && (
          <p>
            <b>Reviewer constraints</b> · {p.constraints.map(label).join(', ')}
          </p>
        )}
        {p.sequence.map((step) => (
          <p key={step}>{step}</p>
        ))}
        {(plan.status === 'blocked' || plan.status === 'needs_evidence') && (
          <section
            className="withheldPanel"
            aria-label="Why this is withheld / What would unblock this"
          >
            <h3>Why approval is locked</h3>
            {fixedQuotaReplay ? (
              <p>
                {Number(
                  fixedQuotaReplay.replay?.candidate?.backlog,
                ).toLocaleString()}{' '}
                records remain waiting at the end of the simulation. Test a way
                to reduce incoming work or increase available processing.
              </p>
            ) : withheldItems.length > 0 ? (
              <ul>
                {withheldItems.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            ) : (
              <p>
                Review the safety checks for the information needed to proceed.
              </p>
            )}
          </section>
        )}
        <Recovery key={plan.plan_id} p={p} jump={jump} />
        {pending && (
          <a className="reviewNext" href="#human-review">
            {ready ? 'Go to approval' : 'See review options'} ↓
          </a>
        )}
        {(p.candidates.length > 0 || p.trace.length > 0) && (
          <details className="technicalReview">
            <summary>Technical details, evidence and rollback</summary>
            {diagnosis && (
              <p>Diagnosis confidence · {label(diagnosis.confidence)}</p>
            )}
            {p.candidates.map((c) => (
              <article
                key={c.candidate_id}
                className={
                  p.selected_candidate_id === c.candidate_id ? 'picked' : ''
                }
              >
                <strong>
                  {c.component} · {label(c.candidate_id)}
                </strong>
                <p>{c.change}</p>
                {c.diff && (
                  <details>
                    <summary>
                      Proposed edit · {c.diff.path} @ {c.diff.revision}
                    </summary>
                    <p>{c.diff.rationale}</p>
                    <pre>
                      − {c.diff.before}
                      {'\n'}+ {c.diff.after}
                      {'\n'}Undo · {c.diff.reverse}
                    </pre>
                  </details>
                )}
                <div className="actions">
                  {c.evidence_ids.map((id) => (
                    <button
                      key={id}
                      className="outline"
                      onClick={() => jump(id)}
                    >
                      {id}
                    </button>
                  ))}
                </div>
                <p>
                  <b>Isolated replay</b> ·{' '}
                  {c.replay
                    ? c.replay.result + ' — ' + c.replay.reason
                    : 'Unavailable'}
                </p>
                {c.safety?.checks.safety?.code ===
                  'INSUFFICIENT_WORKER_HEADROOM' && (
                  <p className="hold">
                    <b>Blocked by worker capacity.</b>{' '}
                    {c.safety.checks.safety.explanation}
                  </p>
                )}
                {c.blockers
                  .filter(
                    (blocker) =>
                      blocker !== c.replay?.reason &&
                      !Object.values(c.safety?.checks ?? {}).some((check) =>
                        blocker.startsWith(check.code + ' · '),
                      ),
                  )
                  .map((blocker, i) => (
                    <p key={`${blocker}-${i}`} className="hold">
                      {blocker}
                    </p>
                  ))}
                <details>
                  <summary>Risk, impact and recovery</summary>
                  {c.safety && (
                    <>
                      <h4>Change safety · {label(c.safety.verdict)}</h4>
                      {c.safety.valid_until && (
                        <p>
                          Review evidence expires{' '}
                          {new Date(c.safety.valid_until).toLocaleString()}
                        </p>
                      )}
                      {Object.entries(c.safety.checks).map(([gate, check]) => (
                        <p key={gate}>
                          <b>
                            {label(gate)} ·{' '}
                            {check.code === 'SKIPPED_AFTER_REPLAY_FAILURE'
                              ? 'Not run'
                              : label(check.verdict)}
                          </b>
                          <br />
                          {check.explanation} ({check.code})
                        </p>
                      ))}
                      <p>
                        <b>Observed affected nodes</b> ·{' '}
                        {c.safety.impact.observed_nodes.join(', ') ||
                          'No measured impact'}
                      </p>
                      {c.safety.impact.potential.map((node) => (
                        <p key={node.node_id}>
                          <b>Potential exposure</b> · {node.path.join(' → ')}
                          {node.evidence_ids.map((id) => (
                            <button
                              key={id}
                              className="outline"
                              onClick={() => jump(id)}
                            >
                              {id}
                            </button>
                          ))}
                        </p>
                      ))}
                      {c.safety.impact.leads.length > 0 && (
                        <p>
                          {c.safety.impact.leads.length} unverified dependency
                          leads
                        </p>
                      )}
                      {Object.entries(c.safety.hazards).map(
                        ([name, hazard]) => (
                          <p key={name}>
                            <b>
                              {label(name)} · {label(hazard.band)} risk
                            </b>{' '}
                            · {label(hazard.severity)} severity,{' '}
                            {label(hazard.likelihood)} likelihood.{' '}
                            {hazard.explanation}
                          </p>
                        ),
                      )}
                      <p>
                        <b>Alternate load</b> ·{' '}
                        {c.safety.challenge
                          ? c.safety.challenge.result +
                            ' · ' +
                            c.safety.challenge.fixture +
                            ' · ' +
                            c.safety.challenge.window
                          : 'Unavailable'}
                      </p>
                      {c.safety.ranking_notes.map((note) => (
                        <p key={note}>{note}</p>
                      ))}
                    </>
                  )}
                  {(
                    [
                      'prerequisite',
                      'risk',
                      'impact',
                      'validation',
                      'rollback',
                    ] as const
                  ).map((k) => (
                    <p key={k}>
                      <b>{k[0].toUpperCase() + k.slice(1)}</b> · {c[k]}
                    </p>
                  ))}
                </details>
              </article>
            ))}
            <Journey key={'trace' + plan.plan_id} p={p} />
          </details>
        )}
      </section>
      <section className="card" id="human-review">
        <div className="approvalLayout">
        <div className="approvalMeta">
        <div className={'reviewIcon ' + (ready ? 'good' : '')}>
          {ready ? <ShieldCheck size={27} /> : <LockKeyhole size={23} />}
        </div>
        <span className="kicker">Human approval</span>
        <h2>
          {!latest
            ? 'Earlier version'
            : pending
              ? ready
                ? 'Awaiting decision'
                : 'Approval locked'
              : plan.status === 'closed'
                ? 'Closed'
                : label(plan.review_state)}
        </h2>
        <p>Decisions are recorded in Relay. No change is applied.</p>
        {plan.review_state === 'approved' && (
          <p className="approvedNote">
            Approved for operator review. No changes applied.
          </p>
        )}
        {plan.approval_hold && <p className="hold">{plan.approval_hold}</p>}
        {expired && (
          <p className="hold">
            Review evidence expired. Refresh the incident before approving.
          </p>
        )}
        {Object.keys(p.gates).length > 0 && (
          <details open className="approvalChecks">
            <summary>Review checks</summary>
            <div className="safetyTiles">
              {Object.entries(p.gates).map(([gate, value]) => (
                <div className="gateLine" data-verdict={value} key={gate}>
                  <span>{label(gate)}</span>
                  <b>
                    {value === 'pass' ? (
                      <CircleCheck size={17} color="#007c67" />
                    ) : value === 'fail' ? (
                      <CircleX size={17} color="#b53523" />
                    ) : (
                      <CircleHelp size={17} />
                    )}
                    {value}
                  </b>
                </div>
              ))}
            </div>
          </details>
        )}
        {plan.decisions.map((d, i) => (
          <p key={d.decision_id ?? `${d.action}-${i}`}>
            <strong>{label(d.action)}</strong> {d.comment}
          </p>
        ))}
        </div>
        <div className="approvalControls">
        {pending && (
          <>
            <label>
              Review note
              <textarea
                maxLength={1000}
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="Required when rejecting · omit sensitive details"
              />
            </label>
            <label>
              Constraint for revision
              <select
                value={constraint}
                onChange={(e) => setConstraint(e.target.value)}
              >
                <option value="">No additional constraint</option>
                <option value="fixed_quota">Keep quota fixed</option>
                <option value="no_schema_change">No schema change</option>
                <option value="no_downtime">No downtime</option>
                <option value="max_quota_per_s=">
                  Set maximum requests per second
                </option>
                <option value="max_cost=">Set a cost ceiling</option>
                {Array.from(new Set(p.candidates.map((c) => c.component))).map(
                  (c) => (
                    <option key={c} value={'protect=' + c}>
                      Protect {label(c)}
                    </option>
                  ),
                )}
              </select>
            </label>
            {constraint.endsWith('=') && (
              <label>
                Maximum allowed
                <input
                  type="number"
                  min="0"
                  max="99999999"
                  value={limit}
                  onChange={(e) => setLimit(e.target.value)}
                />
              </label>
            )}
            <div className="actions">
              <button
                className="primary"
                disabled={busy || !ready || !!constraint}
                onClick={() => decide('approve')}
              >
                Approve proposal
              </button>
              <button
                className="outline"
                disabled={busy || !!constraint || !note.trim()}
                onClick={() => decide('reject')}
              >
                Reject
              </button>
              <button
                className="outline"
                disabled={
                  busy ||
                  (constraint.endsWith('=') && !/^[0-9]{1,8}$/.test(limit))
                }
                onClick={() => decide('request_further_investigation')}
              >
                Send back for revision
              </button>
            </div>
          </>
        )}
        {latest && plan.review_state === 'revision_requested' && (
          <button
            className="outline"
            disabled={busy}
            onClick={() => act(revise)}
          >
            Resume revision
          </button>
        )}
        {error && (
          <p role="alert">
            {error} <button onClick={retry}>Refresh</button>
          </p>
        )}
        <h3>Approval package</h3>
        {token ? (
          <div className="actions">
            {['json', 'md'].map((ext) => (
              <button
                className="outline"
                key={ext}
                onClick={() =>
                  act(async () => {
                    const res = await fetch('/api/' + path + '/export/' + ext, {
                      headers: { Authorization: 'Bearer ' + token },
                      redirect: 'error',
                    })
                    if (!res.ok)
                      throw Error('Export unavailable. Refresh the session.')
                    const link = document.createElement('a')
                    link.href = URL.createObjectURL(await res.blob())
                    link.download = plan.plan_id + '.' + ext
                    link.click()
                    setTimeout(() => URL.revokeObjectURL(link.href), 1000)
                  })
                }
              >
                Download {ext === 'md' ? 'Markdown' : 'JSON'}
              </button>
            ))}
          </div>
        ) : (
          <div className="actions">
            <a href={'/api/' + path + '/export/json'}>Download JSON</a>
            <a href={'/api/' + path + '/export/md'}>Download Markdown</a>
          </div>
        )}
        </div>
        </div>
      </section>
    </div>
  )
}
