// Payment recovery identifiers only. Never persist phone numbers or customer data.
export const DRAFT_KEY = 'zenpos.pos.draft';
const clean = (draft) => {
  if (!draft || typeof draft !== 'object' || typeof draft.saleId !== 'string') return null;
  return Object.fromEntries(['saleId', 'paymentId', 'clientReference', 'startedAt']
    .filter((key) => ['string', 'number'].includes(typeof draft[key]))
    .map((key) => [key, draft[key]]));
};
export const writeDraft = (draft) => {
  const value = clean(draft);
  if (value) sessionStorage.setItem(DRAFT_KEY, JSON.stringify(value));
  else sessionStorage.removeItem(DRAFT_KEY);
};
export const readDraft = () => {
  try {
    const draft = clean(JSON.parse(sessionStorage.getItem(DRAFT_KEY) || 'null'));
    writeDraft(draft); // Scrub legacy phone/contact fields on first read.
    return draft;
  } catch {
    sessionStorage.removeItem(DRAFT_KEY);
    return null;
  }
};
