import assert from 'node:assert/strict';

// Query the dedicated Worker target directly. Page heap and browser RSS
// include unrelated allocations and cannot stand in for this sample.
export async function workerHeap(browser, origin) {
  const cdp = await browser.newBrowserCDPSession();
  try {
    const { targetInfos } = await cdp.send('Target.getTargets');
    const workers = targetInfos.filter(t => t.type === 'worker' && t.url === origin + '/worker.js');
    assert.equal(workers.length, 1);
    const { sessionId } = await cdp.send('Target.attachToTarget', { targetId: workers[0].targetId });
    const response = new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(Error('Worker heap sample timed out')), 5000);
      cdp.on('Target.receivedMessageFromTarget', message => {
        if (message.sessionId !== sessionId) return;
        const reply = JSON.parse(message.message);
        if (reply.id !== 1) return;
        clearTimeout(timeout);
        if (reply.error) reject(Error(reply.error.message));
        else resolve(reply.result);
      });
    });
    await cdp.send('Target.sendMessageToTarget', {
      sessionId, message: JSON.stringify({ id: 1, method: 'Runtime.getHeapUsage' }),
    });
    const { usedSize, backingStorageSize } = await response;
    assert.ok(usedSize > 0 && backingStorageSize >= 0);
    return { workerHeapBytes: usedSize, workerBackingBytes: backingStorageSize };
  } finally {
    await cdp.detach();
  }
}
