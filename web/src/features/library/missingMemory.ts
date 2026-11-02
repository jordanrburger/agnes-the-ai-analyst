const MEMORY_SECTION = 'memory_domain'

const ABOUT =
  'Memory is the knowledge your organization has written down for its agents — answers, decisions and how-tos.'

export interface MissingMemory {
  heading: string
  body: string
  action?: { label: string; href: string }
}

export const missingMemory = (
  sectionKeys: readonly string[] | undefined,
  requested: string | undefined,
  isAdmin: boolean,
): MissingMemory | null => {
  if (!sectionKeys || requested !== MEMORY_SECTION || sectionKeys.includes(MEMORY_SECTION))
    return null
  return isAdmin
    ? {
        heading: 'Nothing in Memory yet',
        body: `${ABOUT} You are the admin here: create a memory collection and share it with a group, and it appears here for everyone in that group.`,
        action: { label: 'Open corporate memory', href: '/admin/improvement/items' },
      }
    : {
        heading: 'Nothing in Memory yet',
        body: `${ABOUT} It shows up here once an admin shares a memory collection with one of your groups. Not sure who that is? Ask on your team channel.`,
      }
}
