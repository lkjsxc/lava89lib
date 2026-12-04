import { createClient } from 'lava89lib';

const form = document.querySelector('#reader');
const relay = document.querySelector('#relay');
const button = form.querySelector('button');
const status = document.querySelector('#status');
const notes = document.querySelector('#notes');

form.addEventListener('submit', async event => {
  event.preventDefault();
  button.disabled = true;
  status.textContent = 'Reading...';
  notes.replaceChildren();
  let client;
  try {
    client = createClient({ relays: [relay.value], storage: 'memory' });
    const events = await client.query({ kinds: [1], limit: 10 }, { timeout: 10000 });
    for (const event of events) {
      const row = document.createElement('li');
      row.textContent = event.content;
      notes.append(row);
    }
    status.textContent = `Received ${events.length} verified notes before EOSE or timeout.`;
  } catch (error) {
    status.textContent = String(error);
  } finally {
    try { await client?.close(); }
    finally { button.disabled = false; }
  }
});
