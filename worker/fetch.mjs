// Safe outgoing HTTP for Workers: never follow a redirect (a client secret, code or token must
// not be carried to another host) and always have a time limit. Apps call installOutboundFetch()
// once in worker.js, and optionally pass `before` to serve internal binding bridges first.
export function installOutboundFetch({ timeoutMs = 10000, before } = {}) {
	const realFetch = globalThis.fetch.bind(globalThis);
	globalThis.fetch = async (input, init = {}) => {
		if (before) {
			const handled = await before(input, init, realFetch);
			if (handled !== undefined) return handled;
		}
		const limit = AbortSignal.timeout(timeoutMs);
		const signal = init.signal ? AbortSignal.any([init.signal, limit]) : limit;
		// redirect is forced last so a caller (or Request object) cannot turn following back on.
		return realFetch(input, { ...init, signal, redirect: "manual" });
	};
	return realFetch;
}
