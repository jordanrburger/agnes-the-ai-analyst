import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { StatusMark } from './StatusMark'
import { isMutedTone, runStatus, signInStatus, STATUS_WORDS, type StatusTone } from './statusWords'

const shapeOf = (container: HTMLElement) => container.querySelector('svg')?.innerHTML

describe('StatusMark', () => {
  it('says the status as real text, with a decorative shape for a problem', () => {
    const running = render(<StatusMark tone="running" />)
    expect(screen.getByText('Running')).toBeInTheDocument()
    expect(shapeOf(running.container)).toBeTruthy()
    const failed = render(<StatusMark tone="failed" />)
    expect(failed.container.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    expect(screen.queryByRole('img')).toBeNull()
  })

  it('keeps the tone colour when a page passes its own word', () => {
    const { container } = render(<StatusMark tone="needs-you" label="Needs you · Running" />)
    expect(screen.getByText('Needs you · Running')).toBeInTheDocument()
    expect(container.querySelector('.status-mark')).toHaveAttribute('data-colour', 'warning')
  })

  it('draws only the decorative mark when bare, and nothing for a settled state', () => {
    const failed = render(<StatusMark tone="failed" bare />)
    const running = render(<StatusMark tone="running" bare />)
    const done = render(<StatusMark tone="ready" bare />)
    expect(failed.container.firstElementChild).toHaveAttribute('aria-hidden', 'true')
    expect(failed.container).toHaveTextContent('')
    expect(running.container.firstElementChild).toHaveAttribute('aria-hidden', 'true')
    expect(done.container.firstElementChild).toBeNull()
  })

  it('draws problems as warning and error icons and settled states as the word alone', () => {
    const needs = render(<StatusMark tone="needs-you" />)
    const failed = render(<StatusMark tone="failed" />)
    const done = render(<StatusMark tone="ready" />)
    expect(shapeOf(needs.container)).toBeTruthy()
    expect(shapeOf(failed.container)).not.toBe(shapeOf(needs.container))
    expect(shapeOf(done.container)).toBeUndefined()
    expect(done.container).toHaveTextContent('Ready')
  })

  it.each([
    ['running', 'info'],
    ['failed', 'destructive'],
    ['needs-you', 'warning'],
    ['stuck', 'warning'],
    ['found', 'neutral'],
    ['nothing-new', 'neutral'],
    ['ready', 'success'],
    ['stopped', 'neutral'],
    ['paused', 'neutral'],
    ['draft', 'neutral'],
    ['unavailable', 'neutral'],
    ['scheduled', 'neutral'],
  ] as const)('paints %s as %s', (tone, status) => {
    const { container } = render(<StatusMark tone={tone} />)
    expect(container.querySelector('.status-mark')).toHaveAttribute('data-colour', status)
  })

  it('keeps an empty box and the word as tooltip when compact has no mark for the state', () => {
    const paused = render(<StatusMark tone="paused" compact />)
    expect(paused.container.querySelector('.status-mark__box')?.children).toHaveLength(0)
    expect(paused.container.firstElementChild).toHaveAttribute('title', 'Paused')
  })

  it('draws a spinner for running, a dot for found, and an empty box for nothing new', () => {
    const running = render(<StatusMark tone="running" compact />)
    const found = render(<StatusMark tone="found" compact />)
    const nothing = render(<StatusMark tone="nothing-new" compact />)
    expect(running.container.querySelector('.status-mark__spin')).not.toBeNull()
    expect(found.container.querySelector('.status-mark__dot')).not.toBeNull()
    expect(nothing.container.querySelector('.status-mark__box')?.children).toHaveLength(0)
    expect(nothing.container.firstElementChild).toHaveAttribute('title', 'Nothing new')
  })

  it('draws a larger mark in a header', () => {
    const { container } = render(<StatusMark tone="ready" size="md" />)
    expect(container.querySelector('.status-mark')).toHaveAttribute('data-size', 'md')
  })

  it('tells problems apart by shape when compact, keeping the word as tooltip and accessible text', () => {
    const stuck = render(<StatusMark tone="stuck" compact />)
    const failed = render(<StatusMark tone="failed" compact />)
    const stuckMark = stuck.container.firstElementChild as HTMLElement
    expect(stuckMark).toHaveAttribute('title', 'Running too long')
    expect(stuckMark).toHaveTextContent('Running too long')
    expect(shapeOf(stuck.container)).toBeTruthy()
    expect(shapeOf(failed.container)).not.toBe(shapeOf(stuck.container))
  })

  it('draws nothing for a settled state when quiet, and still flags what needs noticing', () => {
    const settled: StatusTone[] = ['ready', 'scheduled', 'stopped']
    for (const tone of settled) {
      const { container } = render(<StatusMark tone={tone} quiet />)
      expect(container).toBeEmptyDOMElement()
    }
    render(<StatusMark tone="draft" quiet />)
    expect(screen.getByText(STATUS_WORDS.draft)).toBeInTheDocument()
  })
})

describe('status words', () => {
  it('uses one word per state', () => {
    expect(STATUS_WORDS).toMatchObject({
      'needs-you': 'Needs you',
      failed: 'Failed',
      running: 'Running',
      draft: 'Draft',
      stopped: 'Stopped',
    })
  })

  it('reads a run status into a tone and a word', () => {
    expect(runStatus('cancelled')).toEqual({ tone: 'stopped', label: 'Stopped' })
    expect(runStatus('error')).toEqual({ tone: 'failed', label: 'Failed' })
    expect(runStatus('queued')).toEqual({ tone: 'running', label: 'Queued' })
    expect(runStatus('needs_input')).toEqual({ tone: 'needs-you', label: 'Needs you' })
    expect(runStatus('needs_attention')).toEqual({ tone: 'needs-you', label: 'Needs you' })
  })

  it('reads a finished run by its report, falling back to found', () => {
    expect(runStatus('succeeded', 'none').tone).toBe('nothing-new')
    expect(runStatus('succeeded', 'findings')).toEqual({ tone: 'found', label: 'Found something' })
    expect(runStatus('succeeded').tone).toBe('found')
    expect(runStatus('succeeded', 'problem').tone).toBe('failed')
    expect(runStatus('succeeded', 'question').tone).toBe('needs-you')
    expect(isMutedTone('nothing-new')).toBe(true)
    expect(isMutedTone('found')).toBe(false)
  })
})

describe('sign-in status', () => {
  it('marks a missing or expired sign-in amber and a working one green', () => {
    expect(signInStatus('needed')).toEqual({ label: 'Sign in needed', color: 'amber-inverse' })
    expect(signInStatus('expired')).toEqual({ label: 'Sign-in expired', color: 'amber-inverse' })
    expect(signInStatus('connected')).toEqual({ label: 'Connected', color: 'green-inverse' })
  })
})
