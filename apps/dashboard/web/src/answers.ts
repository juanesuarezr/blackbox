/** What a person is asked about a call, and what each answer really does. */

import type { Approval, Event, Json } from './api'

/**
 * unknown: it may have happened. denied: the same, but the policy does not let it be sent again.
 * conflict: its key was used by another call with other arguments. policy: may it be sent?
 */
export type Case = 'unknown' | 'denied' | 'conflict' | 'policy'

export interface Question {
  id: string
  about: Case
  tool: string
  key: string | null
  args: Json
  reason: string
  allowed: boolean // the policy already let this call through
}

// The journal only leaves the key out of an "unknown" that is about somebody else's operation.
export const isConflict = (a: { kind: Approval['kind']; business_key: string | null }) => a.kind === 'unknown' && a.business_key === null

export function readQuestion({ data, position }: Event, events: Event[]): Question {
  const mine = events.filter((e) => e.position === position)
  const policy = mine.findLast((e) => e.type === 'policy_decided')?.data.decision
  const answer = mine.findLast((e) => e.type === 'approval_decided' && e.data.kind === 'policy')?.data.approved
  const denied = policy === 'deny' || answer === false
  return {
    id: data.approval_id,
    about: data.kind === 'policy' ? 'policy' : isConflict(data as Approval) ? 'conflict' : denied ? 'denied' : 'unknown',
    tool: data.tool,
    key: data.business_key,
    args: data.args,
    reason: data.reason,
    allowed: policy === 'allow' || answer === true,
  }
}

export const ASKS: Record<Case, string> = {
  unknown: 'Did this call happen?',
  denied: 'Did this call happen?',
  conflict: 'Its key is taken. Use a result anyway?',
  policy: 'Allow this call?',
}

export interface Answer {
  title: string
  means: string
  risk: string
  action: string
}

export function answersTo({ about, allowed }: Pick<Question, 'about' | 'allowed'>): [yes: Answer, no: Answer] {
  const happened: Answer = {
    title: 'It happened',
    means: 'BLACKBOX saves the result below as the answer of the call and goes on. It is not sent again.',
    risk: 'If it did not happen, nothing does it later, and the run goes on as if it had been done.',
    action: 'Record that it happened',
  }
  switch (about) {
    case 'unknown':
      return [
        happened,
        {
          title: 'It did not happen',
          means: `BLACKBOX sends the call again${allowed ? '' : ', unless a policy stops it'}.`,
          risk: 'If it did happen, it happens twice.',
          action: allowed ? 'Send it again' : 'Record that it did not happen',
        },
      ]
    case 'denied':
      return [
        happened,
        {
          title: 'It did not happen',
          means: 'The call is not sent again, because the policy or a person denied it. The agent gets a denial.',
          risk: 'If it did happen, the agent goes on as if it had not.',
          action: 'Record that it did not happen',
        },
      ]
    case 'conflict':
      return [
        {
          title: 'Use a result',
          means: 'BLACKBOX saves the result below as the answer of this call and goes on. Nothing is sent.',
          risk: 'The other call had other arguments. If the result does not fit this one, the agent goes on with a wrong answer.',
          action: 'Use this result',
        },
        {
          title: 'Let the call fail',
          means: 'Nothing is sent. The call fails, and the agent gets the error.',
          risk: 'The agent may not be able to finish.',
          action: 'Let it fail',
        },
      ]
    case 'policy':
      return [
        {
          title: 'Approve',
          means: 'BLACKBOX may send the call.',
          risk: 'If it changes something outside, BLACKBOX cannot undo it.',
          action: 'Approve the call',
        },
        {
          title: 'Reject',
          means: 'BLACKBOX does not send the call, and the agent gets a denial. If an earlier attempt is in doubt, it asks about that first.',
          risk: 'The agent may not be able to finish.',
          action: 'Reject the call',
        },
      ]
  }
}
