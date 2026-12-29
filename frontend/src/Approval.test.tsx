import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import Approval from './Approval'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const SHA_V1 = 'a'.repeat(64)
const PLAN_V1 = 'PLAN-000000000001'
const PLAN_V2 = 'PLAN-000000000002'
const INC = 'INC-0000000001'

function makePlan(overrides: {
  plan_id?: string
  version?: number
  status?: string
  review_state?: string
  verified_by_server?: boolean
  valid_until?: string | null
  summary?: string
  blockers?: string[]
  evidence_ids?: string[]
  decisions?: { decision_id?: string; action: string; comment?: string }[]
} = {}) {
  const planId = overrides.plan_id ?? PLAN_V1
  const version = overrides.version ?? 1
  const status = overrides.status ?? 'ready'
  const reviewState = overrides.review_state ?? 'pending_review'
  const verified = overrides.verified_by_server ?? true
  const validUntil =
    overrides.valid_until === undefined
      ? new Date(Date.now() + 30 * 60 * 1000).toISOString()
      : overrides.valid_until

  return {
    plan_id: planId,
    incident_id: INC,
    version,
    status,
    review_state: reviewState,
    package_sha256: SHA_V1,
    decisions: overrides.decisions ?? [],
    package: {
      summary: overrides.summary ?? 'Restore quota with pacing at 30/s.',
      verified_by_server: verified,
      constraints: [],
      selected_candidate_id: 'quota-paced' as string | null,
      gates: { evidence: verified ? 'pass' : 'fail' },
      sequence: [] as string[],
      evidence_requests: [] as string[],
      trace: [{ node: 'verify', reason: 'All checks passed', result: 'ok', duration_ms: 4 }],
      usage: { mode: 'offline', total_model_calls: 0 },
      candidates: [
        {
          candidate_id: 'quota-paced',
          component: 'scan-feed',
          change: 'Pace admission to 30/s.',
          prerequisite: 'Provider authorization',
          blockers: overrides.blockers ?? [],
          evidence_ids: overrides.evidence_ids ?? ['E05', 'E06'],
          impact: 'Clears 900 backlog in 150s.',
          risk: 'Low residual headroom risk.',
          rollback: 'Restore previous limiter.',
          validation: 'Check 429 rate and backlog.',
          replay: {
            result: 'passed',
            reason: 'Drains in 150s',
            candidate: { final_backlog: 0 } as Record<string, number> | null,
          } as { result: string; reason: string; candidate: Record<string, number> | null } | null,
          safety: {
            verdict: verified ? 'eligible' : 'blocked',
            valid_until: validUntil,
            checks: {},
            hazards: {},
            impact: { observed_nodes: ['scan-feed'], potential: [], leads: [] },
            challenge: null,
            ranking_notes: [],
          },
        },
      ],
    },
  }
}

function mockFetch(handler: (url: string, init?: RequestInit) => { ok?: boolean; status?: number; body: unknown }) {
  const spy = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const res = handler(url, init)
    return {
      ok: res.ok ?? (res.status ? res.status < 400 : true),
      status: res.status ?? 200,
      json: async () => res.body,
    }
  })
  vi.stubGlobal('fetch', spy)
  return spy
}

it.each([
  { status: 'ready', verified_by_server: true, expectedEnabled: true },
  { status: 'blocked', verified_by_server: true, expectedEnabled: false },
  { status: 'needs_evidence', verified_by_server: true, expectedEnabled: false },
  { status: 'closed', verified_by_server: true, expectedEnabled: false },
  { status: 'ready', verified_by_server: false, expectedEnabled: false },
])(
  'approve button enabled=$expectedEnabled for status=$status verified=$verified_by_server',
  async ({ status, verified_by_server, expectedEnabled }) => {
    const plan = makePlan({ status, verified_by_server })
    mockFetch((url) => {
      if (url.endsWith(`/runs/${INC}/plans`)) return { body: { versions: [plan] } }
      return { body: plan }
    })

    render(<Approval incident={INC} jump={vi.fn()} />)
    await screen.findByText(plan.package.summary)

    if (status === 'closed') {
      expect(screen.queryByRole('button', { name: 'Approve proposal' })).toBeNull()
    } else {
      const btn = screen.getByRole('button', { name: 'Approve proposal' })
      if (expectedEnabled) {
        expect(btn).toBeEnabled()
      } else {
        expect(btn).toBeDisabled()
      }
    }
  },
)

