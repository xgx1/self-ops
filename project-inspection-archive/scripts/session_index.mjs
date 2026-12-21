#!/usr/bin/env node
// 只读导出 DSH 会话活动时间与候选摘要，供 inspect_workspace.py 使用。
// 依赖 ~/.dsh/bin/dsh-watch/lib.mjs；不可用时 Python 端会回退到文件 mtime / 仅标题。
import path from 'node:path'
import { pathToFileURL } from 'node:url'

const home = process.env.DSH_HOME || path.join(process.env.HOME || '', '.dsh')
const watchLib = path.join(home, 'bin', 'dsh-watch', 'lib.mjs')
const dbPath = path.join(home, 'sessions.db')

function extractText(content) {
  if (typeof content === 'string') return content
  if (!Array.isArray(content)) return ''
  return content
    .filter((c) => c && c.type === 'text' && typeof c.text === 'string')
    .map((c) => c.text)
    .join('\n')
}

function isRealUserMessage(ev) {
  if (ev?.type !== 'user/message') return false
  if (ev.data?.source?.kind === 'user') return true
  if (ev.data?.source) return false
  const text = extractText(ev.data?.content).trim()
  return Boolean(text) && !text.startsWith('<system-reminder>') && !text.startsWith('<openviking-context') && !text.startsWith('PONYTAIL MODE ACTIVE')
}

async function readStdin() {
  return await new Promise((resolve, reject) => {
    let s = ''
    process.stdin.setEncoding('utf8')
    process.stdin.on('data', (d) => { s += d })
    process.stdin.on('end', () => resolve(s))
    process.stdin.on('error', reject)
  })
}

async function main() {
  const { listSessions, openDb, parseVal, trimText } = await import(pathToFileURL(watchLib).href)
  if (process.argv.includes('--details')) {
    const ids = JSON.parse((await readStdin()) || '[]')
    const db = await openDb(dbPath)
    const out = []
    try {
      for (const id of ids) {
        const hdrRow = await db.prepare('SELECT header FROM sessions WHERE id = ?').get(id)
        const cntRow = await db.prepare('SELECT COUNT(*) AS n FROM events WHERE session_id = ?').get(id)
        const eventCount = Number(cntRow?.n ?? 0)
        const hdr = hdrRow ? parseVal(hdrRow.header) : null
        const headRows = await db.prepare('SELECT seq, event FROM events WHERE session_id = ? ORDER BY seq ASC LIMIT 30').all(id)
        const tailRows = eventCount > 30
          ? (await db.prepare('SELECT seq, event FROM events WHERE session_id = ? ORDER BY seq DESC LIMIT 20').all(id)).reverse()
          : []
        const seen = new Set()
        const sample = []
        for (const r of [...headRows, ...tailRows]) {
          if (seen.has(r.seq)) continue
          seen.add(r.seq)
          const ev = parseVal(r.event)
          if (ev) sample.push(ev)
        }
        let title = ''
        let firstPrompt = ''
        let lastAssistant = ''
        let userPromptCount = 0
        let assistantReplyCount = 0
        for (const ev of sample) {
          if (ev.type === 'session/title' && ev.data?.title) title = ev.data.title
          if (isRealUserMessage(ev)) {
            userPromptCount++
            if (!firstPrompt) firstPrompt = trimText(extractText(ev.data?.content), 160)
          }
          if (ev.type === 'assistant/message') {
            const txt = trimText(extractText(ev.data?.message?.content), 160)
            if (txt) {
              assistantReplyCount++
              lastAssistant = txt
            }
          }
        }
        out.push({
          id,
          title: title || null,
          firstPrompt: firstPrompt || null,
          lastAssistant: lastAssistant || null,
          eventCount,
          userPromptCount,
          assistantReplyCount,
          hasUserPrompt: userPromptCount > 0,
          hasAssistantReply: assistantReplyCount > 0,
          lastTime: sample.at(-1)?.time ?? hdr?.createdAt ?? null,
        })
      }
    } finally {
      await db.close()
    }
    process.stdout.write(JSON.stringify(out))
    return
  }
  const rows = await listSessions(dbPath)
  process.stdout.write(JSON.stringify(rows.map((r) => ({
    id: r.id, cwd: r.cwd, createdAt: r.createdAt, lastTime: r.lastTime, events: r.n,
  }))))
}

try {
  await main()
} catch (error) {
  console.error(String(error?.stack || error))
  process.exit(2)
}
