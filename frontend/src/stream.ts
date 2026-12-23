/** POST SSE parser: handles split UTF-8 characters, frames and multi-line data. */
export async function readSSE(
  stream: ReadableStream<Uint8Array>, onEvent: (event: { event: string; data: string }) => void,
): Promise<void> {
  const reader = stream.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  const emit = (frame: string) => {
    const lines = frame.split('\n')
    const data = lines.filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart())
    if (!data.length) return
    const event = lines.find(line => line.startsWith('event:'))?.slice(6).trim() || 'message'
    onEvent({ event, data: data.join('\n') })
  }
  const drain = () => {
    buffer = buffer.replace(/\r\n/g, '\n')
    let boundary: number
    while ((boundary = buffer.indexOf('\n\n')) !== -1) {
      emit(buffer.slice(0, boundary)); buffer = buffer.slice(boundary + 2)
    }
    if (buffer.length > 2_000_000) throw new Error('The server sent an oversized stream event.')
  }
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true }); drain()
    }
    buffer += decoder.decode(); drain()
    if (buffer.trim()) emit(buffer)
  } finally { reader.releaseLock() }
}
