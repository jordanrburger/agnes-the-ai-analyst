export const IDENTITY_COPY = {
  owner: {
    label: 'Owner (you)',
    oneLiner: 'The app reads data with your access.',
    long: 'The app reads data as you, the owner. Everyone who opens the app sees what you are allowed to see, even people who could not query that data themselves. Choose this when the app shows the same numbers to everybody.',
  },
  viewer: {
    label: 'Viewer (each person)',
    oneLiner: 'The app reads data with the access of whoever opens it.',
    long: 'The app reads data as each person who opens it. Everyone sees only what they are allowed to see, and row-level rules apply to them personally. Choose this for personal or team reports. People without access to the data see less, or nothing.',
  },
} as const

export const OWNER_SHARED_WARNING = 'Everyone who can open this app sees what you can see.'
