export async function seed(): Promise<{ path: string }> {
  return {
    path: '/cli/auth/start?port=54321&state=abcdefghijklmnopqrstuvwx&code_challenge=E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM&code_challenge_method=S256',
  }
}
