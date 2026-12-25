// HomeKit に依存しないロジック。短時間に続けて届く変更をまとめ、API へは1件ずつ送る。
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export function createApi({ baseUrl, token, fetchImpl = fetch, timeoutMs = 8000 }) {
  // API の照明処理は同時リクエストを想定していないため、直列に実行する
  let tail = Promise.resolve();
  return (path, value) => {
    const run = tail.then(async () => {
      const response = await fetchImpl(baseUrl + path, {
        method: 'POST',
        headers: { 'X-Secret-Token': token, 'Content-Type': 'application/json' },
        body: JSON.stringify(value === undefined ? {} : { value }),
        signal: AbortSignal.timeout(timeoutMs),
      });
      // 202 は「Meross 初期化中」で、操作は実行されていない
      if (response.status !== 200) {
        throw new Error(`${path}: HTTP ${response.status} ${(await response.text()).slice(0, 200)}`);
      }
    });
    tail = run.catch(() => {});
    return run;
  };
}

// debounceMs 以内の変更を1つにまとめて send に渡す。呼び出し元には送信結果を返す。
export function createBatcher(send, debounceMs) {
  let pending = null;
  return (change) => {
    if (!pending) {
      const batch = { changes: {} };
      batch.done = sleep(debounceMs).then(() => {
        pending = null;
        return send(batch.changes);
      });
      pending = batch;
    }
    Object.assign(pending.changes, change);
    return pending.done;
  };
}

export function createLight({ api, state, debounceMs = 200 }) {
  state.on ??= false;
  state.brightness ??= 100;
  return createBatcher(async ({ on, brightness }) => {
    if (on === false || brightness === 0) {
      await api('/light/off');
      state.on = false;
      return;
    }
    if (on === true || !state.on) {
      await api('/light/on');
      state.on = true;
    }
    if (brightness !== undefined) {
      await api('/light/brightness', brightness);
      state.brightness = brightness;
    }
  }, debounceMs);
}

export function createAircon({ api, state, debounceMs = 200, offRepeatMs = 1000, onError = () => {} }) {
  state.active ??= false;
  state.mode ??= 'cool';
  let generation = 0;
  return createBatcher(async (changes) => {
    const { active = state.active, mode = state.mode } = changes;
    const current = ++generation;
    if (active) {
      await api(mode === 'heat' ? '/aircon/heat24' : '/aircon/on');
    } else if (changes.active === false) {
      await api('/aircon/off');
      // 赤外線の取りこぼし対策でもう一度送る。その間に別の操作が来たら送らない
      sleep(offRepeatMs)
        .then(() => (current === generation ? api('/aircon/off') : undefined))
        .catch(onError);
    }
    state.active = active;
    state.mode = mode;
  }, debounceMs);
}
