(() => {
  "use strict";

  function request(url, options = {}) {
    const { timeoutMs, signal, ...fetchOptions } = options;
    const signals = [];

    if (signal) signals.push(signal);

    if (timeoutMs != null) {
      signals.push(AbortSignal.timeout(timeoutMs));
    }

    const requestSignal = signals.length > 1
      ? AbortSignal.any(signals)
      : signals[0];

    return fetch(url, {
      credentials: "same-origin",
      ...fetchOptions,
      ...(requestSignal ? { signal: requestSignal } : {}),
    });
  }

  window.ZeroDefectApi = Object.freeze({ request });
})();
