import { useEffect, useRef, useState } from 'react'
import {
  Activity, ArrowDownToLine, ArrowRight, ArrowUpRight, BookOpen, Braces, Check,
  CheckCheck, ChevronDown, ChevronRight, CircleHelp, Clock3, FileCheck2,
  FileText, Layers3, LoaderCircle, PanelRightClose, Radio, Search, ShieldCheck,
  Sparkles, Square, Terminal, TriangleAlert, X,
} from 'lucide-react'
import type { Evidence, Fact, Memo, Plan, StreamEvent, Trace } from './types'
import { safeUrl } from './types'
import { readSSE } from './stream'

const examples = [
  { ticker: 'AAPL', name: 'Apple Inc.', mark: 'A', prompt: 'Report AAPL FY2024 revenue in USD for October 1, 2023 through September 28, 2024, using indexed SEC filings.', detail: 'Annual revenue', color: 'apple' },
  { ticker: 'MSFT', name: 'Microsoft', mark: 'M', prompt: 'Report MSFT FY2024 revenue in USD for July 1, 2023 through June 30, 2024, using indexed SEC filings.', detail: 'Annual revenue', color: 'microsoft' },
  { ticker: 'NVDA', name: 'NVIDIA', mark: 'N', prompt: 'Report NVDA FY2024 revenue in USD for January 30, 2023 through January 28, 2024, using indexed SEC filings.', detail: 'Annual revenue', color: 'nvidia' },
]
const steps = ['Plan the research', 'Retrieve evidence', 'Verify the numbers', 'Write the memo']
const labels: Record<string, string> = {
  planner: 'Research planner', retrieval: 'Parallel evidence queries', filing_retriever: 'Filing retriever',
  quant_analyst: 'Quantitative analyst', critic: 'Verification critic', synthesizer: 'Memo synthesizer',
}
const metricLabel = (value: string) => value.replaceAll('_', ' ').replace(/^./, c => c.toUpperCase())
function number(value: string, unit: string): string {
  const parsed = Number(value)
  if (!Number.isFinite(parsed)) return value
  if (unit === 'USD') return '$' + parsed.toLocaleString('en-US', { maximumFractionDigits: 2 })
  return parsed.toLocaleString('en-US', { maximumFractionDigits: 4 }) + (unit === '%' ? '%' : ` ${unit}`)
}
function date(value: string) {
  return new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' }).format(new Date(value + 'T00:00:00Z'))
}
function sourceFor(fact: Fact, sources: Evidence[]) {
  return sources.find(source => source.accession_number === fact.accession_number)
}

function EvidenceCard({ source, index }: { source: Evidence; index: number }) {
  const [expanded, setExpanded] = useState(false)
  const url = safeUrl(source.source_url)
  return <article className="source-card" id={`source-${source.chunk_id}`}>
    <div className="source-top"><span className="source-number">{String(index + 1).padStart(2, '0')}</span>
      <div className="source-info"><strong>{source.ticker || 'SEC'} · {source.form_type || 'SEC filing'}</strong>
        <span>{source.filing_date ? date(source.filing_date) : source.accession_number}</span></div>
      {url && <a className="source-link" href={url} target="_blank" rel="noreferrer" aria-label={`Open source ${index + 1} SEC filing`}><ArrowUpRight size={17} /></a>}
    </div>
    <p className={expanded ? 'excerpt expanded' : 'excerpt'}>{source.content}</p>
    <button className="text-button" onClick={() => setExpanded(!expanded)}>{expanded ? 'Collapse excerpt' : 'Inspect excerpt'}<ChevronDown size={13} className={expanded ? 'rotated' : ''} /></button>
  </article>
}

