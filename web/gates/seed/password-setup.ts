export async function seed(): Promise<{ path: string }> {
  return { path: '/auth/password/setup?email=gate-setup%40example.com&token=gate-setup-token' }
}
