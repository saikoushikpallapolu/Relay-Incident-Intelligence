import {
  ArrowRight,
  Boxes,
  CircleCheck,
  CirclePause,
  CirclePlay,
  CircleX,
  Cpu,
  Gauge,
  LockKeyhole,
  PackageCheck,
  TriangleAlert,
} from 'lucide-react'
import { useState, useRef, useEffect } from 'react'
import type { Plan, Candidate } from './Approval'

type Package = NonNullable<Plan['package']>
const nice = (s: string) => s.replaceAll('_', ' ').replaceAll('-', ' ')
const number = (n: unknown) =>
  typeof n === 'number'
    ? n.toLocaleString(undefined, { maximumFractionDigits: 2 })
    : '—'
const title = (c: Candidate) =>
  c.parameters?.admission_per_s
    ? 'Paced release'
    : c.parameters?.quota_per_s
      ? 'Immediate release'
      : nice(c.candidate_id)
const stepNames: Record<string, string> = {
  eligibility: 'Check evidence',
  catalog: 'Find options',
  constraints: 'Check limits',
  risk_and_impact: 'Map impact',
  advice: 'Ask Gemini',
  replay: 'Run simulation',
  verify: 'Verify safety',
  rank: 'Compare',
  package: 'Prepare review',
  combined: 'Test both faults',
  replan: 'Revise',
}
export function Journey({ p }: { p: Package }) {
  return (
    <>
      <Trace steps={p.trace} />
      <Advice p={p} />
    </>
  )
}
export function Trace({ steps }: { steps: Package['trace'] }) {
  const [pos, select] = useState(0)
  const step = steps[pos]
  if (!step) return null
  return (
    <section className="journey">
      <div className="line">
        <b>How Relay reached this decision</b>
        <small>Recorded steps · {steps.length}</small>
      </div>
      <div className="steps">
        {steps.map((v, i) => (
          <button
            key={i}
            data-result={v.result}
            aria-pressed={i === pos}
            onClick={() => select(i)}
          >
            <small>
              {i + 1} · {nice(v.result)}
            </small>
            {stepNames[v.node] || nice(v.node)}
            {v.candidate_id && <small>{nice(v.candidate_id)}</small>}
          </button>
        ))}
      </div>
      <p aria-live="polite">
        <b>{step.check || nice(step.node)}</b> · {step.reason}{' '}
        <small>
          {step.duration_ms} ms {step.evidence_ids?.join(' · ')}
        </small>
      </p>
    </section>
  )
}
function Advice({ p }: { p: Package }) {
  const advice = p.usage.attempts?.[0]
  return (
    <small>
      {advice?.status === 'ok'
        ? 'Gemini suggested ' +
          nice(advice.candidate_id || '') +
          ' and highlighted ' +
          advice.check +
          '. Safety checks decide eligibility.'
        : advice
          ? 'Gemini could not advise (' +
            nice(advice.status) +
            '). Relay used local checks.'
          : 'Local planning · No Gemini recommendation used.'}
    </small>
  )
}