function MemoView({ memo, exportMemo }: { memo: Memo; exportMemo: () => void }) {
  const [tab, setTab] = useState<'memo' | 'sources'>('memo')
  const sources = memo.filing_evidence
  return <>
    <div className="memo-toolbar"><div className="tabs" role="tablist" aria-label="Research result">
      <button role="tab" aria-selected={tab === 'memo'} onClick={() => setTab('memo')} className={tab === 'memo' ? 'selected' : ''}>Research memo</button>
      <button role="tab" aria-selected={tab === 'sources'} onClick={() => setTab('sources')} className={tab === 'sources' ? 'selected' : ''}>Sources <span>{sources.length}</span></button>
    </div><button className="icon-button" onClick={exportMemo} title="Export memo as JSON" aria-label="Export memo as JSON"><ArrowDownToLine size={17} /></button></div>
    {tab === 'memo' ? <div className="memo-content">
      <div className={`result-badge ${memo.status}`}>
        {memo.status === 'verified' ? <ShieldCheck size={14} /> : <TriangleAlert size={14} />}
        {memo.status === 'verified' ? 'Evidence verified' : 'Evidence incomplete'}
      </div>
      <h2>{memo.question}</h2><p className="memo-summary">{memo.summary}</p>
      {memo.status === 'refused' ? <div className="refusal-box"><h3>What’s needed to answer</h3>
        <p>Required evidence could not be verified after {memo.attempts} {memo.attempts === 1 ? 'attempt' : 'attempts'}. No figures were published.</p>
        <ul>{memo.missing_facts.map((missing, i) => <li key={i}>{missing}</li>)}</ul>
        <p className="refusal-hint">Check that the requested ticker and reporting periods have been ingested. A refusal preserves the evidence standard.</p>
      </div> : <>
        <div className="section-label"><Layers3 size={14} /> VERIFIED FINANCIAL FACTS</div>
        <div className="fact-grid">{memo.facts.map((fact, i) => {
          const source = sourceFor(fact, sources)
          return <article className="fact-card" key={`${fact.fact_id}-${i}`}>
            <div className="fact-heading">{fact.request.ticker}<span>{fact.request.fiscal_period} {fact.request.fiscal_year}</span></div>
            <p>{metricLabel(fact.request.metric)}</p><strong title={fact.value}>{number(fact.value, fact.request.unit)}</strong>
            <div className="fact-period">{fact.request.period_start ? date(fact.request.period_start) + ' – ' : 'As of '}{date(fact.request.period_end)}</div>
            <div className="fact-provenance"><Check size={12} /> SEC XBRL · {fact.request.unit}
              {source && <button onClick={() => setTab('sources')} title={`Source ${fact.accession_number}`} className="citation">[{sources.indexOf(source) + 1}]</button>}
            </div>
            <details className="provenance"><summary>Fact provenance</summary><code>{fact.fact_id}</code><span>Accession {fact.accession_number}</span>
              {fact.reporting_fiscal_year && <span>Source reporting year: {fact.reporting_fiscal_year}</span>}</details>
          </article>
        })}</div>
        {!!memo.calculations.length && <><div className="section-label"><Braces size={14} /> PYTHON MATH CHECKS</div><div className="calculation-list">{memo.calculations.map((calculation, i) => <div key={i}><span>{calculation.name}<small>Computed from {calculation.fact_ids.length} verified source facts</small></span><strong>{number(calculation.value, calculation.unit)}</strong></div>)}</div></>}
        <div className="memo-footnote"><FileCheck2 size={17} /><p>Every published figure is tied to a source fact. Calculations run in Python, with source periods and units checked before publication.</p></div>
        <button className="sources-shortcut" onClick={() => setTab('sources')}><BookOpen size={16} /> Inspect the supporting evidence <span>{sources.length} excerpts</span><ArrowRight size={16} /></button>
      </>}
    </div> : <div className="sources-content"><div className="section-label"><BookOpen size={14} /> SOURCE LIBRARY</div><h2>Read the evidence.</h2><p className="muted">Retrieved excerpts are shown as source text, alongside their original SEC filings.</p>
      {sources.length ? sources.map((source, i) => <EvidenceCard key={`${source.chunk_id}-${i}`} source={source} index={i} />) : <div className="sources-empty">No verified citations were published for this request.</div>}
    </div>}
  </>
}

