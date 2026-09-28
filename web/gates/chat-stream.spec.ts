import { test, expect } from '@playwright/test'
import type { Page } from '@playwright/test'
import type { PageEntry } from './lib/manifest'
import { gotoSettled } from './lib/render'

/** Streaming render benchmark — a RATCHET, not a timing test (#2951 phase 2).
 *
 *  The live painter in chat.js used to hand the WHOLE accumulated answer to `marked.parse`
 *  on every tick and replace every DOM node of the bubble, so a long answer cost O(n²) parse
 *  work and rebuilt itself ~7×/s for its entire stream. Wall-clock is not a gate a CI runner
 *  can hold, so this counts the two things that are deterministic for a fixed answer replayed
 *  in fixed chunks with a render after every chunk (the throttle is bypassed on purpose):
 *
 *    - parse amplification: characters handed to `marked.parse` ÷ characters in the answer.
 *      Re-parsing everything every tick lands this at ~chunks/2 (≈ 100× for this corpus).
 *    - node churn: DOM nodes removed from the bubble ÷ nodes in the finished bubble. Replacing
 *      the whole bubble every tick lands this at ~chunks/2 as well.
 *
 *  The bounds below only move DOWN. A change that raises either number is a regression of the
 *  exact kind the issue measured; tighten a bound when a change lowers it for good.
 *
 *  The hook `window.__agnesStreamBench` exists only when `window.__AGNES_STREAM_BENCH__` was
 *  set before chat.js (an ES module) evaluated — an init script here, nothing in production. */

// ── Ratchet bounds — only ever lower these ─────────────────────────────────────────
// Measured with block sealing on: 4.5× (parse) / 0.7× (churn) at 100-char chunks — the parse
// share above 1× is the open tail of the wide table and the long paragraphs being re-parsed
// as they grow. With the switch off (the pre-sealing painter): 91× / 89×.
const PARSE_AMPLIFICATION_MAX = 6
const NODE_CHURN_MAX = 1.5
// ────────────────────────────────────────────────────────────────────────────────────

/** Bytes per streamed delta. Smaller = more ticks = a harsher test; 100 is a realistic token
 *  batch at 150 ms. Changing it changes both measurements, so it is part of the contract. */
const CHUNK_CHARS = 100

declare global {
  interface Window {
    __AGNES_STREAM_BENCH__?: boolean
    __agnesStreamBench?: {
      appendToken: (text: string) => void
      renderNow: () => void
      reset: () => void
      currentBody: () => HTMLElement | null
      renderAnswerMarkdown: (markdown: string) => string
      enhanceTables: (root: Element) => void
    }
    marked: { parse: (src: string, ...rest: unknown[]) => string }
  }
}

/** A fixed ~20 KB answer with every block shape the painter treats specially: headings,
 *  prose, loose and tight lists (blank lines INSIDE a list must not split it), a wide table,
 *  a code fence with blank lines inside it, a blockquote, and a `sources` trailer the live
 *  painter withholds until it closes. Deterministic by construction — no randomness. */
