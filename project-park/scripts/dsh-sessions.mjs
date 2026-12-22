#!/usr/bin/env node
// DSH workspace session triage & live-RPC archive helper for project-park.
// Reuses ~/.dsh/bin/dsh-watch/{lib,tokens}.mjs (readonly Turso DB + live :10001 RPC).
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { openDb, parseVal, rpcValue, trimText } from '/home/sx/.dsh/bin/dsh-watch/lib.mjs'
import { getProdToken } from '/home/sx/.dsh/bin/dsh-watch/tokens.mjs'

const DSH_HOME = process.env.DSH_HOME || '/home/sx/.dsh'
const WS_FILE = path.join(DSH_HOME, 'storages', 'workspace.json')
const DB_FILE = path.join(DSH_HOME, 'sessions.db')
const PORT = Number(process.env.DSH_PORT || 10001)

function canonPaths(p) {
  const abs = path.resolve(p).replace(/\/+$/, '') || '/'
  const out = new Set([abs])
  try { out.add(fs.realpathSync(abs).replace(/\/+$/, '') || '/') } catch {}
  return out
}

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

function classifySession({ running, pinned, eventCount, userPromptCount, assistantReplyCount }) {
  if (running !== false || pinned || eventCount > 50) return 'review'
  if (eventCount === 0 || userPromptCount === 0 || assistantReplyCount === 0) return 'auto-trash'
  return 'review'
}

function parseArchivedArg(value) {
  if (value === undefined || value === '' || value === 'true' || value === '1' || value === 'on') return true
  if (value === 'false' || value === '0' || value === 'off') return false
  throw new Error(`set-archived expects true or false, got: ${value}`)
}

function findWorkspace(wsJson, targetDir) {
  const targets = canonPaths(targetDir)
  for (const [id, row] of Object.entries(wsJson.tables?.workspaces ?? {})) {
    if (!row?.path) continue
    for (const candidate of canonPaths(row.path)) {
      if (targets.has(candidate)) return { workspaceId: id, ...row }
    }
  }
  return null
}

async function checkRunning(token, sessionId) {
  if (!token) return 'unknown'
  try {
    const st = await rpcValue(PORT, token, 'session/state', { request: { sessionId } }, { timeoutMs: 5000 })
    return Boolean(st?.running)
  } catch {
    return 'unknown'
  }
}

async function summarizeSession(db, token, sessionId, pinnedSet) {
  const hdrRow = await db.prepare('SELECT header FROM sessions WHERE id = ?').get(sessionId)
  const cntRow = await db.prepare('SELECT COUNT(*) AS n FROM events WHERE session_id = ?').get(sessionId)
  const eventCount = Number(cntRow?.n ?? 0)
  const hdr = hdrRow ? parseVal(hdrRow.header) : null
  // shortcut: samples head 30 + tail 20 events so mid-session renames may be missed; use `inspect` for full log.
  const headRows = await db.prepare('SELECT seq, event FROM events WHERE session_id = ? ORDER BY seq ASC LIMIT 30').all(sessionId)
  const tailRows = eventCount > 30
    ? (await db.prepare('SELECT seq, event FROM events WHERE session_id = ? ORDER BY seq DESC LIMIT 20').all(sessionId)).reverse()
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
  const lastEv = sample.at(-1)
  const lastTime = lastEv?.time ?? hdr?.createdAt ?? 0
  const running = await checkRunning(token, sessionId)
  const pinned = pinnedSet.has(sessionId)
  const bucket = classifySession({ running, pinned, eventCount, userPromptCount, assistantReplyCount })
  return {
    sessionId,
    bucket,
    running,
    pinned,
    eventCount,
    lastTime: lastTime ? new Date(lastTime).toISOString() : null,
    lastEventType: lastEv?.type ?? null,
    title: title || null,
    firstPrompt: firstPrompt || null,
    lastAssistant: lastAssistant || null,
  }
}

async function cmdList(targetDir) {
  if (!targetDir) throw new Error('usage: dsh-sessions.mjs list <project-dir>')
  const wsJson = JSON.parse(fs.readFileSync(WS_FILE, 'utf8'))
  const ws = findWorkspace(wsJson, targetDir)
  if (!ws) {
    console.log(JSON.stringify({ found: false, targetDir: path.resolve(targetDir), sessions: [] }, null, 2))
    return
  }
  const archived = new Set(wsJson.global?.archivedSessionIds ?? [])
  const pinned = new Set(wsJson.global?.pinnedSessionIds ?? [])
  const unarchived = (ws.sessionIds ?? []).filter((id) => !archived.has(id))
  const token = getProdToken()
  const db = await openDb(DB_FILE)
  try {
    const sessions = []
    for (const sid of unarchived) sessions.push(await summarizeSession(db, token, sid, pinned))
    sessions.sort((a, b) => String(b.lastTime ?? '').localeCompare(String(a.lastTime ?? '')))
    console.log(JSON.stringify({
      found: true,
      workspaceId: ws.workspaceId,
      path: ws.path,
      title: ws.title,
      totalSessions: ws.sessionIds?.length ?? 0,
      archivedCount: (ws.sessionIds?.length ?? 0) - unarchived.length,
      unarchivedCount: unarchived.length,
      sessions,
    }, null, 2))
  } finally { await db.close() }
}