function TracePanel({ traces, plan, running, finished }: { traces: Trace[]; plan: Plan | null; running: boolean; finished: boolean }) {
  const [filter, setFilter] = useState<'all' | 'tools'>('all')
  const endRef = useRef<HTMLDivElement>(null)
  useEffect(() => { if (running) endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }) }, [traces, running])
  const filtered = filter === 'all' ? traces : traces.filter(trace => trace.kind.startsWith('tool'))
  return <aside className="trace-panel">
    <div className="trace-header"><div className="panel-heading"><Activity size={17} /><h2>Agent activity</h2></div><span className={`live-tag ${running ? 'active' : ''}`}><i />{running ? 'LIVE' : finished ? 'COMPLETE' : 'READY'}</span></div>
    <div className="trace-intro">Follow the work. Inspect the evidence.</div>
    <div className="trace-tabs"><button onClick={() => setFilter('all')} className={filter === 'all' ? 'selected' : ''}>All events <span>{traces.length}</span></button><button onClick={() => setFilter('tools')} className={filter === 'tools' ? 'selected' : ''}>Tool calls</button><Terminal size={14} /></div>
    <div className="trace-scroll" aria-label="Agent event timeline" aria-busy={running}>
      {!traces.length && <div className="trace-idle"><div className="idle-orbit"><Radio size={25} /></div><h3>A clear trail, from start to finish.</h3><p>Run a query to watch the plan, parallel tool calls, verification checks, and synthesis as they happen.</p><div className="preview-timeline">{steps.map((step, i) => <div key={step}><span>{i + 1}</span>{step}</div>)}</div></div>}
      {!!traces.length && <div className="timeline">{filtered.map((trace, i) => <article className={`trace-event ${trace.status}`} key={i}>
        <div className="timeline-dot">{trace.kind === 'tool_call' ? <Terminal size={12} /> : trace.status === 'failed' ? <TriangleAlert size={12} /> : trace.status === 'completed' ? <Check size={12} /> : <span />}</div>
        <div className="trace-event-content"><div className="trace-meta"><span>{labels[trace.stage] || trace.stage}</span><time>{new Date(trace.timestamp).toLocaleTimeString('en-US', { hour12: false })}</time></div>
          <strong>{trace.tool ? trace.tool : trace.kind === 'retry' ? `Retry ${trace.attempt}` : trace.status === 'running' ? 'Working on this step' : trace.status === 'failed' ? 'Evidence check needs attention' : 'Check complete'}</strong>
          {trace.kind === 'tool_result' && <p>{trace.status === 'failed' ? 'Tool request failed' : `${trace.count ?? 0} results returned`}</p>}
          {trace.attempt && trace.kind !== 'retry' && <span className="attempt">Attempt {trace.attempt}</span>}
          {trace.arguments && <details><summary>Request parameters <ChevronDown size={11} /></summary><pre>{JSON.stringify(trace.arguments, null, 2)}</pre></details>}
          {!!trace.issues?.length && <details><summary>{trace.issues.length} verification {trace.issues.length === 1 ? 'issue' : 'issues'}<ChevronDown size={11} /></summary><ul>{trace.issues.map((issue, j) => <li key={j}>{issue}</li>)}</ul></details>}
        </div>
      </article>)}</div>}
      {plan && filter === 'all' && <details className="plan-detail"><summary><Layers3 size={14} /> Research plan <ChevronDown size={14} /></summary><p>Search indexed filings, retrieve {plan.facts.length} requested {plan.facts.length === 1 ? 'fact' : 'facts'}, and check {plan.calculations.length} calculations.</p><ol>{plan.facts.map((fact, i) => <li key={i}>{fact.ticker} · {metricLabel(fact.metric)} · {fact.fiscal_period} {fact.fiscal_year}<small>{fact.period_start || 'Instant'} → {fact.period_end} · {fact.unit}</small></li>)}</ol></details>}
      <div ref={endRef} />
    </div>
    <div className="trace-footer"><ShieldCheck size={14} /><span>Operational events only. Source facts stay auditable.</span></div>
  </aside>
}

