import type { AgentInfo, RenderSurface } from 'claude-code'
import { describe, expect, mock, test } from 'claude-code/testing'

import { effortColor, rowBody, tierColor } from '../hooks/rows'

const NOW = 1_800_000_000_000

/** An agent with every field the engine always sets; `extra` overrides. */
function agent(extra: Partial<AgentInfo> & { id: string }): AgentInfo {
  return {
    description: 'task',
    type: 'general-purpose',
    status: 'running',
    kind: 'local_agent',
    taskStatus: 'running',
    label: 'task',
    startTime: NOW,
    cwd: '/home/testuser/project',
    tokenCount: 0,
    tokenSamples: [],
    hasRow: true,
    ...extra,
  }
}

// Fictitious agents covering the cells: a named one at low effort, an unnamed
// one with a small window, and a finished one with a long type.
const SCOUT = agent({
  id: 't1',
  name: 'scout',
  type: 'Explore',
  label: 'Map the loader',
  startTime: NOW - 83_000,
  model: 'claude-haiku-5-5',
  effort: 'low',
  contextWindowSize: 1_000_000,
  tokenCount: 45_231,
})
const PLAIN = agent({
  id: 't2',
  type: 'general-purpose',
  label: 'Write tests',
  startTime: NOW - 3_725_000,
  model: 'claude-opus-5-5[1m]',
  effort: 'max',
  contextWindowSize: 200_000,
  tokenCount: 170_000,
})
const DONE = agent({
  id: 't3',
  type: 'a-much-longer-finished-agent',
  status: 'completed',
  taskStatus: 'completed',
  label: 'Done',
  startTime: NOW - 9000,
  model: 'claude-sonnet-4-5-20250929',
  effort: 8000,
  contextWindowSize: 1_000_000,
  tokenCount: 1_234_567,
})
const PANEL = [SCOUT, PLAIN, DONE]