function Capacity({ items }: { items: Candidate[] }) {
  const capacity = items[0].parameters?.worker_capacity_per_s
  if (
    !capacity ||
    items.some(
      (c) => typeof c.replay?.candidate?.min_headroom_per_s !== 'number',
    )
  )
    return null
  const rates = items.map(
    (c) => capacity - Number(c.replay!.candidate!.min_headroom_per_s),
  )
  const max = Math.max(capacity * 1.18, ...rates)
  const pct = (n: number) => (100 * n) / max + '%'
  return (
    <div className="capacity">
      <div className="capTitle">
        <span>
          <Gauge size={17} /> Peak load
        </span>
        <b>Worker limit · {number(capacity)}/s</b>
      </div>
      {items.map((c, i) => {
        const rate = rates[i],
          excess = rate - capacity
        return (
          <div key={c.candidate_id} className="lane">
            <div>
              <strong>{title(c)}</strong>
              <span className={excess >= 0 ? 'alarm' : 'safe'}>
                {excess > 0 ? (
                  <TriangleAlert size={14} />
                ) : excess === 0 ? (
                  <LockKeyhole size={14} />
                ) : (
                  <CircleCheck size={14} />
                )}
                {number(rate)}/s ·{' '}
                {excess === 0
                  ? 'at limit'
                  : number(Math.abs(excess)) +
                    (excess > 0 ? ' over' : ' spare')}
              </span>
            </div>
            <div className="track" aria-hidden="true">
              <i
                style={{
                  width: pct(Math.min(capacity, rate)),
                  background: excess >= 0 ? '#85789e' : '#00866e',
                }}
              />
              {excess > 0 && (
                <i className="spill" style={{ width: pct(excess) }} />
              )}
              <em style={{ left: pct(capacity) }} />
            </div>
          </div>
        )
      })}
    </div>
  )
}
function Batch({ c }: { c: Candidate }) {
  const a = c.replay?.baseline,
    b = c.replay?.candidate
  if (
    !a ||
    !b ||
    typeof a.unresolved !== 'number' ||
    typeof b.unresolved !== 'number'
  )
    return null
  const peak = Math.max(1, a.unresolved, b.unresolved)
  return (
    <div className="capacity">
      <div className="capTitle">
        <span>
          <Boxes size={17} /> Unresolved
        </span>
        <b>{c.replay?.window}</b>
      </div>
      {[a.unresolved, b.unresolved].map((v, i) => (
        <div className="lane" key={i}>
          <div>
            <strong>{i ? 'After replay' : 'Before'}</strong>
            <b>{number(v)}</b>
          </div>
          <div className="track">
            <i
              style={{
                width: (v / peak) * 100 + '%',
                background: i ? '#6e44be' : '#cf5036',
              }}
            />
          </div>
        </div>
      ))}
    </div>
  )
}
function QueueChart({ items }: { items: Candidate[] }) {
  const [zoom, setZoom] = useState(
    items.some(
      (c) =>
        Number(c.replay?.candidate?.drain_s) > 0 &&
        Number(c.replay?.candidate?.drain_s) < 60,
    ),
  )
  const [cursor, move] = useState<number>()
  const base = items[0].replay!.baseline!.series!
  const end = base[base.length - 1][0]
  const drains = items.map((c) => Number(c.replay?.candidate?.drain_s) || 0)
  const limit = zoom
    ? Math.min(end, Math.max(10, Math.ceil(Math.max(...drains) * 1.35)))
    : end
  const lines = [
    { name: 'No change', color: '#8b5260', points: base },
    ...items.map((c, i) => ({
      name: title(c),
      color: c.verified ? '#007c67' : ['#7046be', '#c15d0a', '#3970ac'][i],
      points: c.replay!.candidate!.series!,
    })),
  ]
  const visible = lines.map((l) => l.points.filter(([t]) => t <= limit))
  const peak = Math.max(1, ...visible.flat().map((pt) => pt[1]))
  const x = (t: number) => 58 + (t / limit) * 510
  const y = (n: number) => 148 - (n / peak) * 128
  const at = Math.min(cursor ?? Math.round(limit / 2), limit)
  const [playing, play] = useState(false)
  useEffect(() => {
    if (!playing) return
    const step = Math.max(1, Math.ceil(limit / 100))
    let t = 0
    const timer = window.setInterval(() => {
      t = Math.min(limit, t + step)
      move(t)
      if (t === limit) {
        window.clearInterval(timer)
        play(false)
      }
    }, 100)
    return () => window.clearInterval(timer)
  }, [playing, limit])

  const waiting = (i: number) =>
    lines[i].points.findLast((pt) => pt[0] <= at)?.[1] ?? 0
  const selected = items.findIndex((c) => c.verified)
  const target = selected >= 0 ? selected : 0
  const before = base[0][1],
    after = waiting(target + 1)
  const complete = items[target].replay?.candidate?.drain_s
  return (
    <div>
      <div className="line">
        <button
          className="outline"
          onClick={() => {
            if (!playing) move(0)
            play(!playing)
          }}
        >
          {playing ? <CirclePause size={16} /> : <CirclePlay size={16} />}
          {playing ? 'Pause' : 'Play replay'}
        </button>
        <b>Scans waiting · {at}s</b>
        {Math.max(...drains) > 0 && (
          <button
            className="outline"
            onClick={() => {
              play(false)
              setZoom(!zoom)
              move(undefined)
            }}
          >
            {zoom ? 'Full window' : 'Zoom to recovery'}
          </button>
        )}
      </div>
      <div className="conveyor">
        <div>
          <Boxes />
          <b>{number(before)}</b>
          <small>Start</small>
        </div>
        <ArrowRight />
        <div>
          <Cpu />
          <b>{title(items[target])}</b>
          <small>
            {complete == null
              ? 'No clearance'
              : number(complete) + 's to clear'}
          </small>
        </div>
        <ArrowRight />
        <div className={after === 0 ? 'empty' : ''}>
          <PackageCheck />
          <b>{number(after)}</b>
          <small>Left at {at}s</small>
        </div>
      </div>
      <svg
        viewBox="0 0 600 185"
        role="img"
        aria-label="Pending scans over simulated seconds, all options on the same scale"
      >
        {[0, 0.5, 1].map((k) => (
          <g key={k}>
            <path d={'M58 ' + y(peak * k) + 'h510'} stroke="#ddd8e7" />
            <text x="52" textAnchor="end" y={y(peak * k) + 4}>
              {number(peak * k)}
            </text>
          </g>
        ))}
        {[0, 0.25, 0.5, 0.75, 1].map((k) => (
          <text key={k} x={x(k * limit)} y="173" textAnchor="middle">
            {number(k * limit)}s
          </text>
        ))}
        {visible.map((pts, i) => (
          <polyline
            key={i + ':' + limit}
            points={pts.map(([t, n]) => x(t) + ',' + y(n)).join(' ')}
            fill="none"
            stroke={lines[i].color}
            strokeWidth="3"
            strokeDasharray={i === 0 ? '5 4' : undefined}
          />
        ))}
        <path
          d={'M' + x(at) + ' 16v135'}
          stroke="#594182"
          strokeDasharray="3 3"
        />
        {lines.map((l, i) => (
          <circle
            key={i}
            cx={x(at)}
            cy={y(waiting(i))}
            r={5}
            fill={l.color}
            stroke="white"
            strokeWidth="2"
          />
        ))}
      </svg>
      <input
        aria-label="Simulated second"
        type="range"
        min="0"
        max={limit}
        value={at}
        onChange={(e) => {
          play(false)
          move(+e.target.value)
        }}
      />
      <div className="readings">
        <b>At {at}s</b>
        {lines.map((l, i) => (
          <span key={i} style={{ color: l.color }}>
            {l.name} · {number(l.points.findLast((pt) => pt[0] <= at)?.[1])}
          </span>
        ))}
      </div>
    </div>
  )
}

