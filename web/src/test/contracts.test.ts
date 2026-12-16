import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

const codeSources = import.meta.glob('../**/*.{ts,tsx}', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>

const productionSources = Object.entries(codeSources).filter(
  ([path]) => !path.includes('.test.') && !path.endsWith('vite-env.d.ts'),
)

const TOKENS_CSS = readFileSync(join(process.cwd(), 'src/styles/tokens.css'), 'utf8')
const APP_CSS = readFileSync(join(process.cwd(), 'src/styles/app.css'), 'utf8')

const HEX_COLOUR = /#[0-9a-fA-F]{3,8}\b/
const BLOCKING_DIALOG = /window\.(confirm|alert|prompt)\s*\(/

describe('UI contracts', () => {
  it('keeps raw colours out of components and app.css; tokens.css owns the palette', () => {
    const offenders = productionSources
      .filter(([, source]) => HEX_COLOUR.test(source))
      .map(([path]) => path)

    expect(offenders).toEqual([])
    expect(APP_CSS).not.toMatch(HEX_COLOUR)
    expect(TOKENS_CSS).toMatch(HEX_COLOUR)
  })

  it('never uses blocking browser dialogs (inline confirmation states instead)', () => {
    const offenders = productionSources
      .filter(([, source]) => BLOCKING_DIALOG.test(source))
      .map(([path]) => path)

    expect(offenders).toEqual([])
  })
})