async function cmdInspect(sessionId, limitArg) {
  if (!sessionId) throw new Error('usage: dsh-sessions.mjs inspect <sessionId> [maxMessages=16]')
  const limit = Math.max(1, Number(limitArg || 16))
  const db = await openDb(DB_FILE)
  try {
    const rows = await db.prepare('SELECT seq, event FROM events WHERE session_id = ? ORDER BY seq ASC').all(sessionId)
    const msgs = []
    for (const r of rows) {
      const ev = parseVal(r.event)
      if (isRealUserMessage(ev)) {
        msgs.push({ seq: r.seq, role: 'user', time: ev.time ? new Date(ev.time).toISOString() : null, text: trimText(extractText(ev.data?.content), 400) })
      } else if (ev?.type === 'assistant/message') {
        const txt = trimText(extractText(ev.data?.message?.content), 400)
        if (txt) msgs.push({ seq: r.seq, role: 'assistant', time: ev.time ? new Date(ev.time).toISOString() : null, text: txt })
      }
    }
    console.log(JSON.stringify({ sessionId, totalEvents: rows.length, totalMessages: msgs.length, messages: msgs.slice(-limit) }, null, 2))
  } finally { await db.close() }
}

async function cmdArchive(sessionIds) {
  if (!sessionIds.length) throw new Error('usage: dsh-sessions.mjs archive <sessionId...>')
  const token = getProdToken()
  if (!token) throw new Error('cannot read ~/.dsh/.web-token; is dsh-web running?')
  const results = []
  for (const sessionId of sessionIds) {
    try {
      await rpcValue(PORT, token, 'workspace/archiveSession', { request: { sessionId } }, { timeoutMs: 15000 })
      results.push({ sessionId, ok: true })
    } catch (e) {
      results.push({ sessionId, ok: false, error: e.message })
    }
  }
  console.log(JSON.stringify({ results }, null, 2))
  if (results.some((r) => !r.ok)) process.exitCode = 1
}

async function cmdSetArchived(targetDir, valueArg) {
  if (!targetDir) throw new Error('usage: dsh-sessions.mjs set-archived <project-dir> [true|false]')
  const archived = parseArchivedArg(valueArg)
  const wsJson = JSON.parse(fs.readFileSync(WS_FILE, 'utf8'))
  const ws = findWorkspace(wsJson, targetDir)
  if (!ws) throw new Error(`no DSH workspace registered for ${path.resolve(targetDir)}`)
  const token = getProdToken()
  if (!token) throw new Error('cannot read ~/.dsh/.web-token; is dsh-web running?')
  const value = await rpcValue(PORT, token, 'workspace/setArchived', {
    request: { workspaceId: ws.workspaceId, archived },
  }, { timeoutMs: 15000 })
  console.log(JSON.stringify({
    workspaceId: ws.workspaceId,
    path: ws.path,
    archived: value?.workspace?.archived ?? archived,
  }, null, 2))
}

function selfTest() {
  assert.equal(classifySession({ running: false, pinned: false, eventCount: 0, userPromptCount: 0, assistantReplyCount: 0 }), 'auto-trash')
  assert.equal(classifySession({ running: false, pinned: false, eventCount: 15, userPromptCount: 1, assistantReplyCount: 0 }), 'auto-trash')
  assert.equal(classifySession({ running: true, pinned: false, eventCount: 0, userPromptCount: 0, assistantReplyCount: 0 }), 'review')
  assert.equal(classifySession({ running: 'unknown', pinned: false, eventCount: 0, userPromptCount: 0, assistantReplyCount: 0 }), 'review')
  assert.equal(classifySession({ running: false, pinned: true, eventCount: 0, userPromptCount: 0, assistantReplyCount: 0 }), 'review')
  assert.equal(classifySession({ running: false, pinned: false, eventCount: 60, userPromptCount: 0, assistantReplyCount: 0 }), 'review')
  assert.equal(classifySession({ running: false, pinned: false, eventCount: 20, userPromptCount: 1, assistantReplyCount: 1 }), 'review')
  assert.equal(isRealUserMessage({ type: 'user/message', data: { source: { kind: 'user' }, content: [{ type: 'text', text: 'hi' }] } }), true)
  assert.equal(isRealUserMessage({ type: 'user/message', data: { content: [{ type: 'text', text: '<system-reminder>x</system-reminder>' }] } }), false)
  assert.equal(extractText([{ type: 'reasoning', text: 'secret' }, { type: 'text', text: 'answer' }]), 'answer')
  assert.equal(parseArchivedArg(undefined), true)
  assert.equal(parseArchivedArg('true'), true)
  assert.equal(parseArchivedArg('false'), false)
  assert.throws(() => parseArchivedArg('maybe'))
  console.log('self-test OK')
}

const [cmd, ...args] = process.argv.slice(2)
if (cmd === '--self-test') selfTest()
else if (cmd === 'list') await cmdList(args[0])
else if (cmd === 'inspect') await cmdInspect(args[0], args[1])
else if (cmd === 'archive') await cmdArchive(args)
else if (cmd === 'set-archived') await cmdSetArchived(args[0], args[1])
else {
  console.error('usage: dsh-sessions.mjs <list <dir> | inspect <sid> [n] | archive <sid...> | set-archived <dir> [true|false] | --self-test>')
  process.exit(2)
}