function RateExperiment({ option }: { option: Candidate }) {
  const values = option.parameters!
  const [rate, change] = useState(
    String(values.admission_per_s ?? values.quota_per_s),
  )
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [test, result] = useState<Candidate>()
  const current = useRef(0)
  async function compare() {
    const request = ++current.current
    setBusy(true)
    setError('')
    result(undefined)
    try {
      const res = await fetch('/api/replay', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          fixture: 'queue-v1',
          candidate_id: 'what-if',
          quota: values.quota_per_s,
          admission_limit: Number(rate),
          load: {
            arrivals: values.arrivals_per_s,
            quota: values.current_per_s,
            worker_capacity: values.worker_capacity_per_s,
            initial_backlog: values.pending_records,
            retries_per_item: values.retries_per_item,
          },
        }),
      })
      const data = await res.json()
      if (
        !res.ok ||
        data.fixture_hash !== option.replay?.fixture_hash ||
        !data.candidate?.series
      )
        throw Error(
          'Could not reproduce this workload. Refresh the plan before comparing.',
        )
      if (current.current === request)
        result({
          ...option,
          candidate_id: 'what-if',
          verified: false,
          parameters: {},
          replay: data,
        })
    } catch (e) {
      if (current.current === request)
        setError(e instanceof Error ? e.message : 'Replay unavailable.')
    } finally {
      if (current.current === request) setBusy(false)
    }
  }
  const metrics = test?.replay?.candidate
  return (
    <details className="experiment">
      <summary>Try a different processing speed</summary>
      <p>
        Incoming · {number(values.arrivals_per_s)}/s · Worker limit ·{' '}
        {number(values.worker_capacity_per_s)}/s. Your test uses the original
        backlog and cannot change this proposal.
      </p>
      <div className="actions">
        <label>
          Release per second{' '}
          <input
            type="number"
            min={0}
            max={values.quota_per_s}
            step="any"
            value={rate}
            disabled={busy}
            onChange={(e) => {
              change(e.target.value)
              result(undefined)
              setError('')
            }}
          />
        </label>
        <button
          className="outline"
          disabled={
            busy ||
            !rate ||
            Number(rate) < 0 ||
            Number(rate) > values.quota_per_s
          }
          onClick={compare}
        >
          {busy ? 'Simulating…' : 'Run comparison'}
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {test && metrics && (
        <>
          <p role="status">
            <b>
              {test.replay?.result === 'passed'
                ? 'Replay passed'
                : 'Replay failed'}
            </b>{' '}
            ·{' '}
            {metrics.drain_s == null
              ? 'No clearance'
              : number(metrics.drain_s) + 's to clear'}{' '}
            · {number(metrics.backlog)} left ·{' '}
            {number(metrics.peak_overload_per_s)}/s overload ·{' '}
            {number(metrics.min_headroom_per_s)}/s spare
          </p>
          <Capacity items={[option, test]} />
          <QueueChart items={[option, test]} />
        </>
      )}
    </details>
  )
}
export function Recovery({
  p,
  jump,
}: {
  p: Package
  jump: (id: string) => void
}) {
  const [chosen, setChosen] = useState(0)
  const [potential, toggle] = useState(false)
  const c = p.candidates[chosen] || p.candidates[0]
  if (!c) return null
  const group = p.candidates.filter(
    (o) =>
      o.replay?.fixture_hash === c.replay?.fixture_hash &&
      o.replay?.candidate?.series?.length &&
      o.replay?.baseline?.series?.length,
  )
  const impact = c.safety?.impact
  const m = c.replay?.candidate
  const base = c.replay?.baseline
  const cause = p.diagnoses?.find((d) => d.path.includes(c.component))
  return (
    <section className="recovery">
      <div className="line">
        <h3>What happens if we change it?</h3>
        <small>Isolated simulation</small>
      </div>
      {group.length > 0 && <Capacity items={group} />}
      <Batch c={c} />
      <div className="choiceGrid">
        {p.candidates.map((o, i) => {
          const v = o.replay?.candidate
          return (
            <button
              key={o.candidate_id}
              aria-pressed={chosen === i}
              onClick={() => setChosen(i)}
            >
              <b className="choiceTitle">
                {o.verified ? (
                  <CircleCheck size={19} color="#007c67" />
                ) : o.replay?.result === 'failed' ? (
                  <CircleX size={19} color="#c54027" />
                ) : (
                  <LockKeyhole size={17} />
                )}
                {title(o)}
              </b>
              <strong>
                {v?.series
                  ? v.drain_s == null
                    ? 'Queue stays open'
                    : number(v.drain_s) + 's to clear'
                  : v?.unresolved != null
                    ? number(v.unresolved) + ' unresolved'
                    : o.replay?.result || 'No replay'}
              </strong>
              <span>
                {v?.series
                  ? Number(v.peak_overload_per_s) > 0
                    ? number(v.peak_overload_per_s) + '/s over capacity'
                    : number(v.min_headroom_per_s) + '/s spare capacity'
                  : o.replay?.window || 'Evidence required'}
              </span>
              <small className={o.verified ? 'clear' : 'hold'}>
                {o.verified
                  ? 'Passed safety checks'
                  : o.replay?.result === 'failed'
                    ? 'Failed replay'
                    : 'Approval blocked'}
              </small>
            </button>
          )
        })}
      </div>
      {group.length > 0 && (
        <QueueChart key={group[0].candidate_id} items={group} />
      )}
      {group.length > 0 &&
        c.parameters?.quota_per_s != null &&
        !p.combined_replay && (
          <RateExperiment key={c.candidate_id} option={c} />
        )}
      {m?.rows != null && (
        <p>
          SQLite batch · {number(m.rows)} rows ·{' '}
          {String(base?.error || 'Original output')} →{' '}
          {m.total_cents == null
            ? 'no output'
            : number(m.total_cents) + ' cents'}{' '}
          · {number(m.duplicates)} duplicates
        </p>
      )}
      {c.replay && (
        <details>
          <summary>Inputs and assumptions</summary>
          {c.replay.limitations?.map((t) => <p key={t}>{t}</p>)}
          {Object.entries(c.parameters || {}).map(([k, v]) => (
            <div className="line" key={k}>
              <span>{nice(k)}</span>
              <b>{number(v)}</b>
            </div>
          ))}
        </details>
      )}
      {p.combined_replay && (
        <>
          <h3>Recover both faults together</h3>
          {p.combined_replay.trials.map((t) => (
            <p key={t.delay_s}>
              Hold scans for {t.delay_s}s to restore the field, then release
              gradually · {nice(t.result)} · {number(t.metrics?.backlog)} left
              at 5 minutes.
            </p>
          ))}
        </>
      )}
      {impact && (
        <>
          <div className="line">
            <h3>Who could be affected?</h3>
            <div className="actions">
              <button
                className="outline"
                aria-pressed={!potential}
                onClick={() => toggle(false)}
              >
                Observed
              </button>
              <button
                className="outline"
                aria-pressed={potential}
                onClick={() => toggle(true)}
              >
                Potential
              </button>
            </div>
          </div>
          {potential ? (
            <>
              {impact.potential.map((n) => (
                <details key={n.node_id}>
                  <summary>{n.path.map(nice).join(' ⇢ ')}</summary>Possible
                  exposure through a dependency.{' '}
                  {n.evidence_ids.map((id) => (
                    <button
                      key={id}
                      className="outline"
                      onClick={() => jump(id)}
                    >
                      Inspect {id}
                    </button>
                  ))}
                </details>
              ))}
              {!impact.potential.length && 'No verified downstream paths.'}
            </>
          ) : (
            <div className="path">
              {cause && (
                <div className="routeNodes">
                  {cause.path.map((n, i) => (
                    <span key={i}>
                      {i > 0 && <ArrowRight size={15} />}
                      <b>{nice(n)}</b>
                    </span>
                  ))}
                </div>
              )}
              {impact.observed_nodes.map((n) => (
                <details key={n}>
                  <summary>{nice(n)} · measurements</summary>
                  {impact.measurements
                    ?.filter((x) => x.node_id === n)
                    .map((x) => (
                      <button
                        key={x.evidence_id + x.metric}
                        className="outline"
                        onClick={() => jump(x.evidence_id)}
                      >
                        {nice(x.metric)} · {number(x.value)} {x.unit} ·{' '}
                        {x.evidence_id}
                      </button>
                    ))}
                </details>
              ))}
              {!impact.observed_nodes.length && 'No measured impact.'}
            </div>
          )}
        </>
      )}
    </section>
  )
}
