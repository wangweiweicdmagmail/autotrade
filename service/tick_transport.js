'use strict';

// Display snapshots are sampled state, not the lossless Pine execution stream.
// One unacknowledged sample bounds both Node's writable queue and Python's
// StreamReader prefetch. Never retain a stale replacement: build from live state
// at the next sampling interval after the receiver acknowledges this one.
function createTickTransport({output, acknowledged = false, onError = () => {}}) {
  let sequence = 0, pending = 0, blocked = 0, failures = 0;
  function acknowledge(message) {
    if (message?.type !== 'tick_ack' || !Number.isSafeInteger(message.sequence) ||
        message.sequence !== pending) return false;
    pending = 0;
    return true;
  }
  function available() {
    if (pending || output.writableLength > 0) {
      blocked++;
      return false;
    }
    return true;
  }
  function publish(frame) {
    if (pending) throw new Error('tick publication already pending');
    const id = ++sequence;
    pending = id;
    const transport = {version: 1, sequence: id, acknowledged, blocked_samples: blocked,
      writable_bytes: output.writableLength || 0, write_errors: failures};
    try {
      output.write(JSON.stringify({...frame, transport}) + '\n', error => {
        if (error) { failures++; onError(error); }
        if (!acknowledged && pending === id) pending = 0;
      });
    } catch (error) {
      pending = 0; failures++; onError(error);
      throw error;
    }
  }
  return {available, publish, acknowledge};
}
module.exports = {createTickTransport};