it('disables approve and displays expiry hold when valid_until is in the past', async () => {
  const plan = makePlan({ valid_until: new Date(Date.now() - 60_000).toISOString() })
  mockFetch((url) => {
    if (url.endsWith(`/runs/${INC}/plans`)) return { body: { versions: [plan] } }
    return { body: plan }
  })

  render(<Approval incident={INC} jump={vi.fn()} />)
  expect(
    await screen.findByText(/Review evidence expired\. Refresh the incident before approving\./i),
  ).toBeVisible()
  expect(screen.getByRole('button', { name: 'Approve proposal' })).toBeDisabled()
})

it('posts fixed_quota revision decision with matching version, digest, and idempotency_key then creates child plan', async () => {
  const v1 = makePlan({ plan_id: PLAN_V1, version: 1 })
  const v1Revised = makePlan({ plan_id: PLAN_V1, version: 1, review_state: 'revision_requested' })
  const v2 = makePlan({ plan_id: PLAN_V2, version: 2, summary: 'Revised plan with fixed quota.' })
  let revised = false

  const spy = mockFetch((url, init) => {
    if (url === `/api/runs/${INC}/plans` && !init?.method) {
      return { body: { versions: revised ? [v1Revised, v2] : [v1] } }
    }
    if (url === `/api/plans/${PLAN_V1}` && !init?.method) {
      return { body: revised ? v1Revised : v1 }
    }
    if (url === `/api/plans/${PLAN_V1}/decisions` && init?.method === 'POST') {
      revised = true
      return { status: 201, body: { action: 'request_further_investigation' } }
    }
    if (url === `/api/runs/${INC}/plans` && init?.method === 'POST') {
      return { status: 202, body: { plan_id: PLAN_V2, version: 2, status: 'blocked', review_state: 'pending_review' } }
    }
    if (url === `/api/plans/${PLAN_V2}` && !init?.method) {
      return { body: v2 }
    }
    throw new Error(`Unexpected fetch: ${init?.method ?? 'GET'} ${url}`)
  })

  render(<Approval incident={INC} jump={vi.fn()} />)
  await screen.findByText(v1.package.summary)

  fireEvent.change(screen.getByLabelText('Constraint for revision'), {
    target: { value: 'fixed_quota' },
  })
  expect(screen.getByRole('button', { name: 'Approve proposal' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Reject' })).toBeDisabled()

  fireEvent.click(screen.getByRole('button', { name: 'Send back for revision' }))

  await waitFor(() => {
    expect(screen.getByText(v2.package.summary)).toBeVisible()
  })

  const decisionCall = spy.mock.calls.find(([u, i]) => u === `/api/plans/${PLAN_V1}/decisions` && i?.method === 'POST')
  expect(decisionCall).toBeTruthy()
  const decisionBody = JSON.parse(String(decisionCall![1]!.body))
  expect(decisionBody).toMatchObject({
    action: 'request_further_investigation',
    version: 1,
    expected_sha256: SHA_V1,
    constraints: ['fixed_quota'],
  })
  expect(typeof decisionBody.idempotency_key).toBe('string')
  expect(decisionBody.idempotency_key.length).toBeGreaterThanOrEqual(8)

  const planCall = spy.mock.calls.find(([u, i]) => u === `/api/runs/${INC}/plans` && i?.method === 'POST')
  expect(planCall).toBeTruthy()
  expect(JSON.parse(String(planCall![1]!.body))).toEqual({ parent_plan_id: PLAN_V1 })
})

it('shows 409 decision error and refreshes state when clicking Refresh', async () => {
  const v1 = makePlan({ plan_id: PLAN_V1, version: 1 })
  let listCalls = 0
  let decisionPosts = 0
  mockFetch((url, init) => {
    if (url === `/api/runs/${INC}/plans` && !init?.method) {
      listCalls += 1
      return { body: { versions: [v1] } }
    }
    if (url === `/api/plans/${PLAN_V1}` && !init?.method) {
      return { body: v1 }
    }
    if (url === `/api/plans/${PLAN_V1}/decisions` && init?.method === 'POST') {
      decisionPosts += 1
      return { ok: false, status: 409, body: { detail: 'Cannot approve stale version 1; latest version is 2.' } }
    }
    throw new Error(`Unexpected fetch: ${url}`)
  })

  render(<Approval incident={INC} jump={vi.fn()} />)
  await screen.findByText(v1.package.summary)

  fireEvent.click(screen.getByRole('button', { name: 'Approve proposal' }))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('This package changed. Refresh to load the latest version.')
  expect(decisionPosts).toBe(1)

  const before = listCalls
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))
  await waitFor(() => expect(listCalls).toBeGreaterThan(before))
  expect(decisionPosts).toBe(1)
})

it('shows PROPOSED, NOT APPLIED badge only on ready package with selected candidate and consistent headings', async () => {
  const cases = [
    { status: 'ready', selected: 'quota-paced', badge: true, heading: 'Recommended change' },
    { status: 'blocked', selected: 'quota-paced', badge: false, heading: 'Change withheld' },
    { status: 'needs_evidence', selected: null, badge: false, heading: 'More evidence needed' },
    { status: 'closed', selected: null, badge: false, heading: 'No change needed' },
  ]
  for (const c of cases) {
    const plan = makePlan({ status: c.status })
    plan.package.selected_candidate_id = c.selected
    mockFetch((url) => {
      if (url.endsWith(`/runs/${INC}/plans`)) return { body: { versions: [plan] } }
      return { body: plan }
    })
    render(<Approval incident={INC} jump={vi.fn()} />)
    expect(await screen.findByRole('heading', { level: 2, name: c.heading })).toBeVisible()
    if (c.badge) {
      expect(screen.getByText('PROPOSED, NOT APPLIED')).toBeVisible()
    } else {
      expect(screen.queryByText('PROPOSED, NOT APPLIED')).toBeNull()
    }
    cleanup()
  }
})

it('disables all decision buttons while in flight and prevents double submit', async () => {
  const v1 = makePlan({ plan_id: PLAN_V1, version: 1 })
  let resolvePost!: (val: unknown) => void
  let decisionPosts = 0
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url === `/api/runs/${INC}/plans`) {
      return Promise.resolve({ ok: true, status: 200, json: async () => ({ versions: [v1] }) })
    }
    if (url === `/api/plans/${PLAN_V1}` && !init?.method) {
      return Promise.resolve({ ok: true, status: 200, json: async () => v1 })
    }
    if (url === `/api/plans/${PLAN_V1}/decisions` && init?.method === 'POST') {
      decisionPosts += 1
      return new Promise((resolve) => {
        resolvePost = resolve
      })
    }
    throw new Error(`Unexpected fetch: ${url}`)
  }))

  render(<Approval incident={INC} jump={vi.fn()} />)
  await screen.findByText(v1.package.summary)

  const approveBtn = screen.getByRole('button', { name: 'Approve proposal' })
  fireEvent.click(approveBtn)
  fireEvent.click(approveBtn)

  expect(decisionPosts).toBe(1)
  expect(approveBtn).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Reject' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Send back for revision' })).toBeDisabled()

  resolvePost({ ok: true, status: 201, json: async () => ({ decision_id: 'DEC-1', action: 'approve' }) })
  await waitFor(() => expect(approveBtn).toBeEnabled())
})

