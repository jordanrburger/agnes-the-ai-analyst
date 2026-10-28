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

export const bypassesOnboarding = (workflow: string | undefined): boolean => workflow !== undefined
