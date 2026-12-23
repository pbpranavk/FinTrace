export type FactRequest = {
  ticker: string; metric: string; fiscal_year: number; fiscal_period: string;
  unit: string; period_start: string | null; period_end: string;
}
export type Plan = {
  question: string; filing_query: string; facts: FactRequest[];
  calculations: { name: string; operation: string; left: number; right: number }[];
}
export type Fact = {
  request: FactRequest; value: string; fact_id: string; accession_number: string;
  reporting_fiscal_year: number | null; reporting_fiscal_period: string | null;
}
export type Evidence = {
  chunk_id: string; accession_number: string; ticker?: string; form_type?: string;
  section?: string; content: string; source_url: string; filing_date?: string;
}
export type Memo = {
  status: 'verified' | 'refused'; question: string; summary: string; facts: Fact[];
  calculations: { name: string; value: string; unit: string; fact_ids: string[] }[];
  filing_evidence: Evidence[]; missing_facts: string[]; attempts: number;
}
export type Trace = {
  type: 'trace'; kind: 'stage' | 'tool_call' | 'tool_result' | 'retry'; stage: string;
  status: 'running' | 'completed' | 'failed'; attempt?: number; tool?: string;
  arguments?: Record<string, unknown>; count?: number; issues?: string[]; timestamp: string;
}
export type StreamEvent = Trace | { type: 'plan'; plan: Plan; timestamp: string }
  | { type: 'memo'; memo: Memo; timestamp: string } | { type: 'error'; message: string }

export function safeUrl(value: string | undefined): string | undefined {
  if (!value) return undefined
  try { const url = new URL(value); return url.protocol === 'https:' ? url.href : undefined }
  catch { return undefined }
}
