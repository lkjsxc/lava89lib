import { createClient } from 'lava89lib';
import { relays } from './relays.js';

const $ = id => document.getElementById(id);

$('form').addEventListener('submit', async submit => {
  submit.preventDefault();
  const button = submit.submitter;
  button.disabled = true;
  $('results').replaceChildren();
  $('status').textContent = 'Waiting for your signature and the relays...';
  // Read window.nostr on click: extensions can add it after the page loads.
  const client = createClient({ relays, signer: window.nostr });
  try {
    await client.publish({
      kind: 1,
      created_at: Math.floor(Date.now() / 1000),
      tags: [],
      content: $('text').value,
    }, {
      onResult({ url, ok, message }) {
        const row = document.createElement('li');
        row.textContent = `${url} ${ok ? 'accepted' : message}`;
        $('results').append(row);
      },
    });
    $('status').textContent = 'Done.';
  } catch (error) {
    $('status').textContent = 'Not posted: ' + error.message;
  } finally {
    button.disabled = false;
    await client.close();
  }
});