function corpus(): string {
  const parts: string[] = []
  parts.push('# Quarterly revenue review\n\n')
  for (let s = 1; s <= 8; s++) {
    parts.push(`## Segment ${s}: what moved\n\n`)
    for (let p = 0; p < 3; p++) {
      parts.push(
        `Segment ${s} closed paragraph ${p + 1} with **steady growth** in the core cohort, ` +
          'while the long tail of smaller accounts contributed a `variable` share that depends on ' +
          'the renewal calendar. The comparison below uses the canonical `revenue/mrr` definition ' +
          'from the metric catalog rather than a re-derived figure, so the numbers line up with the ' +
          'finance dashboard to the cent.\n\n',
      )
    }
    parts.push('Key drivers, in order of impact:\n\n')
    for (let i = 1; i <= 4; i++) {
      // A LOOSE list: blank lines between items. A naive splitter would break it into four lists.
      parts.push(
        `${i}. Driver ${i} for segment ${s} — expansion revenue from upsells landed in month ${i}.\n\n`,
      )
    }
    parts.push('- tight item one\n- tight item two\n- tight item three\n\n')
    parts.push('| Month | Segment | MRR (USD) | Net new | Churn |\n|---|---|---:|---:|---:|\n')
    for (let r = 1; r <= 12; r++) {
      parts.push(
        `| 2026-${String(r).padStart(2, '0')} | S${s} | ${(100000 + r * 1375 + s * 9000).toLocaleString('en-US')} | ${r * 37} | ${r % 5} |\n`,
      )
    }
    parts.push('\n')
    parts.push('> The table is sorted by month; click a header to re-sort it in place.\n\n')
    parts.push(
      '```sql\nSELECT month,\n       SUM(mrr) AS mrr\n\nFROM revenue_monthly\nWHERE segment = ' +
        `'S${s}'` +
        '\n\nGROUP BY 1\nORDER BY 1;\n```\n\n',
    )
  }
  parts.push('## Summary\n\nEvery segment grew; the largest contribution came from segment 3.\n\n')
  parts.push('```sources\n{"tables":["revenue_monthly"],"metrics":["revenue/mrr"]}\n```\n')
  return parts.join('')
}

function entry(path: string): PageEntry {
  return { path, maxDiffRatio: 0, masks: [] }
}

interface BenchResult {
  answerChars: number
  ticks: number
  parseCalls: number
  parsedChars: number
  removedNodes: number
  addedNodes: number
  finalNodes: number
  streamedHtml: string
  expectedHtml: string
}

/** Replay the corpus through the live painter — one render per chunk, the throttle bypassed —
 *  counting what `marked.parse` saw and what the bubble tore down. `sealing` sets the same
 *  <body> attribute the `/chat` route stamps from `features.chat_stream_block_sealing`. */
async function replay(page: Page, text: string, sealing: boolean): Promise<BenchResult> {
  return page.evaluate(
    ({ text, chunk, sealing }) => {
      const bench = window.__agnesStreamBench
      if (!bench) throw new Error('chat.js did not export window.__agnesStreamBench')
      document.body.dataset.streamBlockSealing = sealing ? '1' : '0'
      const marked = window.marked
      const originalParse = marked.parse
      let parseCalls = 0
      let parsedChars = 0
      marked.parse = function (src: string, ...rest: unknown[]) {
        parseCalls += 1
        parsedChars += (src || '').length
        return originalParse.call(this, src, ...rest)
      }
      const messages = document.getElementById('chat-messages')
      if (!messages) throw new Error('#chat-messages is missing')
      let removedNodes = 0
      let addedNodes = 0
      const count = (records: MutationRecord[]) => {
        for (const r of records) {
          removedNodes += r.removedNodes.length
          addedNodes += r.addedNodes.length
        }
      }
      const observer = new MutationObserver(count)
      observer.observe(messages, { childList: true, subtree: true })
      let ticks = 0
      try {
        bench.reset()
        for (let i = 0; i < text.length; i += chunk) {
          bench.appendToken(text.slice(i, i + chunk))
          bench.renderNow()
          ticks += 1
        }
        count(observer.takeRecords())
      } finally {
        observer.disconnect()
        marked.parse = originalParse
      }
      const body = bench.currentBody()
      if (!body) throw new Error('no streaming bubble after the replay')
      const streamedHtml = body.innerHTML
      const finalNodes = body.querySelectorAll('*').length
      // What ONE render of the whole answer paints — the reference the streamed bubble must
      // match block for block. Same renderer, same table pass, one call.
      const scratch = document.createElement('div')
      scratch.innerHTML = bench.renderAnswerMarkdown(text)
      bench.enhanceTables(scratch)
      const expectedHtml = scratch.innerHTML
      bench.reset()
      delete document.body.dataset.streamBlockSealing
      return {
        answerChars: text.length,
        ticks,
        parseCalls,
        parsedChars,
        removedNodes,
        addedNodes,
        finalNodes,
        streamedHtml,
        expectedHtml,
      }
    },
    { text, chunk: CHUNK_CHARS, sealing },
  )
}

