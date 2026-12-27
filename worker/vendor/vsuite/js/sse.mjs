// Worker-held Server-Sent Events stream. The Durable Object holds a hibernating WebSocket
// (tagged with the channel); the Worker's stream listens to it and forwards each message as an
// SSE event. Heartbeats are produced here, never by calling the object, so they don't wake it.
// Closing/cancelling the stream closes the WebSocket, which lets the object clean up on close.
const enc = new TextEncoder();

/**
 * @param {Request} request
 * @param {DurableObjectStub} stub
 * @param {{channel?: string, sseEvent?: string, heartbeatMs?: number, maxMs?: number, retryMs?: number}} opts
 * @returns {Promise<Response>}
 */
export async function openSse(request, stub, opts = {}) {
	const channel = opts.channel ?? "changed";
	const name = opts.name ?? "global";
	const sseEvent = opts.sseEvent ?? "changed";
	const heartbeatMs = Math.max(0, Number(opts.heartbeatMs ?? 10000));
	const maxMs = Math.max(1000, Number(opts.maxMs ?? 30 * 60 * 1000));
	const retryMs = Math.max(0, Number(opts.retryMs ?? 5000));

	// Connect the Worker to the object over a hibernatable WebSocket. The object accepts it
	// with channel as its tag; the runtime keeps it alive across object eviction.
	const headers = new Headers();
	headers.set("upgrade", "websocket");
	headers.set("x-artery-name", encodeURIComponent(name));
	const tags = [channel, ...(opts.tags ?? [])].filter(Boolean).map((t) => encodeURIComponent(t)).join(",");
	headers.set("x-artery-tags", tags);
	let ws;
	{
		let resp;
		try {
			resp = await stub.fetch(new Request("http://vsuite-live/ws", { headers }));
		} catch (e) {
			return new Response("live updates aren't available\n", { status: 503, headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" } });
		}
		if (resp.status !== 101 || !resp.webSocket) {
			// A closed object refuses the WebSocket with its own 503 JSON and Retry-After.
			if (resp.status === 503) return resp;
			return new Response("live updates aren't available\n", { status: 503, headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" } });
		}
		ws = resp.webSocket;
		ws.accept();
	}

	let timer = null;
	let beat = null;
	let closed = false;
	let controller = null;

	const stop = (closeWs) => {
		if (closed) return;
		closed = true;
		if (beat) clearInterval(beat);
		if (timer) clearTimeout(timer);
		if (closeWs) {
			try { ws.close(1000, "stream ended"); } catch {}
		}
	};

	const stream = new ReadableStream({
		start(c) {
			controller = c;
			const send = (text) => {
				if (closed) return;
				try { c.enqueue(enc.encode(text)); } catch { stop(true); }
			};
			send(`retry: ${retryMs}\n\n`);

			ws.addEventListener("message", (ev) => {
				const data = typeof ev.data === "string" ? ev.data : "";
				// Forward as one complete SSE event. `data` may be empty (an event with no payload).
				send(`event: ${sseEvent}\ndata: ${data}\n\n`);
			});
			ws.addEventListener("close", () => {
				stop(false);
				try { c.close(); } catch {}
			});
			ws.addEventListener("error", () => {
				stop(false);
				try { c.close(); } catch {}
			});

			// Heartbeats are comments from this Worker only. Nothing is sent to the object.
			if (heartbeatMs > 0) {
				beat = setInterval(() => send(": still here\n\n"), heartbeatMs);
			}
			timer = setTimeout(() => {
				send(": bye\n\n");
				stop(true);
				try { c.close(); } catch {}
			}, maxMs);

			request.signal?.addEventListener?.("abort", () => {
				stop(true);
				try { c.close(); } catch {}
			});
		},
		cancel() {
			// The browser went away (or stopped reading): close the WebSocket so the object's
			// webSocketClose runs and removes the socket.
			stop(true);
		},
	});

	return new Response(stream, {
		headers: {
			"content-type": "text/event-stream; charset=utf-8",
			"cache-control": "no-cache, no-transform",
			"x-accel-buffering": "no",
		},
	});
}
