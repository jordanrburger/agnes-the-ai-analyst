import type { PeopleGroup } from './peopleView'

export type HelpedView = PeopleGroup | 'everyone' | 'needs_fixing'

interface ViewHelp {
  hint: string
  shows: string
  list: string
}

const OPENS =
  'The chart opens the way to them and fades everyone else; the number on a card counts the matches under it.'

export const VIEW_HELP: Record<HelpedView, ViewHelp> = {
  everyone: {
    hint: 'The whole company',
    shows:
      'The whole company from the top down, with your own line open. Open a card to see who reports to that person.',
    list: 'Everyone in the directory and the agents you can see.',
  },
  my_unit: {
    hint: 'Your unit and the units under it',
    shows: 'Lights up the people and agents in your unit and the units under it.',
    list: 'The people and agents in your unit and the units under it.',
  },
  leads: {
    hint: 'Everyone someone reports to',
    shows: 'Lights up everyone someone reports to.',
    list: 'Everyone someone reports to.',
  },
  agents: {
    hint: 'Agents and who answers for them',
    shows: 'Lights up the agents you can see, each under the person who answers for it.',
    list: 'Only agents, each with the person who answers for it.',
  },
  needs_fixing: {
    hint: 'Directory entries to fix',
    shows:
      'Lights up the people whose place in the directory needs fixing: no manager, a manager the directory does not list, a loop of managers, or an account that is deactivated or no longer reported. Each card says what is wrong.',
    list: 'People whose place in the directory needs fixing; each row says what is wrong.',
  },
}

export function viewHint(view: HelpedView): string {
  return VIEW_HELP[view].hint
}

const STARTED =
  'Everyone under the person the chart starts from. Open a card to see who reports to that person; Up to moves the start one level up.'

export function chartHelp(view: HelpedView, started = false): string {
  const help = VIEW_HELP[view]
  if (view !== 'everyone') return `${help.shows} ${OPENS}`
  return started ? STARTED : help.shows
}

export function listHelp(view: HelpedView): string {
  return VIEW_HELP[view].list
}
