// Models Crynux cannot run (closed, API-only models with no Hugging Face repo). The rules come from ONE shared file
// that the backend reads too: shared/unsupported_models.json. The studio blocks these; it never swaps in another model.
import rules from '../../../shared/unsupported_models.json'

const byId = new Map<string, string>()
for (const m of rules.models) for (const id of m.ids) byId.set(id.trim().toLowerCase(), m.reason)

const key = (model: string | null | undefined) => {
  const k = (model ?? '').trim().toLowerCase()
  return k.startsWith('openai/') ? k.slice('openai/'.length) : k
}

/** Why Crynux cannot run this id, or null when nothing is known against it. */
export function unsupportedReason(model: string | null | undefined): string | null {
  return byId.get(key(model)) ?? null
}

/** The catalog's own flag wins; the shared rules also cover custom and restored ids that no catalog lists. */
export function modelBlockReason(entry: { unsupported_reason?: string | null } | undefined, model: string): string | null {
  return entry?.unsupported_reason ?? unsupportedReason(model)
}

export const isUsable = (m: { unsupported_reason?: string | null; id: string }) => !modelBlockReason(m, m.id)