export default function App() {
  const [question, setQuestion] = useState('')
  const [memo, setMemo] = useState<Memo | null>(null)
  const [plan, setPlan] = useState<Plan | null>(null)
  const [traces, setTraces] = useState<Trace[]>([])
  const [running, setRunning] = useState(false)
  const [error, setError] = useState('')
  const [help, setHelp] = useState(false)
  const [showTrace, setShowTrace] = useState(true)
  const [elapsed, setElapsed] = useState(0)
  const [health, setHealth] = useState<'checking' | 'online' | 'offline'>('checking')
  const controller = useRef<AbortController | null>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    const abort = new AbortController()
    fetch('/api/health', { signal: abort.signal }).then(r => setHealth(r.ok ? 'online' : 'offline')).catch(() => { if (!abort.signal.aborted) setHealth('offline') })
    return () => { abort.abort(); controller.current?.abort() }
  }, [])
  useEffect(() => {
    if (!help) return
    const previous = document.activeElement as HTMLElement | null
    const dialog = document.querySelector<HTMLElement>('.help-modal')
    const focusable = () => [...(dialog?.querySelectorAll<HTMLElement>('button, a[href]') || [])]
    focusable()[0]?.focus()
    const keyboard = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setHelp(false)
      if (event.key === 'Tab') {
        const items = focusable(), first = items[0], last = items[items.length - 1]
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus() }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
      }
    }
    document.addEventListener('keydown', keyboard)
    return () => { document.removeEventListener('keydown', keyboard); previous?.focus() }
  }, [help])
  useEffect(() => {
    if (!running) return
    const start = Date.now()
    const timer = setInterval(() => setElapsed(Math.floor((Date.now() - start) / 1000)), 1000)
    return () => clearInterval(timer)
  }, [running])
  async function research() {
    if (running || question.trim().length < 8) return
    const abort = new AbortController(); controller.current = abort
    setRunning(true); setMemo(null); setPlan(null); setTraces([]); setError(''); setElapsed(0)
    let completed = false, receivedMemo = false, serverError = false
    try {
      const response = await fetch('/api/research', { method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' }, body: JSON.stringify({ question: question.trim() }), signal: abort.signal })
      if (!response.ok || !response.body) throw new Error(response.status === 403 ? 'Access denied. Open the workspace through your authenticated Cloud Run proxy.' : `Research could not start (HTTP ${response.status}). Please try again.`)
      setHealth('online')
      await readSSE(response.body, frame => {
        if (frame.event === 'done') { completed = true; return }
        const event = JSON.parse(frame.data) as StreamEvent
        if (event.type === 'trace') setTraces(previous => [...previous, event].slice(-300))
        else if (event.type === 'plan') { setPlan(event.plan); setTraces(previous => [...previous, { type: 'trace', kind: 'stage', stage: 'planner', status: 'completed', timestamp: event.timestamp }]) }
        else if (event.type === 'memo') { receivedMemo = true; setMemo(event.memo); setTraces(previous => [...previous, { type: 'trace', kind: 'stage', stage: 'synthesizer', status: 'completed', timestamp: event.timestamp }]) }
        else if (event.type === 'error') { serverError = true; setError(event.message) }
      })
      if ((!completed || !receivedMemo) && !serverError) throw new Error('The connection ended before a validated memo arrived. Please run the query again.')
    } catch (exception) {
      if (abort.signal.aborted) setError('Research stopped. You can adjust your question and run it again.')
      else setError(exception instanceof Error ? exception.message : 'Connection lost. Please try again.')
    } finally { setRunning(false); controller.current = null }
  }
  const choose = (prompt: string) => { if (!running) { setQuestion(prompt); inputRef.current?.focus() } }
  const exportMemo = () => {
    if (!memo) return
    const url = URL.createObjectURL(new Blob([JSON.stringify(memo, null, 2)], { type: 'application/json' }))
    const anchor = document.createElement('a'); anchor.href = url; anchor.download = `fintrace-memo-${new Date().toISOString().slice(0, 10)}.json`; anchor.click(); URL.revokeObjectURL(url)
  }
  const activeStep = memo ? 4 : traces.some(t => t.stage === 'synthesizer') ? 3 : traces.some(t => t.stage === 'critic') ? 2 : plan ? 1 : 0
  return <div className="app-shell">
    <aside className="sidebar"><a href="/" className="brand" aria-label="FinTrace home"><span className="brand-mark"><Activity size={21} strokeWidth={2.5} /></span>fintrace<span className="brand-period">.</span></a>
      <div className="workspace-label">ANALYST WORKSPACE</div>
      <button className="nav-item active" onClick={() => { setHelp(false); inputRef.current?.focus() }}><Layers3 size={17} />Research desk<ChevronRight size={14} /></button>
      <button className="nav-item" onClick={() => setHelp(true)}><ShieldCheck size={17} />Evidence standards<ArrowUpRight size={14} /></button>
      <div className="sidebar-separator" /><div className="workspace-label">THE RESEARCH PROCESS</div>
      <ol className="sidebar-steps">{steps.map((step, i) => <li className={memo || (running && activeStep > i) ? 'done' : running && activeStep === i ? 'current' : ''} key={step}><span>{memo || (running && activeStep > i) ? <Check size={12} /> : String(i + 1).padStart(2, '0')}</span>{step}</li>)}</ol>
      <div className="sidebar-bottom"><div className="grounded-note"><ShieldCheck size={20} /><strong>Confidence has a source.</strong><p>SEC filings. Verified numbers.<br />No unsupported conclusions.</p></div><button className="help-link" onClick={() => setHelp(true)}><CircleHelp size={16} /> How FinTrace works<ArrowUpRight size={13} /></button><div className="workspace-user"><span>FT</span><div>Research workspace<small>SEC filings · US equities</small></div></div></div>
    </aside>
    <main>
      <header className="topbar"><div className="breadcrumb">Workspace<ChevronRight size={13} /><strong>Research desk</strong></div><div className={`connection ${health}`}><i />{health === 'online' ? 'Backend connected' : health === 'checking' ? 'Connecting…' : 'Backend unavailable'}</div></header>
      <div className="workspace">
        <div className="page-heading"><div><div className="eyebrow"><span /> GROUNDED FINANCIAL INTELLIGENCE</div><h1>Better questions.<br className="mobile-break" /> Clearer evidence.</h1><p>From SEC filings to a cited memo. See every step along the way.</p></div><span className="workspace-index">RESEARCH / 01</span></div>
        <form className="query-card" onSubmit={e => { e.preventDefault(); void research() }}>
          <div className="query-label"><Search size={17} /><label htmlFor="research-question">What would you like to investigate?</label><span>SEC RESEARCH</span></div>
          <textarea ref={inputRef} id="research-question" placeholder="Ask about a company’s revenue, margins, or cash flow…" value={question} onChange={e => setQuestion(e.target.value)} maxLength={4000} disabled={running} onKeyDown={e => { if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); void research() } }} />
          <div className="query-footer"><span><ShieldCheck size={13} /> Grounded in indexed SEC filings</span><div>{running ? <button type="button" className="cancel-button" onClick={() => controller.current?.abort()}><Square size={11} /> Stop research</button> : <span className="keyboard-hint">⌘ / Ctrl + Enter</span>}<button className="run-button" disabled={running || question.trim().length < 8}>{running ? <><LoaderCircle size={15} className="spin" /> Researching</> : <>Run research<ArrowRight size={16} /></>}</button></div></div>
        </form>
        <div className="sample-row"><span>START WITH A COMPANY</span>{examples.map(example => <button key={example.ticker} disabled={running} onClick={() => choose(example.prompt)}><span className={`ticker-mark ${example.color}`}>{example.mark}</span><strong>{example.ticker}</strong><span>{example.name}</span><ArrowUpRight size={13} /></button>)}<small>Examples · requires indexed data</small></div>
        {error && <div className="error-banner" role="alert"><TriangleAlert size={17} /><p>{error}</p><button className="icon-button" onClick={() => setError('')} aria-label="Dismiss error"><X size={16} /></button></div>}
        <div className="results-heading"><div><FileText size={16} /><h2>Research output</h2>{running && <span className="working-pill"><i /> IN PROGRESS</span>}{memo && <span className="output-complete"><CheckCheck size={14} /> Complete</span>}</div><button className="trace-toggle" onClick={() => setShowTrace(!showTrace)}><PanelRightClose size={15} />{showTrace ? 'Hide' : 'Show'} activity</button></div>
        <div className={`research-grid ${!showTrace ? 'trace-hidden' : ''}`}>
          <section className="memo-panel" aria-label="Research memo" aria-busy={running}>
            {memo ? <MemoView key={memo.question + memo.status} memo={memo} exportMemo={exportMemo} /> : <>
              <div className="empty-toolbar"><span><FileText size={15} /> Research memo</span><span>{running ? <><Clock3 size={13} />{elapsed}s elapsed</> : 'AWAITING YOUR QUERY'}</span></div>
              <div className="empty-memo"><div className={`document-illustration ${running ? 'thinking' : ''}`}><div className="document-sheet"><div className="doc-small-line" /><div className="doc-title-line" /><div className="doc-title-line short" /><div className="doc-divider" /><div className="doc-line" /><div className="doc-line" /><div className="doc-line shorter" /><div className="doc-source"><span /><span /><span /></div></div><div className="document-seal">{running ? <LoaderCircle className="spin" size={20} /> : <ShieldCheck size={21} />}</div><span className="illustration-star star-one">+</span><span className="illustration-star star-two">+</span></div>
                <div className="eyebrow">{running ? `STEP ${activeStep + 1} OF 4` : 'YOUR NEXT RESEARCH MEMO'}</div><h2>{running ? steps[activeStep] + '…' : 'Insight you can trace.'}</h2><p>{running ? 'The agent is working through your request. Follow the live activity to see queries, checks, and source evidence.' : 'Ask a financial question to get a structured memo with verified figures and citations you can inspect.'}</p>
                {!running && <button className="suggested-query" onClick={() => choose(examples[0].prompt)}><Sparkles size={15} /><span>Try Apple’s FY2024 revenue</span><ArrowRight size={15} /></button>}
                <div className="empty-standards"><span><BookOpen size={14} /> Cited sources</span><span><Braces size={14} /> Python math checks</span><span><ShieldCheck size={14} /> Clear limitations</span></div>
              </div>
            </>}
          </section>
          {showTrace && <TracePanel traces={traces} plan={plan} running={running} finished={!!memo} />}
        </div>
        <footer className="page-footer"><span><ShieldCheck size={13} /> Evidence first. Always.</span><p>FinTrace supports research. Review source filings before making investment decisions.</p><span className="footer-version">FINTRACE / RESEARCH DESK</span></footer>
      </div>
    </main>
    {help && <div className="modal-backdrop" onClick={() => setHelp(false)}><section className="help-modal" role="dialog" aria-modal="true" aria-labelledby="help-title" onClick={e => e.stopPropagation()}><button className="modal-close icon-button" onClick={() => setHelp(false)} aria-label="Close evidence standards"><X size={20} /></button><div className="eyebrow">THE FINTRACE STANDARD</div><h2 id="help-title">A conclusion is only as strong as its evidence.</h2><p>FinTrace creates a structured research plan, queries SEC filing excerpts and financial facts in parallel, then checks exact periods, units, and conflicting values. Calculations run in Python.</p><div className="help-principles"><div><ShieldCheck size={20} /><span><strong>Verified means grounded</strong>Published numbers carry fact IDs, accession numbers, and exact reporting dates.</span></div><div><TriangleAlert size={20} /><span><strong>Missing facts stay missing</strong>Incomplete evidence produces a refusal with specific gaps, rather than estimated figures.</span></div><div><Activity size={20} /><span><strong>A visible audit trail</strong>The activity panel shows operational events: plan steps, tool parameters, result counts, checks, and retries.</span></div></div><p className="help-note">Sample companies are prompts, not a promise of coverage. Available answers depend on the filings and facts currently indexed. Sessions are temporary; export a memo to keep a copy.</p><button className="run-button" onClick={() => setHelp(false)}>Back to research<ArrowRight size={16} /></button></section></div>}
  </div>
}
