// Agent panel rows: the text drawn after each row's pointer and status glyph.
//
// Pure formatting, kept apart from the hooks so tests can feed it agents
// directly. Every row is laid out against the same column widths, sized from
// all the rows at once, so the cells line up down the panel the way the main
// status line's columns do.
//
// The colors and thresholds mirror harnesses/claude-code/settings/statusline.sh
// (tier_color, effort_color, the model column). A change to one belongs in the
// other; tests/statusline.test.ts pins the shared thresholds.

import type { AgentInfo } from 'claude-code'

/** The fields of an agent that a row reads. */
export type RowAgent = Pick<
  AgentInfo,
  | 'id'
  | 'name'
  | 'type'
  | 'taskStatus'
  | 'model'
  | 'effort'
  | 'contextWindowSize'
  | 'tokenCount'
  | 'startTime'
  | 'label'
>

const RESET = '\u001b[0m'
const NAME = '\u001b[1;34m'
const KIND = '\u001b[34m'
const MODEL = '\u001b[32m'
const COUNTER = '\u001b[36m'

/**
 * Usage tier: green under half, yellow approaching, red at the point where the
 * remaining headroom starts dictating what you can still do.
 */
export function tierColor(percent: number): string {
  if (percent >= 80) return '\u001b[31m'
  if (percent >= 50) return '\u001b[33m'
  return '\u001b[32m'
}

/**
 * Effort as brightness on one hue: dim when barely thinking, bold when flat
 * out. Not the tier ramp, which means distance to a limit.
 */
export function effortColor(effort: string): string {
  if (effort === 'low') return '\u001b[2;35m'
  if (effort === 'max') return '\u001b[1;35m'
  return '\u001b[35m'
}

/** An ended task: its row may linger, but it no longer sizes the columns. */
function isEnded(agent: RowAgent): boolean {
  return (
    agent.taskStatus === 'completed' ||
    agent.taskStatus === 'failed' ||
    agent.taskStatus === 'killed'
  )
}

/**
 * Free text on one line: every run of control characters becomes a space, so
 * a label can neither break the row nor start an escape sequence. The C1
 * controls (U+0080–U+009F) count, since some terminals act on them.
 */
export function oneLine(text: string): string {
  return text.replace(/[\u0000-\u001f\u007f-\u009f]+/g, ' ')
}

/** Display width in characters (code points), not UTF-16 units. */
function width(text: string): number {
  return Array.from(text).length
}

/** 999, 1.2k, 45.2k, 170k, 1.2M: a count in at most four characters. */
export function compact(n: number): string {
  if (n >= 1_000_000) return `${Math.floor(n / 100_000) / 10}M`
  if (n >= 100_000) return `${Math.floor(n / 1000)}k`
  if (n >= 1000) return `${Math.floor(n / 100) / 10}k`
  return `${Math.floor(n)}`
}

const two = (n: number) => String(n).padStart(2, '0')

/** 9s, 1m05s, 1h02m: elapsed time at the precision a glance needs. */
export function clock(seconds: number): string {
  const s = Math.floor(seconds)
  if (s < 60) return `${s}s`
  if (s < 3600) return `${Math.floor(s / 60)}m${two(s % 60)}s`
  return `${Math.floor(s / 3600)}h${two(Math.floor((s % 3600) / 60))}m`
}

const MODEL_ID = /^claude-([a-z]+)-([0-9]+)(?:-([0-9]{1,2}))?(?:-[0-9]{8})?$/

/**
 * The display name of a model id: claude-opus-5-5 reads Opus 5.5. Any other
 * id passes through intact rather than being flattened into a wrong guess.
 */
export function modelName(id: string): string {
  const bare = id.replace(/\[1m\]$/, '')
  const [, family, major, minor] = MODEL_ID.exec(bare) ?? []
  if (family === undefined || major === undefined) return bare
  const title = family.charAt(0).toUpperCase() + family.slice(1)
  return `${title} ${major}${minor === undefined ? '' : `.${minor}`}`
}

