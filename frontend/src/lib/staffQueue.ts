import type { StaffTicket, TicketSearch, StaffRoster } from "./staffApi.ts";

export type CallbackFilters = Pick<TicketSearch, 'query' | 'urgency' | 'ownership'>;

export const DEFAULT_CALLBACK_FILTERS: CallbackFilters = {
  query: "",
  urgency: "all",
  ownership: "all",
};

export type CallbackView = CallbackFilters & Pick<TicketSearch, 'status' | 'page'>;
export const DEFAULT_CALLBACK_VIEW: CallbackView = { ...DEFAULT_CALLBACK_FILTERS, status: 'open', page: 1 };

export function changeCallbackView(view: CallbackView, filters: Partial<Omit<CallbackView, 'page'>>): CallbackView {
  return { ...view, ...filters, page: 1 };
}

// Shared by list/poll, detail and action requests. Invalidate synchronously in event handlers,
// before React's effect cleanup, so an old answer cannot restore private data in that gap.
export class CallbackRequestGate {
  private epoch = 0;
  private requests = new Map<string, number>();
  invalidate() { this.epoch += 1; this.requests.clear(); }
  start(stream: 'view' | 'list' | 'detail' | 'action') {
    const epoch = this.epoch;
    const request = (this.requests.get(stream) ?? 0) + 1;
    this.requests.set(stream, request);
    return () => epoch === this.epoch && this.requests.get(stream) === request;
  }
}

export function callbackPermissions(ticket: StaffTicket, roster: StaffRoster) {
  const { actor } = roster;
  const owner = ticket.assigned_to ?? ticket.acknowledged_by;
  const open = ticket.status === 'open';
  return {
    accept: open && !ticket.acknowledged_at && (!owner || owner === actor.id),
    handover: open && actor.personal && (actor.role === 'admin' || ticket.acknowledged_by === actor.id),
    resolve: open && (!owner || owner === actor.id || (actor.personal && actor.role === 'admin')),
  };
}
