// Browser-facing routes for the Keystone assistant and the Knowledge admin.
// TeamPulse authenticates the session, re-reads the account and role from
// PostgreSQL, builds the released context, and calls Keystone server-to-server.
const express = require("express");
const { buildAssistantContext } = require("./assistant-context");
const { KeystoneUnavailable } = require("./keystone-client");

const ASSISTANT_ROLES = ["employee", "manager", "hr", "knowledge_admin"];
const MAX_QUESTION_LENGTH = 2000;
const MAX_FILE_NAME_LENGTH = 255;
const MAX_UPLOAD_BASE64_LENGTH = Math.ceil(5 * 1024 * 1024 / 3) * 4;
const MESSAGES = {
    busy: "Keystone is busy, please try again in a minute.",
    aiFailed: "The AI service failed, please try again.",
    unavailable: "Keystone is unavailable right now. The rest of TeamPulse keeps working.",
    timeout: "Keystone took too long to answer. Please try again.",
    notConfigured: "Keystone is not connected on this deployment.",
    notFound: "Not found",
    invalidQuestion: "Please ask a question of at most 2,000 characters.",
    signIn: "Please sign in again to continue."
};
const identifier = (value) => typeof value === "string" && /^[1-9]\d{0,18}$/.test(value);
const problem = (status, message) => Object.assign(new Error(message), { status });

// Maps Keystone's answer to what the browser may see. Keystone's own detail
// texts pass through only for document upload validation (400), which are
// written for the Knowledge admin; everything else uses fixed messages.
function relay(res, { status, body }, { passBadRequest = false } = {}) {
    if (status >= 200 && status < 300) return res.status(status).json(body);
    if (status === 429) return res.status(429).json({ error: MESSAGES.busy });
    if (status === 502) return res.status(502).json({ error: MESSAGES.aiFailed });
    if (status === 404) return res.status(404).json({ error: MESSAGES.notFound });
    if (status === 400 && passBadRequest && typeof body?.detail === "string") return res.status(400).json({ error: body.detail });
    if (status === 400 || status === 422) return res.status(400).json({ error: "Please check your request and try again." });
    // 401/403 here mean a configuration or contract mismatch between the
    // services, never the user's fault: report Keystone as unavailable.
    console.error(`Keystone answered HTTP ${status}.`);
    return res.status(503).json({ error: MESSAGES.unavailable });
}
function unavailable(res, error) {
    if (!(error instanceof KeystoneUnavailable)) throw error;
    console.error(`Keystone call failed: ${error.reason}.`);
    const status = error.reason === "not_configured" ? 503 : error.reason === "timeout" ? 504 : 503;
    const message = error.reason === "not_configured" ? MESSAGES.notConfigured
        : error.reason === "timeout" ? MESSAGES.timeout : MESSAGES.unavailable;
    return res.status(status).json({ error: message });
}

function installAssistantRoutes(app, { keystone, accounts, services }) {
    const authorize = (roles) => async (req, res, next) => {
        const id = req.session.userId ?? req.session.employeeId;
        if (!id) return res.status(401).json({ error: MESSAGES.signIn });
        const account = await accounts.account(id);
        if (!roles.includes(account.role)) return res.status(403).json({ error: "This space is not available to your role." });
        req.account = account; next();
    };
    const guarded = (handler) => async (req, res) => {
        try { await handler(req, res); } catch (error) { unavailable(res, error); }
    };

    const assistant = express.Router();
    assistant.use(authorize(ASSISTANT_ROLES));
    assistant.post("/ask", guarded(async (req, res) => {
        const { question, conversationId = null } = req.body ?? {};
        if (Object.keys(req.body ?? {}).some((key) => !["question", "conversationId"].includes(key)))
            throw problem(400, "Unexpected question fields.");
        if (typeof question !== "string" || !question.trim() || question.length > MAX_QUESTION_LENGTH)
            throw problem(400, MESSAGES.invalidQuestion);
        if (conversationId !== null && !(Number.isSafeInteger(conversationId) && conversationId > 0))
            throw problem(400, "Choose a valid conversation.");
        if (!keystone.configured) throw new KeystoneUnavailable("not_configured");
        const context = await buildAssistantContext(req.account, services);
        relay(res, await keystone.ask(req.account.user_id, { question, conversation_id: conversationId, context }));
    }));
    assistant.get("/conversations", guarded(async (req, res) => relay(res, await keystone.conversations(req.account.user_id))));
    assistant.get("/conversations/:id", guarded(async (req, res) => {
        if (!identifier(req.params.id)) throw problem(404, MESSAGES.notFound);
        relay(res, await keystone.conversation(req.account.user_id, req.params.id));
    }));
    assistant.delete("/conversations/:id", guarded(async (req, res) => {
        if (!identifier(req.params.id)) throw problem(404, MESSAGES.notFound);
        relay(res, await keystone.deleteConversation(req.account.user_id, req.params.id));
    }));
    assistant.get("/documents/:id", guarded(async (req, res) => {
        if (!identifier(req.params.id)) throw problem(404, MESSAGES.notFound);
        relay(res, await keystone.document(req.account.user_id, req.params.id));
    }));
    assistant.post("/ratings", guarded(async (req, res) => {
        const { messageId, isPositive } = req.body ?? {};
        if (Object.keys(req.body ?? {}).length !== 2 || !Number.isSafeInteger(messageId) || messageId < 1 || typeof isPositive !== "boolean")
            throw problem(400, "Choose an answer and a rating.");
        relay(res, await keystone.rate(req.account.user_id, { message_id: messageId, is_positive: isPositive }));
    }));
    app.use("/api/assistant", assistant);

    const admin = express.Router();
    admin.use(authorize(["knowledge_admin"]));
    admin.get("/documents", guarded(async (req, res) => relay(res, await keystone.adminDocuments(req.account.user_id))));
    admin.post("/documents", guarded(async (req, res) => {
        const { fileName, contentBase64, audience } = req.body ?? {};
        if (Object.keys(req.body ?? {}).length !== 3 || typeof fileName !== "string" || !fileName.trim()
            || fileName.length > MAX_FILE_NAME_LENGTH || typeof contentBase64 !== "string"
            || contentBase64.length > MAX_UPLOAD_BASE64_LENGTH || typeof audience !== "string" || audience.length > 40)
            throw problem(400, "Choose a .txt, .md or .pdf file of at most 5 MB and who can see it.");
        relay(res, await keystone.uploadDocument(req.account.user_id,
            { file_name: fileName, content_base64: contentBase64, audience }), { passBadRequest: true });
    }));
    admin.delete("/documents/:id", guarded(async (req, res) => {
        if (!identifier(req.params.id)) throw problem(404, MESSAGES.notFound);
        relay(res, await keystone.deleteDocument(req.account.user_id, req.params.id));
    }));
    admin.get("/ratings", guarded(async (req, res) => relay(res, await keystone.adminRatings(req.account.user_id))));
    admin.get("/unanswered", guarded(async (req, res) => relay(res, await keystone.adminUnanswered(req.account.user_id))));
    app.use("/api/knowledge-admin", admin);
}
module.exports = { installAssistantRoutes, MESSAGES, MAX_UPLOAD_BASE64_LENGTH };
