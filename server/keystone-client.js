// HTTP client for the Keystone knowledge service (REST API v1).
// Every call sends the shared service key and the session's account id; the
// browser never talks to Keystone and never sees the key.
const { readKeystoneConfig } = require("./config");

class KeystoneUnavailable extends Error {
    constructor(reason) { super(`Keystone is unavailable (${reason}).`); this.reason = reason; }
}

function createKeystoneClient({ config = readKeystoneConfig(), fetchImpl = fetch } = {}) {
    const configured = Boolean(config.url && config.serviceKey);
    // Returns { status, body } for every HTTP answer, including 4xx/5xx, so the
    // caller decides what the browser sees. Network failures and timeouts throw
    // KeystoneUnavailable; their details are never forwarded or logged.
    async function call(method, path, userId, { body, timeoutMs = config.timeoutMs } = {}) {
        if (!configured) throw new KeystoneUnavailable("not_configured");
        let response;
        try {
            response = await fetchImpl(`${config.url}/api/v1${path}`, {
                method, signal: AbortSignal.timeout(timeoutMs), redirect: "error",
                headers: { Authorization: `Bearer ${config.serviceKey}`, "X-Keystone-User": userId, Accept: "application/json",
                    ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
                ...(body === undefined ? {} : { body: JSON.stringify(body) })
            });
        } catch (error) {
            throw new KeystoneUnavailable(error?.name === "TimeoutError" ? "timeout" : "unreachable");
        }
        let parsed = null;
        try { parsed = await response.json(); } catch { if (response.ok) throw new KeystoneUnavailable("invalid_response"); }
        return { status: response.status, body: parsed };
    }
    return {
        configured,
        ask: (userId, body) => call("POST", "/ask", userId, { body, timeoutMs: config.askTimeoutMs }),
        conversations: (userId) => call("GET", "/conversations", userId),
        conversation: (userId, id) => call("GET", `/conversations/${id}`, userId),
        deleteConversation: (userId, id) => call("DELETE", `/conversations/${id}`, userId),
        document: (userId, id) => call("GET", `/documents/${id}`, userId),
        rate: (userId, body) => call("POST", "/ratings", userId, { body }),
        adminDocuments: (userId) => call("GET", "/admin/documents", userId),
        uploadDocument: (userId, body) => call("POST", "/admin/documents", userId, { body }),
        deleteDocument: (userId, id) => call("DELETE", `/admin/documents/${id}`, userId),
        adminRatings: (userId) => call("GET", "/admin/ratings", userId),
        adminUnanswered: (userId) => call("GET", "/admin/unanswered", userId)
    };
}
module.exports = { createKeystoneClient, KeystoneUnavailable };
