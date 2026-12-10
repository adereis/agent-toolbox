// The agent panel below the prompt, drawn as aligned columns.
//
// Claude Code asks this hook for each subagent's or teammate's row and draws
// the `body` it passes on in place of the default `name · description ·
// tokens` text. The pointer and status glyph in front stay Claude Code's.

import type { Register } from 'claude-code'

import { rowBody } from './rows'

/** How often a running agent's elapsed cell moves on. */
const TICK_MS = 1000

export const register: Register = on => {
  // Whether the last drawn panel held a running agent, so the clock redraws
  // only while there is an elapsed time to advance.
  let isPanelRunning = false

  on('session.start', ($, e, next) => {
    // The engine re-asks a row when its own fields change, but elapsed time
    // and a neighbour's width are not among them: redraw on a clock while an
    // agent runs, so neither goes stale.
    $.clock.every(TICK_MS, () => {
      if (isPanelRunning) {
        $.ui.invalidate('ui.render')
      }
    })
    return next(e)
  })

  on('ui.render', { component: 'AgentRow' }, async ($, e, next) => {
    // Columns padded with spaces line up only in a monospace grid. The other
    // surfaces draw the row in their own type and keep their own text.
    if (e.surface !== 'terminal') {
      return next(e)
    }

    // The row's own props are the freshest copy of its agent; the list
    // supplies its neighbours, whose widths it must line up with.
    const listed = await $.agent.list()
    const panel = [...listed.filter(a => a.hasRow && a.id !== e.props.id), e.props]
    isPanelRunning = panel.some(a => a.taskStatus === 'running')

    const body = rowBody(e.props, panel, await $.clock.now())
    return next({ ...e, props: { ...e.props, body } })
  })
}
