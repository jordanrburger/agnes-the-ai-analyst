import { TooltipProvider } from '@keboola/design'
import { act, render } from '@testing-library/react'
import type { ComponentProps } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { AnswerMarkdown } from './AnswerMarkdown'
import { StreamSealingContext } from './streamSealing'

const PARSE_AMPLIFICATION_MAX = 6
const NODE_CHURN_MAX = 1.5
const CHUNK_CHARS = 100

const parsed = vi.hoisted(() => ({ chars: 0 }))

vi.mock('../../patterns/markdown', async (importOriginal) => {
  const original = await importOriginal<typeof import('../../patterns/markdown')>()
  const Block = (props: ComponentProps<typeof original.Markdown.Block>) => {
    parsed.chars += String(props.children ?? '').length
    return <original.Markdown.Block {...props} />
  }
  return { ...original, Markdown: Object.assign({}, original.Markdown, { Block }) }
})

const corpus = (): string => {
  const parts: string[] = ['# Quarterly revenue review\n\n']
  for (let s = 1; s <= 4; s++) {
    parts.push(`## Segment ${s}: what moved\n\n`)
    for (let p = 0; p < 3; p++) {
      parts.push(
        `Segment ${s} closed paragraph ${p + 1} with **steady growth** in the core cohort, ` +
          'while the long tail of smaller accounts contributed a `variable` share that depends on ' +
          'the renewal calendar, so the numbers line up with the finance dashboard to the cent.\n\n',
      )
    }
    for (let i = 1; i <= 4; i++) parts.push(`${i}. Driver ${i} for segment ${s}.\n\n`)
    parts.push('- tight item one\n- tight item two\n- tight item three\n\n')
    parts.push(
      `- Segment ${s} kept its largest account.\n\n  The renewal landed a quarter ahead of plan.\n\n`,
    )
    parts.push('| Month | Segment | MRR (USD) | Net new |\n|---|---|---:|---:|\n')
    for (let r = 1; r <= 12; r++)
      parts.push(`| 2026-${r} | S${s} | ${100000 + r * 1375} | ${r * 37} |\n`)
    parts.push('\n> The table is sorted by month.\n\n')
    parts.push(
      `\`\`\`sql\nSELECT month,\n       SUM(mrr)\n\nFROM revenue_monthly\nWHERE segment = 'S${s}';\n\`\`\`\n\n`,
    )
  }
  parts.push('## Summary\n\nEvery segment grew.\n')
  return parts.join('')
}

const replay = (sealing: boolean) => {
  const text = corpus()
  const view = (shown: string, streaming: boolean) => (
    <TooltipProvider>
      <StreamSealingContext.Provider value={sealing}>
        <AnswerMarkdown text={shown} streaming={streaming} />
      </StreamSealingContext.Provider>
    </TooltipProvider>
  )
  const { container, rerender, unmount } = render(view('', true))
  let removed = 0
  const observer = new MutationObserver((records) => {
    for (const record of records) removed += record.removedNodes.length
  })
  observer.observe(container, { childList: true, subtree: true })
  parsed.chars = 0
  for (let end = CHUNK_CHARS; end < text.length + CHUNK_CHARS; end += CHUNK_CHARS) {
    act(() => rerender(view(text.slice(0, end), true)))
  }
  act(() => rerender(view(text, false)))
  observer.takeRecords().forEach((record) => (removed += record.removedNodes.length))
  observer.disconnect()
  const nodes = container.querySelectorAll('*').length
  const streamed = container.textContent
  unmount()
  const fresh = render(view(text, false))
  const expected = fresh.container.textContent
  fresh.unmount()
  return { parse: parsed.chars / text.length, churn: removed / nodes, streamed, expected }
}

describe('streaming answer cost ratchet', () => {
  it('parses and rebuilds a long answer a bounded number of times', () => {
    const sealed = replay(true)
    expect(sealed.parse).toBeLessThanOrEqual(PARSE_AMPLIFICATION_MAX)
    expect(sealed.churn).toBeLessThanOrEqual(NODE_CHURN_MAX)
    expect(sealed.streamed).toBe(sealed.expected)
  })

  it('measures the cost the sealing saves', () => {
    const whole = replay(false)
    expect(whole.parse).toBeGreaterThan(PARSE_AMPLIFICATION_MAX)
    expect(whole.streamed).toBe(whole.expected)
  })
})
