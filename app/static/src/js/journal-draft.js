// The party journal (#655): what a composer keeps between visits, and what counts as new. No DOM here, so node tests
// can run it.

export function draftKey(partyId, userId) {
  return `kw-journal-draft-${partyId}-${userId}`;
}

export function seenKey(partyId, userId) {
  return `kw-journal-seen-${partyId}-${userId}`;
}

// A draft worth keeping (and asking about before throwing it away): some words in its title or text.
export function hasWords(draft) {
  return Boolean(draft && ((draft.text || '').trim() || (draft.title || '').trim()));
}

// The form's fields as a draft: only the named ones; a radio or a checkbox only when checked.
export function readDraft(fields) {
  const draft = {};
  for (const field of fields) {
    if (!field.name || field.name === 'csrf_token' || field.name === 'limit' || field.name === 'by') continue;
    if ((field.type === 'radio' || field.type === 'checkbox') && !field.checked) continue;
    draft[field.name] = field.value;
  }
  return draft;
}

// Put a draft back into the form's fields. A choice the form no longer offers (a character who left the party, a day
// that is no longer listed) is left as the form has it.
export function writeDraft(fields, draft) {
  for (const field of fields) {
    if (!field.name || !(field.name in draft)) continue;
    if (field.type === 'radio' || field.type === 'checkbox') {
      if (field.value === draft[field.name]) field.checked = true;
    } else if (field.tagName === 'SELECT') {
      if ([...field.options].some((option) => option.value === draft[field.name])) field.value = draft[field.name];
    } else {
      field.value = draft[field.name];
    }
  }
}

// Entries added since the reader last opened the journal, not counting their own.
export function newCount(entries, seen) {
  return entries.filter((entry) => entry.id > seen && !entry.mine).length;
}

// The newest entry's id: what the reader has now seen.
export function latestId(entries) {
  return entries.reduce((latest, entry) => Math.max(latest, entry.id), 0);
}
