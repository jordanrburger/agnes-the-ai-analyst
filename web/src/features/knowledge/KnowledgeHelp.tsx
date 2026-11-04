import { Button } from '@keboola/design'
import { Info as InfoIcon } from '@keboola/design/icons'
import { useState } from 'react'
import { AppLink, DialogShell, IconButton, StatusMark } from '../../patterns'
import { knowledgeStatus } from './KnowledgeStatus'
import './KnowledgeHome.css'

const STATUSES = [
  { tone: 'ready', label: 'Agreed', text: 'A decider or owner agreed it. Agents follow it.' },
  { tone: 'paused', label: 'Waiting', text: 'Someone still has to decide or confirm it.' },
  {
    tone: 'nothing-new',
    label: 'Checked',
    text: 'Checked against the data recently and still holds.',
  },
  {
    tone: 'draft',
    label: 'Not reviewed',
    text: 'Nobody has reviewed it yet. Agents may still use it.',
  },
  { tone: 'needs-you', label: 'Out of date', text: 'Something newer replaced it.' },
  {
    tone: 'failed',
    label: 'Conflict',
    text: 'Two items disagree, so agents can’t tell which is right.',
  },
] as const

export function KnowledgeHelp({ labelled = false }: { labelled?: boolean }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      {labelled ? (
        <Button type="button" variant="invisible" size="small" onClick={() => setOpen(true)}>
          <InfoIcon aria-hidden size={16} />
          How Knowledge works
        </Button>
      ) : (
        <IconButton
          label="How Knowledge works"
          variant="invisible"
          size="small"
          onClick={() => setOpen(true)}
        >
          <InfoIcon aria-hidden size={16} />
        </IconButton>
      )}
      <DialogShell
        open={open}
        title="How Knowledge works"
        onDismiss={() => setOpen(false)}
        actions={
          <Button type="button" variant="invisible" onClick={() => setOpen(false)}>
            Close
          </Button>
        }
      >
        <p>
          A <strong>topic</strong> gathers everything about one business idea: its definition, the
          decisions about it, what Agnes learned, ready answers and the data that uses it.{' '}
          <strong>Everything</strong> lists every item by kind, including the data and documents
          Agnes reads.
        </p>
        <ul className="knowledge-help__list">
          {STATUSES.map((s) => (
            <li key={s.label}>
              <StatusMark {...knowledgeStatus({ tone: s.tone, label: s.label })} />
              <span>{s.text}</span>
            </li>
          ))}
        </ul>
        <p>
          Anything waiting on you, like confirming a decision or settling a conflict, is listed at
          the top of Knowledge and in <AppLink href="/inbox">Inbox</AppLink>.
        </p>
      </DialogShell>
    </>
  )
}
