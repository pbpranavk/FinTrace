import { expect, test } from '@playwright/test'

const events = [
  { type: 'trace', kind: 'stage', stage: 'planner', status: 'running' },
  { type: 'plan', plan: { question: 'AAPL revenue', filing_query: 'AAPL revenue', facts: [{ ticker: 'AAPL', metric: 'revenue', fiscal_year: 2024, fiscal_period: 'FY', unit: 'USD', period_start: '2023-10-01', period_end: '2024-09-28' }], calculations: [] } },
  { type: 'trace', kind: 'tool_call', stage: 'quant_analyst', status: 'running', tool: 'get_financial_facts', arguments: { ticker: 'AAPL', metric: 'revenue', limit: 500 } },
  { type: 'trace', kind: 'tool_result', stage: 'quant_analyst', status: 'completed', tool: 'get_financial_facts', count: 3 },
  { type: 'memo', memo: { status: 'verified', question: 'AAPL FY2024 revenue', summary: 'Requested facts verified against indexed SEC evidence.', facts: [{ request: { ticker: 'AAPL', metric: 'revenue', fiscal_year: 2024, fiscal_period: 'FY', unit: 'USD', period_start: '2023-10-01', period_end: '2024-09-28' }, value: '391035000000', fact_id: 'fact-2024', accession_number: 'filing-2026', reporting_fiscal_year: 2026, reporting_fiscal_period: 'FY' }], calculations: [], filing_evidence: [{ chunk_id: 'chunk-1', accession_number: 'filing-2026', ticker: 'AAPL', form_type: '10-K', content: 'Revenue for the fiscal year ended September 28, 2024.', source_url: 'https://www.sec.gov/Archives/filing.htm' }], missing_facts: [], attempts: 1 } },
]
function sse(items: unknown[]) {
  return items.map(item => {
    const value = item as { type: string }
    return `event: ${value.type}\ndata: ${JSON.stringify({ ...value, timestamp: '2026-12-22T20:00:00Z' })}\n\n`
  }).join('') + 'event: done\ndata: {}\n\n'
}

test.beforeEach(async ({ page }) => {
  await page.route('**/api/health', route => route.fulfill({ json: { status: 'ok' } }))
})

test('research, live activity, evidence, and memo export', async ({ page }) => {
  await page.route('**/api/research', route => route.fulfill({ contentType: 'text/event-stream', body: sse(events) }))
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Better questions. Clearer evidence.' })).toBeVisible()
  await page.screenshot({ path: 'test-results/research-empty.png', fullPage: true })
  await page.getByRole('button', { name: 'Try Apple’s FY2024 revenue' }).click()
  await page.getByRole('button', { name: 'Run research' }).click()
  await expect(page.getByText('Evidence verified', { exact: true })).toBeVisible()
  await expect(page.getByText('$391,035,000,000', { exact: true })).toBeVisible()
  await expect(page.getByText('get_financial_facts', { exact: true }).first()).toBeVisible()
  await page.locator('summary').filter({ hasText: 'Request parameters' }).click()
  await expect(page.getByText('"ticker": "AAPL"', { exact: false })).toBeVisible()
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Export memo as JSON' }).click()
  expect((await download).suggestedFilename()).toMatch(/^fintrace-memo-/)
  await page.screenshot({ path: 'test-results/research-memo.png', fullPage: true })
  await page.getByRole('tab', { name: 'Sources' }).click()
  await expect(page.getByRole('link', { name: 'Open source 1 SEC filing' })).toHaveAttribute('href', 'https://www.sec.gov/Archives/filing.htm')
  await page.getByRole('button', { name: 'Inspect excerpt' }).click()
  await expect(page.getByRole('button', { name: 'Collapse excerpt' })).toBeVisible()
  expect(errors).toEqual([])
})

test('mobile, refusal, and actionable server errors', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route('**/api/research', route => route.fulfill({ contentType: 'text/event-stream', body: sse([{ type: 'memo', memo: { status: 'refused', question: 'AAPL FY2023 revenue', summary: 'Missing evidence.', facts: [], calculations: [], filing_evidence: [], missing_facts: ['FY2023 revenue is not indexed.'], attempts: 2 } }]) }))
  await page.goto('/')
  await page.getByRole('textbox', { name: 'What would you like to investigate?' }).fill('AAPL FY2023 revenue')
  await page.getByRole('button', { name: 'Run research' }).click()
  await expect(page.getByText('Evidence incomplete', { exact: true })).toBeVisible()
  await expect(page.getByText('FY2023 revenue is not indexed.', { exact: true })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  await page.screenshot({ path: 'test-results/research-mobile.png', fullPage: true })
  await page.route('**/api/research', route => route.fulfill({ contentType: 'text/event-stream', body: sse([{ type: 'error', message: 'Research could not complete. Please try again.' }]) }))
  await page.getByRole('button', { name: 'Run research' }).click()
  await expect(page.getByRole('alert')).toContainText('Research could not complete.')
  await page.getByRole('button', { name: 'Dismiss error' }).click()
  await expect(page.getByRole('alert')).toHaveCount(0)
})

test('does not mark an interrupted stream as a completed memo', async ({ page }) => {
  await page.route('**/api/research', route => route.fulfill({ contentType: 'text/event-stream', body: 'event: trace\ndata: {"type":"trace","kind":"stage","stage":"planner","status":"running","timestamp":"2026-12-22T20:00:00Z"}\n\n' }))
  await page.goto('/')
  await page.getByRole('button', { name: 'Try Apple’s FY2024 revenue' }).click()
  await page.getByRole('button', { name: 'Run research' }).click()
  await expect(page.getByRole('alert')).toContainText('connection ended before a validated memo')
  await expect(page.getByText('Evidence verified', { exact: true })).toHaveCount(0)
})
