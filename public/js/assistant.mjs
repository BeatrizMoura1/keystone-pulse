import { escapeHtml as e, icon, dateLabel } from "./ui.mjs";
import { ACTION_AREAS } from "./actions.mjs";
import { REPORT_METRICS } from "./reporting.mjs";
import { activityTypeLabel } from "./hr-activities.mjs";

// Keystone assistant inside TeamPulse. The browser only talks to TeamPulse
// (/api/assistant); TeamPulse adds the released context and calls Keystone.
export const NO_ANSWER_TEXT = "No answer found.";
export const MAX_QUESTION_LENGTH = 2000;
const OFFLINE_MESSAGE = "Could not reach Keystone. Check your internet connection and retry.";
const GENERIC_MESSAGE = "Something went wrong on our side, please try again.";

export class AssistantError extends Error {
    constructor(message, status = 0) { super(message); this.status = status; }
}
export function createAssistantApi(base = "/api/assistant") {
    async function request(path, method = "GET", body) {
        let response;
        try {
            response = await fetch(`${base}${path}`, { method, credentials: "same-origin", cache: "no-store",
                headers: { Accept: "application/json", ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
                ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
        } catch { throw new AssistantError(OFFLINE_MESSAGE); }
        let data = null;
        try { data = await response.json(); } catch { /* A non-JSON error keeps the generic message. */ }
        if (!response.ok) throw new AssistantError(typeof data?.error === "string" ? data.error : GENERIC_MESSAGE, response.status);
        return data;
    }
    return {
        ask: (question, conversationId = null) => request("/ask", "POST", { question, conversationId }),
        conversations: () => request("/conversations"),
        conversation: (id) => request(`/conversations/${encodeURIComponent(id)}`),
        deleteConversation: (id) => request(`/conversations/${encodeURIComponent(id)}`, "DELETE"),
        document: (id) => request(`/documents/${encodeURIComponent(id)}`),
        rate: (messageId, isPositive) => request("/ratings", "POST", { messageId, isPositive })
    };
}

export const ROLE_COPY = {
    employee: {
        subtitle: "Ask about company policies, support and the activities you can join.",
        privacy: "Keystone answers from company documents and upcoming activities. It never sees your check-ins or bookings. Your questions are never shown with your name; if Keystone finds no answer, or you rate an answer, the Knowledge admin may read that question without your name, to improve the documents.",
        examples: ["Is there an activity that could help me with a stressful week?", "How do I book a confidential psychologist session?", "Will my manager know if I book a psychologist session?"]
    },
    manager: {
        subtitle: "Ask what your team could do next. Suggestions use your team's released results and company playbooks.",
        privacy: "Keystone sees only your own team's released aggregates (the same ones on your dashboard) and your team's action plans, never individual answers. Your questions and answers stay private: the Knowledge admin sees only whether you rated an answer up or down.",
        examples: ["What should my team do about the workload trend?", "Do any of our action plans already address workload?", "How do I run a blameless retrospective?"]
    },
    hr: {
        subtitle: "Ask which wellbeing activities to offer, based on released organization and department results.",
        privacy: "Keystone sees only released organization and department aggregates and the activity catalogue with registration counts, never individual answers or attendees. Your questions and answers stay private: the Knowledge admin sees only whether you rated an answer up or down.",
        examples: ["Which activities should we offer to Engineering next month?", "Is there an existing activity we could reuse for stress?", "Which areas need attention across the organization?"]
    },
    knowledge_admin: {
        subtitle: "Ask about any document, including restricted ones, to check what employees will be told.",
        privacy: "As Knowledge admin you see every document. Keystone never sends you wellbeing results.",
        examples: ["How many psychologist sessions can employees book per year?", "What is in the Product team's launch recovery plan?", "What are the rest rules after an on-call call-out?"]
    }
};

const state = { conversations: [], current: null, pending: null, error: null, draft: "", loadError: null };
export function resetAssistantState() {
    Object.assign(state, { conversations: [], current: null, pending: null, error: null, draft: "", loadError: null });
}
const areaLabel = (key) => [...ACTION_AREAS, ...REPORT_METRICS].find((area) => area.key === key)?.label ?? key;
const bold = (html) => html.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
// Escapes first, then adds only paragraphs, line breaks, simple lists and bold.
export function formatAnswer(text) {
    return e(text).split(/\n{2,}/).map((block) => {
        const lines = block.split("\n").filter((line) => line.trim());
        if (lines.length && lines.every((line) => /^\s*([-*•]|\d+\.)\s+/.test(line)))
            return `<ul>${lines.map((line) => `<li>${bold(line.replace(/^\s*([-*•]|\d+\.)\s+/, ""))}</li>`).join("")}</ul>`;
        return `<p>${bold(lines.join("<br>"))}</p>`;
    }).join("");
}
export function renderSuggestion(suggestion, messageId, index) {
    const ref = `data-message="${e(messageId)}" data-index="${index}"`;
    if (suggestion.kind === "activity") return `<article class="suggestion-card"><span class="tag">${icon("sparkle")}Upcoming activity</span><h4>${e(suggestion.title)}</h4><button type="button" class="button secondary" data-activity="${e(suggestion.activity_id)}">View activity ${icon("arrow")}</button></article>`;
    if (suggestion.kind === "support_sessions") return `<article class="suggestion-card"><span class="tag">${icon("heart")}Confidential support</span><h4>Psychologist sessions</h4><p>Private, and never shared with your manager or HR.</p><a class="button secondary" href="#sessions">Explore sessions ${icon("arrow")}</a></article>`;
    if (suggestion.kind === "existing_action") return `<article class="suggestion-card"><span class="tag">${icon("check")}Existing action plan</span><h4>${e(suggestion.title)}</h4><a class="button secondary" href="#action-plans">Open action plans ${icon("arrow")}</a></article>`;
    if (suggestion.kind === "new_action") return `<article class="suggestion-card"><span class="tag">${icon("check")}Suggested action · ${e(suggestion.team_name)} · ${e(areaLabel(suggestion.area))}</span><h4>${e(suggestion.title)}</h4><p>${e(suggestion.description)}</p>${suggestion.source_week ? `<p class="field-help">Linked to the released result for the week of ${e(dateLabel(suggestion.source_week))}.</p>` : ""}<button type="button" class="button secondary" data-suggest-action ${ref}>Review and create action ${icon("arrow")}</button></article>`;
    if (suggestion.kind === "existing_activity") return `<article class="suggestion-card"><span class="tag">${icon("sparkle")}Existing activity</span><h4>${e(suggestion.title)}</h4><a class="button secondary" href="#activity-edit-${e(suggestion.activity_id)}">Manage activity ${icon("arrow")}</a></article>`;
    if (suggestion.kind === "new_activity") return `<article class="suggestion-card"><span class="tag">${icon("sparkle")}Suggested activity · ${e(suggestion.department_name ?? "All employees")} · ${e(areaLabel(suggestion.area))}</span><h4>${e(suggestion.title)}</h4><p>${e(suggestion.description)}</p><p class="field-help">${e(activityTypeLabel(suggestion.type))} · ${suggestion.format === "online" ? "Online" : "In person"} · ${Number(suggestion.duration_minutes)} min</p><button type="button" class="button secondary" data-suggest-activity ${ref}>Review as a draft activity ${icon("arrow")}</button></article>`;
    return "";
}
export function renderMessage(message) {
    if (message.role === "user") return `<div class="chat-message chat-message--user"><p class="sr-only">You asked:</p><p>${e(message.content)}</p></div>`;
    const noAnswer = message.content === NO_ANSWER_TEXT;
    const chips = [...(message.sources ?? []).map((source) => `<button type="button" class="source-chip" data-source-document="${e(source.id)}" aria-label="Read source document: ${e(source.name)}">${icon("layers")}${e(source.name)}</button>`),
        ...(message.data_sources ?? []).map((name) => `<span class="source-chip source-chip--data">${icon("chart")}${e(name)}</span>`)];
    const sources = chips.length ? `<div class="chat-sources"><span class="chat-sources-label">Sources</span>${chips.join("")}</div>` : "";
    const suggestions = message.suggestions?.length ? `<div class="suggestion-grid">${message.suggestions.map((suggestion, index) => renderSuggestion(suggestion, message.id, index)).join("")}</div>` : "";
    const rating = message.is_hidden ? "" : `<div class="chat-rating" role="group" aria-label="Rate this answer"><button type="button" class="icon-button" data-rate="up" data-message="${e(message.id)}" aria-pressed="${message.rating === true}" aria-label="Helpful answer">👍</button><button type="button" class="icon-button" data-rate="down" data-message="${e(message.id)}" aria-pressed="${message.rating === false}" aria-label="Not helpful">👎</button></div>`;
    return `<div class="chat-message chat-message--assistant${noAnswer ? " chat-message--empty" : ""}"><p class="sr-only">Keystone answered:</p><div class="chat-answer">${noAnswer ? `<p><strong>${NO_ANSWER_TEXT}</strong></p><p class="field-help">The documents do not contain this answer. Keystone does not invent one; the Knowledge admin is told which questions had no answer.</p>` : message.is_hidden ? `<p class="muted">${e(message.content)}</p>` : formatAnswer(message.content)}</div>${sources}${suggestions}${rating}</div>`;
}
function renderMessages(role) {
    const messages = state.current?.messages ?? [];
    if (!messages.length && !state.pending && !state.error) {
        return `<div class="assistant-intro">${icon("message")}<h2>Ask Keystone</h2><p>Every answer names its sources. If the documents and data do not contain the answer, Keystone says "${NO_ANSWER_TEXT}".</p><div class="assistant-examples" role="group" aria-label="Example questions">${ROLE_COPY[role].examples.map((example) => `<button type="button" class="example-chip" data-example>${e(example)}</button>`).join("")}</div></div>`;
    }
    const pending = state.pending ? `${renderMessage({ role: "user", content: state.pending })}<div class="chat-message chat-message--assistant chat-message--pending" role="status"><span class="chat-typing" aria-hidden="true"><i></i><i></i><i></i></span>Keystone is reading your documents…</div>` : "";
    const error = state.error ? `${renderMessage({ role: "user", content: state.error.question })}<div class="error-panel chat-error" role="alert"><p>${e(state.error.message)}</p><button type="button" class="button secondary" data-retry-question>Retry</button></div>` : "";
    return messages.map(renderMessage).join("") + pending + error;
}
function renderChats() {
    return `<button type="button" class="button" data-new-chat>${icon("message")}New chat</button>${state.conversations.length ? `<ul class="chat-list" aria-label="Saved chats">${state.conversations.map((conversation) => `<li class="${state.current?.id === conversation.id ? "is-current" : ""}"><button type="button" class="chat-open" data-open-chat="${e(conversation.id)}"${state.current?.id === conversation.id ? ' aria-current="true"' : ""}><span>${e(conversation.title)}</span><small>${e(dateLabel(conversation.updated_at))}</small></button><button type="button" class="icon-button chat-delete" data-delete-chat="${e(conversation.id)}" aria-label="Delete chat: ${e(conversation.title)}">${icon("close")}</button></li>`).join("")}</ul>` : '<p class="field-help">Your saved chats will appear here. They stay after you sign out.</p>'}`;
}
export function renderAssistantBody(role) {
    if (state.loadError) return `<div class="error-panel" role="alert"><p>${e(state.loadError)}</p><button type="button" class="button secondary" data-assistant-reload>Try again</button></div>`;
    const busy = Boolean(state.pending);
    return `<div class="assistant-layout"><aside class="card assistant-chats" aria-label="Chats">${renderChats()}</aside>
        <section class="card assistant-panel" aria-label="Conversation"><div class="assistant-messages" id="assistant-messages" aria-live="polite">${renderMessages(role)}</div>
        <form id="assistant-form" class="assistant-form"><label class="sr-only" for="assistant-question">Your question</label><textarea id="assistant-question" name="question" rows="2" maxlength="${MAX_QUESTION_LENGTH}" placeholder="Ask a question…" aria-describedby="assistant-count"${busy ? " disabled" : ""}>${e(state.draft)}</textarea><div class="assistant-form-footer"><span id="assistant-count" class="field-help">${state.draft.length} / ${MAX_QUESTION_LENGTH}</span><button type="submit" class="button" data-send${busy || !state.draft.trim() ? " disabled" : ""}>Send ${icon("arrow")}</button></div></form></section></div>`;
}
export function renderAssistantView(role) {
    return `<div class="assistant"><div class="page-heading"><div><p class="eyebrow">ASK KEYSTONE</p><h1 id="page-title" tabindex="-1">Ask Keystone</h1><p class="subtitle">${e(ROLE_COPY[role].subtitle)}</p></div></div>
        <div class="notice">${icon("shield")}<p>${e(ROLE_COPY[role].privacy)}</p></div><div id="assistant-root">${renderAssistantBody(role)}</div></div>`;
}

export async function loadAssistant(api) {
    try { state.conversations = await api.conversations(); state.loadError = null; }
    catch (error) { state.loadError = error.message; }
}
// handlers: { openDialog, toast, createAction(prefill), draftActivity(prefill) }
export function bindAssistant(role, api, handlers) {
    const root = document.querySelector("#assistant-root");
    if (!root) return;
    const rerender = (focusQuestion = false) => {
        root.innerHTML = renderAssistantBody(role);
        const messages = root.querySelector("#assistant-messages");
        if (messages) messages.scrollTop = messages.scrollHeight;
        if (focusQuestion) root.querySelector("#assistant-question")?.focus();
    };
    async function send(question) {
        state.pending = question; state.error = null; state.draft = ""; rerender();
        try {
            const reply = await api.ask(question, state.current?.id ?? null);
            const answer = { id: reply.message_id, role: "assistant", content: reply.answer, sources: reply.sources,
                data_sources: reply.data_sources, suggestions: reply.suggestions, rating: null, is_hidden: false };
            const messages = state.current?.id === reply.conversation_id ? state.current.messages : [];
            state.current = { id: reply.conversation_id, title: reply.title, messages: [...messages, { role: "user", content: question }, answer] };
            try { state.conversations = await api.conversations(); } catch { /* The answer is shown even if the list cannot refresh. */ }
        } catch (error) {
            state.error = { question, message: error.message };
            state.draft = question;
        } finally { state.pending = null; rerender(true); }
    }
    root.addEventListener("input", (event) => {
        if (event.target.id !== "assistant-question") return;
        state.draft = event.target.value;
        root.querySelector("#assistant-count").textContent = `${state.draft.length} / ${MAX_QUESTION_LENGTH}`;
        root.querySelector("[data-send]").disabled = Boolean(state.pending) || !state.draft.trim();
    });
    root.addEventListener("keydown", (event) => {
        if (event.target.id === "assistant-question" && event.key === "Enter" && !event.shiftKey && !event.isComposing) {
            event.preventDefault(); root.querySelector("#assistant-form").requestSubmit();
        }
    });
    root.addEventListener("submit", (event) => {
        event.preventDefault();
        const question = state.draft;
        if (state.pending || !question.trim() || question.length > MAX_QUESTION_LENGTH) return;
        send(question);
    });
    root.addEventListener("click", async (event) => {
        const button = event.target.closest("button");
        if (!button || button.disabled) return;
        try {
            if (button.hasAttribute("data-example")) { state.draft = button.textContent; rerender(true); }
            else if (button.hasAttribute("data-retry-question")) { const question = state.error.question; state.error = null; await send(question); }
            else if (button.hasAttribute("data-assistant-reload")) { await loadAssistant(api); rerender(); }
            else if (button.hasAttribute("data-new-chat")) { Object.assign(state, { current: null, error: null, draft: "" }); rerender(true); }
            else if (button.dataset.openChat) {
                state.current = await api.conversation(button.dataset.openChat); state.error = null; rerender();
            } else if (button.dataset.deleteChat) {
                await api.deleteConversation(button.dataset.deleteChat);
                if (String(state.current?.id) === button.dataset.deleteChat) state.current = null;
                state.conversations = await api.conversations(); rerender(); handlers.toast("Chat deleted.");
            } else if (button.dataset.sourceDocument) {
                const source = await api.document(button.dataset.sourceDocument);
                handlers.openDialog(source.name, `<span class="tag">${icon("people")}Visible to: ${e(source.audience)}</span><div class="source-text">${e(source.content)}</div>`);
            } else if (button.dataset.rate) {
                const isPositive = button.dataset.rate === "up";
                await api.rate(Number(button.dataset.message), isPositive);
                const message = state.current?.messages.find((item) => String(item.id) === button.dataset.message);
                if (message) message.rating = isPositive;
                rerender(); handlers.toast("Thank you. Your rating helps improve the documents.");
            } else if (button.hasAttribute("data-suggest-action") || button.hasAttribute("data-suggest-activity")) {
                const message = state.current?.messages.find((item) => String(item.id) === button.dataset.message);
                const suggestion = message?.suggestions?.[Number(button.dataset.index)];
                if (!suggestion) return;
                if (suggestion.kind === "new_action") await handlers.createAction({ teamId: suggestion.team_id, area: suggestion.area,
                    title: suggestion.title, description: suggestion.description, ...(suggestion.source_week ? { sourceWeek: suggestion.source_week } : {}) });
                else handlers.draftActivity({ departmentId: suggestion.department_id ?? "", area: suggestion.area, type: suggestion.type,
                    format: suggestion.format, duration: suggestion.duration_minutes, title: suggestion.title, description: suggestion.description,
                    audience: suggestion.department_id ? "department" : "all_employees", publication: "draft",
                    ...(suggestion.source_week && suggestion.department_id ? { sourceWeek: suggestion.source_week } : {}) });
            }
        } catch (error) { handlers.toast(error.message); }
    });
    const messages = root.querySelector("#assistant-messages");
    if (messages) messages.scrollTop = messages.scrollHeight;
}