function annotate(result: BenchResult): { parseAmplification: number; nodeChurn: number } {
  const parseAmplification = result.parsedChars / result.answerChars
  const nodeChurn = result.removedNodes / Math.max(1, result.finalNodes)
  test.info().annotations.push(
    {
      type: 'parse amplification',
      description: `${parseAmplification.toFixed(1)}× (${result.parsedChars} chars over ${result.ticks} ticks)`,
    },
    {
      type: 'node churn',
      description: `${nodeChurn.toFixed(1)}× (${result.removedNodes} removed, ${result.finalNodes} final)`,
    },
  )
  return { parseAmplification, nodeChurn }
}

test.describe('chat streaming render: bounded re-parse and re-paint', () => {
  test('replaying a long answer stays inside the ratchet and paints what a full render paints', async ({
    page,
  }) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.addInitScript(() => {
      window.__AGNES_STREAM_BENCH__ = true
    })
    await gotoSettled(page, '/chat', entry('/chat'))
    expect(errors, 'an uncaught error during the chat page bootstrap').toEqual([])

    const text = corpus()
    const result = await replay(page, text, true)

    expect(errors, 'an uncaught error while streaming').toEqual([])
    expect(
      result.answerChars,
      'the corpus must stay long enough to make the quadratic visible',
    ).toBeGreaterThan(15_000)
    expect(result.ticks).toBeGreaterThan(100)
    expect(
      result.parseCalls,
      'nothing was parsed — the hook is not wired to marked',
    ).toBeGreaterThan(0)

    const { parseAmplification, nodeChurn } = annotate(result)
    expect(
      parseAmplification,
      `marked.parse saw ${parseAmplification.toFixed(1)}× the answer over ${result.ticks} ticks; the ratchet is ${PARSE_AMPLIFICATION_MAX}×. ` +
        'The painter is re-parsing text that was already sealed.',
    ).toBeLessThanOrEqual(PARSE_AMPLIFICATION_MAX)
    expect(
      nodeChurn,
      `${result.removedNodes} nodes were torn down to paint a bubble of ${result.finalNodes}; the ratchet is ${NODE_CHURN_MAX}×. ` +
        'The painter is replacing DOM that was already final.',
    ).toBeLessThanOrEqual(NODE_CHURN_MAX)

    // Correctness: what the reader has on screen when the last delta lands is exactly what one
    // render of the whole answer would have painted — sealing blocks may never change the
    // rendering, only when it happens.
    expect(result.streamedHtml).toBe(result.expectedHtml)
  })

  test('with the kill switch off the previous painter still paints the same answer', async ({
    page,
  }) => {
    // The switch exists so an operator can fall back if a streamed answer ever renders wrongly
    // under sealing; a fallback that had rotted would be worse than none. No ratchet here — the
    // whole point of the old painter is that it is quadratic — only the identity of the output,
    // and the measurement on the record so the ratchet's bounds can be read against it.
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.addInitScript(() => {
      window.__AGNES_STREAM_BENCH__ = true
    })
    await gotoSettled(page, '/chat', entry('/chat'))

    const result = await replay(page, corpus(), false)

    expect(errors, 'an uncaught error while streaming').toEqual([])
    const { parseAmplification } = annotate(result)
    expect(
      parseAmplification,
      'the switch is not reaching the painter — the legacy path re-parses everything every tick',
    ).toBeGreaterThan(PARSE_AMPLIFICATION_MAX)
    expect(result.streamedHtml).toBe(result.expectedHtml)
  })
})
