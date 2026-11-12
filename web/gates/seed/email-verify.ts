export async function seed(): Promise<{ path: string }> {
  return { path: '/auth/email/verify?email=gate-verify%40example.com&token=gate-verify-token' }
}