it('shows exact post-approval notice and keys decisions by decision_id without warnings', async () => {
  const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
  const approved = makePlan({
    review_state: 'approved',
    decisions: [
      { decision_id: 'DEC-1', action: 'approve', comment: 'First entry' },
      { decision_id: 'DEC-2', action: 'approve', comment: 'Second entry' },
    ],
  })
  mockFetch((url) => {
    if (url.endsWith(`/runs/${INC}/plans`)) return { body: { versions: [approved] } }
    return { body: approved }
  })

  render(<Approval incident={INC} jump={vi.fn()} />)
  expect(await screen.findByText('Approved for operator review. No changes applied.')).toBeVisible()
  expect(screen.getByText(/First entry/)).toBeVisible()
  expect(screen.getByText(/Second entry/)).toBeVisible()
  expect(errorSpy.mock.calls.flat().join(' ')).not.toMatch(/same key/i)
})

it('keeps validation and rollback available in a closed technical section', async () => {
  const plan = makePlan()
  mockFetch(url => ({body: url.endsWith('/plans') ? {versions:[plan]} : plan}))
  render(<Approval incident={INC} jump={vi.fn()} />)
  const summary = await screen.findByText('Technical details, evidence and rollback')
  expect(summary.closest('details')).not.toHaveAttribute('open')
  summary.closest('details')!.open = true
  const fields = screen.getByText('Risk, impact and recovery').closest('details')!
  fields.open = true
  expect(screen.getByText('Restore previous limiter.', {exact:false})).toBeVisible()
  expect(screen.getByText('Check 429 rate and backlog.', {exact:false})).toBeVisible()
})

