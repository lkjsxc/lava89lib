import { createClient } from 'lava89lib';
import { toPubkey } from 'lava89lib/nip19';
import { relays } from './relays.js';

const $ = id => document.getElementById(id);
const notes = [];
let newest = 0;

function show(event) {
  if (event.kind === 0) {
    // Relays can hold different versions of a profile. Keep the newest.
    if (event.created_at <= newest) return;
    let profile;
    try { profile = JSON.parse(event.content); } catch { return; }
    newest = event.created_at;
    $('name').textContent = profile?.display_name || profile?.name || 'No name';
    $('about').textContent = profile?.about ?? '';
    $('picture').hidden = !/^https:/.test(profile?.picture);
    if (!$('picture').hidden) $('picture').src = profile.picture;
    return;
  }
  notes.push(event);
  notes.sort((a, b) => b.created_at - a.created_at).splice(5);
  $('notes').replaceChildren(...notes.map(note => {
    const row = document.createElement('li');
    row.textContent = note.content;
    return row;
  }));
}

try {
  const pubkey = toPubkey(new URLSearchParams(location.search).get('who') ?? '');
  // subscribe() shows each event as it arrives. query() waits for every relay.
  createClient({ relays }).subscribe([
    { kinds: [0], authors: [pubkey], limit: 1 },
    { kinds: [1], authors: [pubkey], limit: 5 },
  ], {
    onEvent: show,
    onEose() {
      if (!newest) $('name').textContent = 'No profile found';
      if (!notes.length) $('status').textContent = 'No notes found.';
    },
    onError: error => { $('status').textContent = error.message; },
  });
} catch (error) {
  $('name').textContent = 'Cannot show this profile';
  $('status').textContent = error.message;
}
