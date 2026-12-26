(() => {
  "use strict";

  let sessionGeneration = 0;
  const responseContexts = new WeakMap();

  window.addEventListener("console-session-reset", () => {
    sessionGeneration++;
  });

  function request(url, options = {}) {
    const generation = sessionGeneration;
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
    }).then(response => {
      responseContexts.set(response, {
        generation,
        signal: requestSignal,
      });

      return response;
    });
  }

  function notifySessionExpired(response) {
    const context = responseContexts.get(response);

    if (
      response.status !== 401 ||
      !context ||
      context.generation !== sessionGeneration ||
      context.signal?.aborted
    ) {
      return false;
    }

    window.dispatchEvent(
      new Event("inspection-session-expired")
    );

    return true;
  }

  window.ZeroDefectApi = Object.freeze({
    request,
    notifySessionExpired,
  });
})();