type Cells = {
  name: string
  kind: string
  model: string
  effort: string
  context: string
  tokens: string
  elapsed: string
  label: string
  contextPercent: number
}

function cellsOf(agent: RowAgent, now: number): Cells {
  const tokens = agent.tokenCount ?? 0
  const window = agent.contextWindowSize ?? 0
  const name = oneLine(agent.name ?? agent.type ?? 'agent')
  // The type earns its own cell only when a name already fills the first one.
  const kind =
    agent.name !== undefined && agent.type !== undefined && agent.type !== agent.name
      ? oneLine(agent.type)
      : ''
  // 1M is the ordinary window and stays bare; a smaller one wears its size,
  // the same rule as the main line's model column.
  const model =
    agent.model === undefined
      ? ''
      : modelName(agent.model) +
        (window > 0 && window < 1_000_000 ? ` [${Math.floor(window / 1000)}k]` : '')
  const effort =
    agent.effort === undefined
      ? ''
      : typeof agent.effort === 'number'
        ? `budget ${compact(agent.effort)}`
        : oneLine(agent.effort)
  // Fill of the agent's whole window: an agent carries no auto-compact window,
  // so the whole window is the only exact basis.
  const contextPercent = tokens > 0 && window > 0 ? Math.round((tokens * 100) / window) : 0
  const context = tokens > 0 && window > 0 ? `${contextPercent}%` : ''
  // There is no end time, so only a running task can show an honest duration.
  const age = (now - agent.startTime) / 1000
  const elapsed = agent.taskStatus === 'running' && age >= 0 ? clock(age) : ''
  return {
    name,
    kind,
    model,
    effort,
    context,
    tokens: tokens > 0 ? compact(tokens) : '',
    elapsed,
    label: oneLine(agent.label),
    contextPercent,
  }
}

type Widths = Record<Exclude<keyof Cells, 'label' | 'contextPercent'>, number>

/**
 * Column widths from the rows still working. A finished agent keeps an undrawn
 * row for a while, so letting it count would pad the visible rows to fit one
 * nobody can see. With no live row at all, every row counts.
 */
function widthsOf(agents: readonly RowAgent[], now: number): Widths {
  const live = agents.filter(a => !isEnded(a))
  const sizing = live.length > 0 ? live : agents
  const w: Widths = { name: 0, kind: 0, model: 0, effort: 0, context: 0, tokens: 0, elapsed: 0 }
  for (const agent of sizing) {
    const c = cellsOf(agent, now)
    for (const key of Object.keys(w) as (keyof Widths)[]) {
      w[key] = Math.max(w[key], width(c[key]))
    }
  }
  return w
}

/**
 * One aligned cell: text padded to the column's width in its color, then the
 * gap. A column no row fills has width 0 and vanishes.
 */
function cell(columnWidth: number, color: string, text: string): string {
  if (columnWidth === 0) return ''
  const gap = Math.max(0, columnWidth - width(text))
  return `${color}${text}${' '.repeat(gap)}${RESET}  `
}

/**
 * The row body for `agent`, aligned against every agent in `panel`.
 *
 * The free-text label goes last and unpadded. The engine cuts a row at the
 * panel edge, and a nested agent's connector takes columns the top-level width
 * does not count, so anything right-aligned would lose its tail on nested
 * rows. Packed left, truncation eats the label first, the same priority the
 * default row gives it.
 */
export function rowBody(agent: RowAgent, panel: readonly RowAgent[], now: number): string {
  const others = panel.filter(a => a.id !== agent.id)
  const w = widthsOf([...others, agent], now)
  const c = cellsOf(agent, now)
  return (
    cell(w.name, NAME, c.name) +
    cell(w.kind, KIND, c.kind) +
    cell(w.model, MODEL, c.model) +
    cell(w.effort, effortColor(c.effort), c.effort) +
    cell(w.context, tierColor(c.contextPercent), c.context) +
    cell(w.tokens, COUNTER, c.tokens) +
    cell(w.elapsed, COUNTER, c.elapsed) +
    c.label
  )
}
