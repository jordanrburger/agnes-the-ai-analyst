import { Button } from '@keboola/design'
import { Info as InfoIcon } from '@keboola/design/icons'
import { useState } from 'react'
import { DialogShell, IconButton, ListRow } from '../../patterns'

const TITLE = 'How Brain Score works'

function rows(brand: string) {
  return [
    {
      key: 'set',
      title: 'A set',
      body: `Questions with the answers you expect, and the people ${brand} answers them as. Every run is kept, so runs compare.`,
    },
    {
      key: 'score',
      title: 'The score',
      body: 'From 0 to 100 for one run: full for a right answer by a trusted path, less for a sourced or improvised one, none for a wrong one.',
    },
    {
      key: 'marks',
      title: 'The marks',
      body: 'Each answer gets one: Right, Wrong, "Refused, as expected" where the person must not get an answer, Leak (a figure the person must not see), Asked back, Answer changed (waits for you to confirm it), Needs a look, Incomplete, Skipped (the budget ran out or the run was stopped first) or Failed. Refusals and leaks count on their own lines, never in the score.',
    },
    {
      key: 'cost',
      title: 'Cost',
      body: 'A run asks every question as every person in it. You see about what it costs before it starts, and it stops at the budget.',
    },
    {
      key: 'people',
      title: 'People',
      body: `${brand} answers as that person, with their access and with admin powers off. You add only people you may view as, and a run never shows in their history.`,
    },
  ]
}

export function BrainScoreHelp({ brand }: { brand: string }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <IconButton label={TITLE} variant="invisible" size="small" onClick={() => setOpen(true)}>
        <InfoIcon aria-hidden size={16} />
      </IconButton>
      <DialogShell
        open={open}
        title={TITLE}
        onDismiss={() => setOpen(false)}
        actions={
          <Button type="button" onClick={() => setOpen(false)}>
            Got it
          </Button>
        }
      >
        <div role="list" aria-label={TITLE}>
          {rows(brand).map((row) => (
            <div role="listitem" key={row.key}>
              <ListRow interactive={false} title={row.title} sub={row.body} clamp={6} />
            </div>
          ))}
        </div>
      </DialogShell>
    </>
  )
}
