import { createClient } from 'lava89lib';
import { relays } from './relays.js';

const $ = id => document.getElementById(id);
const tag = (new URLSearchParams(location.search).get('tag') ?? 'nostr').replace(/^#/, '').toLowerCase();
const notes = [];
$('title').textContent = '#' + tag;

createClient({ relays }).subscribe({ kinds: [1], '#t': [tag], limit: 20 }, {
  // Events arrive verified and without duplicates, first stored ones, then live ones.
  onEvent(event) {
    notes.push(event);
    notes.sort((a, b) => b.created_at - a.created_at).splice(20);
    $('status').textContent = '';
    $('notes').replaceChildren(...notes.map(note => {
      const row = document.createElement('li');
      row.textContent = note.content;
      return row;
    }));
  },
  onEose() { if (!notes.length) $('status').textContent = 'No notes yet. New ones will appear here.'; },
  onError: error => { $('status').textContent = error.message; },
});
