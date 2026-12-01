export type LandingMode = 'generic' | 'designer' | 'none'

export const landingMode = ({
  workflow,
  embeddedAgent,
  started,
}: {
  workflow: string | undefined
  embeddedAgent: string | null
  started: boolean
}): LandingMode => {
  if (started) return 'none'
  if (workflow !== undefined) return 'designer'
  return embeddedAgent === null ? 'generic' : 'none'
}

export const threadHeaderTitle = ({
  workflow,
  chatId,
  embeddedAgent,
  title,
  agentLabel,
  topic = false,
}: {
  workflow: string | undefined
  chatId: string | null
  embeddedAgent: string | null
  title: string
  agentLabel: string
  topic?: boolean
}): string => (workflow === undefined && !topic && !(chatId && !embeddedAgent) ? agentLabel : title)

export const bypassesOnboarding = (workflow: string | undefined): boolean => workflow !== undefined
