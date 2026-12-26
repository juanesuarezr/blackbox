/** Records the demo for the static site: every provider with every fault, from a server that is running.
 *
 *     BLACKBOX_OLLAMA= docker compose up -d --wait && node record.mjs [http://127.0.0.1:8080]
 *
 * The files keep the paths of the API, see `recordedPath` in src/api.ts.
 */
import { mkdir, rm, writeFile } from 'node:fs/promises'
import { dirname } from 'node:path'

const server = process.argv[2] ?? 'http://127.0.0.1:8080'
const sleep = (ms) => new Promise((done) => setTimeout(done, ms))

async function call(path, body) {
  const response = await fetch(server + path, body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  if (!response.ok) throw new Error(`${path}: ${response.status} ${await response.text()}`)
  return response.status === 204 ? null : response.json()
}

async function save(path, data) {
  const file = new URL(`recorded/api/${path}.json`, import.meta.url)
  await mkdir(dirname(file.pathname), { recursive: true })
  await writeFile(file, JSON.stringify(data))
}

async function finish(token) {
  for (let tries = 0; tries < 180; tries++) {
    await sleep(500)
    const demo = await call(`/api/demo/${token}`)
    const { direct, blackbox } = demo.agents
    if (direct.status === 'running' || blackbox.status === 'running') continue
    if (blackbox.status !== 'needs_human') return demo
    // Nobody can answer in a recording, so the script does it, with what the ledger says.
    const open = (await call('/api/approvals')).find((a) => a.run_id === blackbox.run_id && a.approved === null)
    if (!open) continue
    await sleep(2000) // so that the wait can be seen
    await call(`/api/approvals/${open.id}`, { approved: true, approved_by: 'record.mjs', note: 'Checked in the ledger', result: blackbox.ledger.payments[0] })
  }
  throw new Error(`${token} did not finish`)
}

await rm(new URL('recorded', import.meta.url), { recursive: true, force: true })
const ids = new Set()
for (const mode of ['idempotent', 'queryable', 'opaque']) {
  for (const fault of ['kill', 'drop_response', 'model_down', null]) {
    const demo = await finish((await call('/api/demo/start', { mode, fault })).token)
    const { direct, blackbox } = demo.agents
    const id = blackbox.run_id
    ids.add(id)
    await save(`demo/${mode}-${fault ?? 'none'}`, demo)
    const run = await call(`/api/runs/${id}`)
    await save(`runs/${id}`, run)
    for (const { seq } of run.events) await save(`runs/${id}/state-${seq}`, await call(`/api/runs/${id}/state?seq=${seq}`))
    console.log(mode, fault, '| direct', direct.status, direct.ledger.payments.length, '| blackbox', blackbox.status, blackbox.ledger.payments.length)
  }
}
await save('runs', (await call('/api/runs?limit=100')).filter((run) => ids.has(run.run_id)))
await save('approvals', (await call('/api/approvals')).filter((a) => ids.has(a.run_id)))
