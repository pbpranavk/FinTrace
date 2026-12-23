import { describe, expect, it } from 'vitest'
import { readSSE } from './stream'
import { safeUrl } from './types'

function bytes(chunks: Uint8Array[]) {
  return new ReadableStream<Uint8Array>({ start(controller) { chunks.forEach(c => controller.enqueue(c)); controller.close() } })
}
describe('POST SSE', () => {
  it('handles split UTF8, frames, heartbeats, multiline data and CRLF', async () => {
    const encoded = new TextEncoder().encode(': connected\r\n\r\nevent: memo\r\ndata: {"label":\r\ndata: "café"}\r\n\r\nevent: done\r\ndata: {}\r\n\r\n')
    const received: { event: string; data: string }[] = []
    await readSSE(bytes([...encoded].map(b => new Uint8Array([b]))), event => received.push(event))
    expect(received).toEqual([{ event: 'memo', data: '{"label":\n"café"}' }, { event: 'done', data: '{}' }])
  })
  it('rejects executable and non-HTTPS citation URLs', () => {
    expect(safeUrl('javascript:alert(1)')).toBeUndefined()
    expect(safeUrl('http://untrusted.example')).toBeUndefined()
    expect(safeUrl('https://www.sec.gov/filing')).toBe('https://www.sec.gov/filing')
  })
})
