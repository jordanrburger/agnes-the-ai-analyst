export async function seed(): Promise<{ path: string }> {
  return { path: '/cli/auth/start?port=54321&state=abcdefghijklmnopqrstuvwx' }
}
