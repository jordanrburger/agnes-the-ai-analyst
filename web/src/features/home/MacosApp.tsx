import { Button, ButtonInline } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { Note } from '../../patterns'
import type { HomeApi, MacosAppVariant } from './api'
import { Callout, Code } from './parts'

function megabytes(variant: MacosAppVariant) {
  return `${Math.round(variant.size / 1048576)} MB`
}

function open(href: string) {
  window.location.assign(href)
}

export function MacosApp({
  client,
  brandShort,
  connectUrl,
}: {
  client: HomeApi
  brandShort: string
  connectUrl: string | null
}) {
  const release = useQuery({
    queryKey: ['home', 'macos-app'],
    queryFn: () => client.macosApp(),
    retry: false,
  })
  const app = release.data
  if (!app?.available) return null
  const variants = app.variants ?? []
  const variant = (id: MacosAppVariant['id']) => variants.find((item) => item.id === id)
  const appleSilicon = variant('arm64')
  const intel = variant('x86_64')
  const light = variant('lite')
  if (!appleSilicon || !intel || !light) return null

  return (
    <section className="tw:flex tw:flex-col tw:gap-3 tw:text-sm" id="macos-app">
      <h3 className="tw:m-0 tw:text-base tw:font-semibold tw:text-foreground">macOS app</h3>
      <p className="tw:m-0 tw:max-w-prose">
        A native {brandShort} app for your Mac. The Apple Silicon and Intel downloads come with
        their own copy of the {brandShort} CLI, so there is nothing else to install. Version{' '}
        {app.version} · macOS {app.min_macos} or later.
      </p>
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        <Button type="button" onClick={() => open(appleSilicon.download_path)}>
          Apple Silicon (M1 and later) · {megabytes(appleSilicon)}
        </Button>
        <Button type="button" variant="secondary" onClick={() => open(intel.download_path)}>
          Intel · {megabytes(intel)}
        </Button>
      </div>
      <p className="tw:m-0 tw:text-muted-foreground">
        Not sure which Mac you have? Choose the Apple menu → <strong>About This Mac</strong>. A Mac
        that lists a <strong>Chip</strong> (Apple M1, M2 and later) is Apple Silicon; one that lists
        a <strong>Processor</strong> (Intel Core) is Intel.
      </p>
      <p className="tw:m-0 tw:text-muted-foreground">
        Already have the {brandShort} CLI?{' '}
        <ButtonInline onClick={() => open(light.download_path)}>
          Download the light version
        </ButtonInline>{' '}
        ({megabytes(light)}, Apple Silicon and Intel). It does not include the CLI and uses the one
        you installed.
      </p>
      <ol className="tw:m-0 tw:pl-5">
        <li>
          Unzip the download and move <Code>Agnes.app</Code> to your Applications folder.
        </li>
        <li>
          Open the app once. If macOS blocks it because Apple cannot verify it, open{' '}
          <strong>System Settings → Privacy &amp; Security</strong>, find the message about the app,
          choose <strong>Open Anyway</strong> and confirm. The button stays there for about an hour
          after you tried to open the app.
        </li>
        <li>
          Choose <strong>Sign in</strong> and finish signing in in your browser. The app is ready.
        </li>
      </ol>
      <Note tone="neutral">
        This preview is not Developer ID signed or notarized by Apple. Your organization's device
        policy may prevent it from opening; if no approval is available, contact your IT team.
      </Note>
      {connectUrl ? (
        <p className="tw:m-0">
          Already installed?{' '}
          <ButtonInline onClick={() => open(connectUrl)}>Open in the {brandShort} app</ButtonInline>{' '}
          to sign in to this instance. The link only names this instance; the app asks you to
          confirm before it does anything.
        </p>
      ) : null}
      <Callout title="From a terminal instead">
        <Code>agnes desktop download</Code> picks the right one for this computer, saves it and
        checks it for you (<Code>--lite</Code> for the light version).
      </Callout>
      <div className="tw:flex tw:flex-col tw:gap-1 tw:text-muted-foreground">
        <span>SHA-256 checksums:</span>
        <span>
          Apple Silicon: <Code>{appleSilicon.sha256}</Code>
        </span>
        <span>
          Intel: <Code>{intel.sha256}</Code>
        </span>
        <span>
          Light: <Code>{light.sha256}</Code>
        </span>
      </div>
    </section>
  )
}
