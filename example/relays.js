// Public relays by default. Add ?relay=ws://localhost:7000 (repeatable) to use your own.
const chosen = new URLSearchParams(location.search).getAll('relay');
export const relays = chosen.length ? chosen : ['wss://relay.damus.io', 'wss://nos.lol', 'wss://relay.primal.net'];