it('shows withheld block with unique blockers for blocked and evidence_requests for needs_evidence, hidden for ready and closed', async () => {
  const blocked = makePlan({ status: 'blocked', blockers: ['Missing worker capacity', 'Missing worker capacity'] })
  blocked.package.selected_candidate_id = null
  blocked.package.candidates.push({
    ...blocked.package.candidates[0],
    candidate_id: 'quota-restore',
    blockers: ['Missing worker capacity', 'Insufficient headroom'],
  })
  mockFetch((url) => {
    if (url.endsWith(`/runs/${INC}/plans`)) return { body: { versions: [blocked] } }
    return { body: blocked }
  })
  render(<Approval incident={INC} jump={vi.fn()} />)
  const blockedPanel = await screen.findByRole('region', { name: 'Why this is withheld / What would unblock this' })
  const blockedItems = Array.from(blockedPanel.querySelectorAll('li')).map((li) => li.textContent)
  expect(blockedItems).toEqual(['Missing worker capacity', 'Insufficient headroom'])
  cleanup()

  const needs = makePlan({ status: 'needs_evidence' })
  needs.package.selected_candidate_id = null
  needs.package.evidence_requests = ['Provide quota history']
  mockFetch((url) => {
    if (url.endsWith(`/runs/${INC}/plans`)) return { body: { versions: [needs] } }
    return { body: needs }
  })
  render(<Approval incident={INC} jump={vi.fn()} />)
  const needsPanel = await screen.findByRole('region', { name: 'Why this is withheld / What would unblock this' })
  const needsItems = Array.from(needsPanel.querySelectorAll('li')).map((li) => li.textContent)
  expect(needsItems).toEqual(['Provide quota history'])
  cleanup()

  for (const status of ['ready', 'closed']) {
    const plan = makePlan({ status })
    if (status === 'closed') plan.package.selected_candidate_id = null
    mockFetch((url) => {
      if (url.endsWith(`/runs/${INC}/plans`)) return { body: { versions: [plan] } }
      return { body: plan }
    })
    render(<Approval incident={INC} jump={vi.fn()} />)
    await screen.findByText(plan.package.summary)
    expect(screen.queryByRole('region', { name: 'Why this is withheld / What would unblock this' })).toBeNull()
    cleanup()
  }
})

it('uses one shared-scale capacity comparison for compatible queue replays', async () => {
  const plan = makePlan()
  const base = plan.package.candidates[0]
  const baseline = {series:[[0,900],[300,3000]]}
  const replay = {fixture_hash:'same-load', window:'300 seconds', baseline, reason:'Fixture'}
  const quotaPaced = {...base, verified:true, parameters:{worker_capacity_per_s:32,admission_per_s:30,quota_per_s:48},
    replay:{...replay,result:'passed',candidate:{series:[[0,900],[300,0]],backlog:0,min_headroom_per_s:2,drain_s:150}}}
  const quotaRestore = {...base, candidate_id:'quota-restore', verified:false, parameters:{worker_capacity_per_s:32,quota_per_s:48},
    replay:{...replay,result:'failed',candidate:{series:[[0,900],[300,0]],backlog:0,min_headroom_per_s:-16,drain_s:113}}}
  const withOptions = {...plan,package:{...plan.package,candidates:[quotaPaced,quotaRestore]}}
  mockFetch(url => ({body: url.endsWith('/plans') ? {versions:[withOptions]} : withOptions}))
  render(<Approval incident={INC} jump={vi.fn()} />)
  const options = await screen.findByRole('group',{name:'Recovery options'})
  expect(options).toHaveTextContent('Worker limit · 32 records/sec')
  expect(options).toHaveTextContent('2 records/sec spare capacity')
  expect(options).toHaveTextContent('16 records/sec over capacity')
  expect(options).toHaveTextContent('113 sec to clear')
  expect(options.querySelectorAll('.capacityTrack')).toHaveLength(2)
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button',{name:/Immediate release/}))
  expect(screen.getByRole('button',{name:/Immediate release/})).toHaveAttribute('aria-pressed','true')
})

it('jumps to evidence IDs, points export links to json/md routes, and renders script text literally', async () => {
  const xssSummary = '<script>window.__xss=1</script> summary'
  const xssBlocker = '<script>window.__xss=2</script> blocker'
  const plan = makePlan({
    summary: xssSummary,
    blockers: [xssBlocker],
    evidence_ids: ['E05', 'E06'],
  })
  mockFetch((url) => {
    if (url.endsWith(`/runs/${INC}/plans`)) return { body: { versions: [plan] } }
    return { body: plan }
  })

  const jump = vi.fn()
  const { container } = render(<Approval incident={INC} jump={jump} />)
  expect(await screen.findByText(xssSummary)).toBeVisible()
  const technical = screen.getByText('Technical details, evidence and rollback').closest('details')!
  technical.open = true
  expect(within(technical).getByText(xssBlocker,{exact:true})).toBeVisible()
  expect(container.querySelector('script')).toBeNull()

  fireEvent.click(screen.getByRole('button', { name: 'E05' }))
  expect(jump).toHaveBeenCalledWith('E05')

  expect(screen.getByRole('link', { name: 'Download JSON' })).toHaveAttribute(
    'href',
    `/api/plans/${PLAN_V1}/export/json`,
  )
  expect(screen.getByRole('link', { name: 'Download Markdown' })).toHaveAttribute(
    'href',
    `/api/plans/${PLAN_V1}/export/md`,
  )
})
