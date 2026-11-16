"""An in-memory transport for tests: start the SDK and see what it would send."""
from sentry_sdk.transport import Transport


class MemoryTransport(Transport):
    def __init__(self, options=None):
        super().__init__(options)
        self.envelopes = []

    def capture_envelope(self, envelope):
        self.envelopes.append(envelope)

    def items(self, kind):
        """The JSON payloads of every sent item of one type (event, transaction, log)."""
        return [item.payload.json for env in self.envelopes for item in env.items if item.type == kind]
