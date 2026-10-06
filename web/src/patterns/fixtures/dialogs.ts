export const dialogDocs = {
  docs: { story: { inline: false, iframeHeight: 420 } },
} as const

export const samplePackage = {
  name: 'Sales orders',
  owner: 'jane.doe@example.com',
  tables: ['orders', 'order_lines', 'customers'],
} as const

export const sampleGroups = ['Marketing analytics', 'Finance', 'Everyone'] as const
