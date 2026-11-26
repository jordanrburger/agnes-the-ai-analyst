import { Button } from '@keboola/design'
import { CircleQuestionMarkIcon } from '@keboola/design/icons'
import { useState } from 'react'
import { DialogShell, IconButton } from '../../patterns'
import { TERMS } from './model'
import { TextRows } from './TextRows'

export function OntologyHelp() {
  const [open, setOpen] = useState(false)
  return (
    <>
      <IconButton
        label="What the words on this page mean"
        variant="invisible"
        size="icon-sm"
        onClick={() => setOpen(true)}
      >
        <CircleQuestionMarkIcon aria-hidden size={16} />
      </IconButton>
      <DialogShell
        open={open}
        title="What the words on this page mean"
        size="large"
        onDismiss={() => setOpen(false)}
        actions={
          <Button type="button" variant="invisible" onClick={() => setOpen(false)}>
            Close
          </Button>
        }
      >
        <TextRows
          label="Terms"
          rows={TERMS.map((term) => ({ key: term.label, title: term.label, body: term.value }))}
        />
      </DialogShell>
    </>
  )
}