const plain = (text: string) => text.replace(/\u001b\[[0-9;]*m/g, '')
const row = (a: AgentInfo, panel: AgentInfo[] = PANEL) => plain(rowBody(a, panel, NOW))

describe('row cells', () => {
  test('names an unnamed agent by its type, as the default row does', () => {
    expect(row(PLAIN)).toMatch(/^general-purpose /)
  })

  test('shows the agent type beside a name that differs from it', () => {
    expect(row(SCOUT)).toMatch(/^scout +Explore /)
  })

  test('rebuilds the model display name from the model id', () => {
    expect(row(SCOUT)).toContain('Haiku 5.5')
    expect(row(PLAIN)).toContain('Opus 5.5')
    expect(row(DONE)).toContain('Sonnet 4.5')
    for (const a of PANEL) expect(row(a)).not.toContain('claude-')
  })

  test('flags an agent window below 1M with its size', () => {
    expect(row(PLAIN)).toContain('Opus 5.5 [200k]')
    expect(row(SCOUT)).not.toContain('[1m]')
  })

  test('shows the effort level, and a numeric effort as a thinking budget', () => {
    expect(row(SCOUT)).toMatch(/Haiku 5\.5 +low /)
    expect(row(PLAIN)).toContain(' max ')
    expect(row(DONE)).toContain('budget 8k')
  })

  test("shows the agent's context fill and token count", () => {
    expect(row(SCOUT)).toMatch(/ 5% +45\.2k /)
    expect(row(PLAIN)).toMatch(/ 85% +170k /)
    expect(row(DONE)).toContain(' 1.2M ')
  })

  test('shows elapsed time only while the agent runs', () => {
    expect(row(SCOUT)).toContain(' 1m23s ')
    expect(row(PLAIN)).toContain(' 1h02m ')
    expect(row(DONE)).not.toMatch(/[0-9][sm] /)
  })

  test('puts the task label last', () => {
    expect(row(SCOUT)).toMatch(/Map the loader$/)
  })

  test('passes an unrecognised model id through unchanged', () => {
    const custom = agent({ id: 'x', model: 'us.anthropic.custom-v1:0' })
    expect(row(custom, [custom])).toMatch(/^general-purpose +us\.anthropic\.custom-v1:0/)
  })

  test('turns control characters in free text into spaces', () => {
    const noisy = agent({ id: 'x', type: 'Explore', label: 'one\ntwo\tthree \u001b[31mred' })
    const body = rowBody(noisy, [noisy], NOW)
    expect(body).toMatch(/one two three +\[31mred/)
    expect(body).not.toContain('\u001b[31mred')
  })
})

describe('colors', () => {
  // The same thresholds as tier_color and effort_color in statusline.sh.
  test('colors context fill by usage tier', () => {
    expect(tierColor(49)).toBe('\u001b[32m')
    expect(tierColor(50)).toBe('\u001b[33m')
    expect(tierColor(79)).toBe('\u001b[33m')
    expect(tierColor(80)).toBe('\u001b[31m')
    expect(rowBody(PLAIN, PANEL, NOW)).toContain('\u001b[31m85%')
  })

  test('shows effort as brightness on one hue', () => {
    expect(effortColor('low')).toBe('\u001b[2;35m')
    expect(effortColor('high')).toBe('\u001b[35m')
    expect(effortColor('max')).toBe('\u001b[1;35m')
  })
})

describe('alignment', () => {
  const column = (a: AgentInfo, text: string, panel = PANEL) => row(a, panel).indexOf(text)

  test('aligns each cell across the live rows', () => {
    expect(column(SCOUT, 'Haiku')).toBe(column(PLAIN, 'Opus'))
    expect(column(SCOUT, '45.2k')).toBe(column(PLAIN, '170k'))
  })

  test('a finished agent does not widen the live columns', () => {
    expect(column(SCOUT, 'Haiku')).toBe(column(SCOUT, 'Haiku', [SCOUT, PLAIN]))
  })

  test('pads a non-ASCII name to its characters, not its code units', () => {
    const cafe = agent({ id: 'a', name: 'café', type: 'Explore', model: 'claude-haiku-5-5' })
    const other = agent({ id: 'b', type: 'general-purpose', model: 'claude-opus-5-5' })
    const panel = [cafe, other]
    expect(column(cafe, 'Haiku', panel)).toBe(column(other, 'Opus', panel))
  })
})

describe('the AgentRow hook', () => {
  type Body = Parameters<typeof test>[1]
  type Engine = Parameters<Extract<Body, (...a: never[]) => unknown>>[0]
  type On = Parameters<Extract<Body, (...a: never[]) => unknown>>[1]

  /**
   * Stands in for the engine beneath the mod: a fixed clock, the agent list,
   * and a bottom that records the body each row is drawn with.
   */
  function engine(on: On, panel: AgentInfo[] = PANEL) {
    const bodies: (string | undefined)[] = []
    mock.clock(on, { now: NOW })
    on('agent.list', () => ({ value: panel }))
    on('ui.render', { component: 'AgentRow' }, (_, e, next) => {
      bodies.push(e.props.body)
      return next(e)
    })
    return bodies
  }

  async function draw($: Engine, surface: RenderSurface, a: AgentInfo) {
    const ui = await $.ui.mount({
      plugin: 'statusline',
      component: 'AgentRow',
      surface,
      props: { ...a, rowIds: PANEL.map(p => p.id), isHidden: false },
    })
    await ui.unmount()
  }

  test('draws the row body aligned with the listed agents', async ($, on) => {
    const bodies = engine(on)
    await draw($, 'terminal', SCOUT)
    expect(bodies.length).toBeGreaterThan(0)
    expect(bodies.at(-1)).toBe(rowBody(SCOUT, PANEL, NOW))
  })

  test('leaves rows alone outside the terminal', async ($, on) => {
    const bodies = engine(on)
    for (const surface of ['desktop', 'vscode', 'mobile'] as const) {
      await draw($, surface, SCOUT)
    }
    expect(bodies.length).toBeGreaterThan(0)
    expect(bodies.every(b => b === undefined)).toBe(true)
  })

  /** Starts the session, draws `a`'s row, then lets `ms` pass on the clock. */
  async function redrawsOver($: Engine, on: On, a: AgentInfo, ms: number) {
    const clock = mock.clock(on, { now: NOW })
    on('agent.list', () => ({ value: [a] }))
    on('session.start', (_, e) => ({ cwd: e.cwd }))
    let redraws = 0
    on('ui.invalidate', () => {
      redraws += 1
      return { value: undefined }
    })
    await $.session.start({ cwd: '/home/testuser/project', surface: 'terminal', isInteractive: true })
    await draw($, 'terminal', a)
    await clock.advance(ms)
    return redraws
  }

  test('redraws every second while an agent runs, so elapsed time moves', async ($, on) => {
    expect(await redrawsOver($, on, SCOUT, 3000)).toBe(3)
  })

  test('stops redrawing once no agent runs', async ($, on) => {
    expect(await redrawsOver($, on, DONE, 3000)).toBe(0)
  })
})
