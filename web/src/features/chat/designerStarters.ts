import type { Starter, StarterRow } from './starters'

const ADD_STEP = 'Add a step after the step called '
const ADD_STEP_BLANK = 'step name'

export const DESIGNER_LABEL = 'Workflow designer'

export const designerStarters: StarterRow = {
  starters: [
    {
      id: 'designer-explain',
      label: 'Explain what this workflow does',
      reason: '',
      text: 'Explain what this workflow does, step by step.',
      blank: null,
    },
    {
      id: 'designer-ready',
      label: 'Is it ready to activate?',
      reason: '',
      text: 'Is the latest saved version ready to activate? Check it and tell me what blocks it and who can fix it.',
      blank: null,
    },
    {
      id: 'designer-run',
      label: 'What happened in a run?',
      reason: '',
      text: 'What happened in the run I have open, or in the latest run? Tell me which step stopped it, why, and what I can do.',
      blank: null,
    },
    {
      id: 'designer-add',
      label: 'Add a step after ...',
      reason: '',
      text: ADD_STEP + ADD_STEP_BLANK,
      blank: [ADD_STEP.length, ADD_STEP.length + ADD_STEP_BLANK.length],
    },
  ] satisfies Starter[],
  note: null,
}
