// Keystone merger: browser rendering of the assistant and Knowledge admin screens.
const test = require("node:test");
const assert = require("node:assert/strict");

test("answers are escaped before simple formatting, so model output cannot inject markup", async () => {
    const { formatAnswer } = await import("../public/js/assistant.mjs");
    const html = formatAnswer("Use **both**:\n\n- one <script>alert(1)</script>\n- two\n\nLine a\nline b");
    assert(html.includes("&lt;script&gt;") && !html.includes("<script>"));
    assert(html.includes("<strong>both</strong>"));
    assert(html.includes("<ul><li>one &lt;script&gt;alert(1)&lt;/script&gt;</li><li>two</li></ul>"));
    assert(html.includes("<p>Line a<br>line b</p>"));
});

test("an unanswered question shows No answer found without sources or suggestions", async () => {
    const { renderMessage } = await import("../public/js/assistant.mjs");
    const html = renderMessage({ id: 4, role: "assistant", content: "No answer found.", sources: [], data_sources: [], suggestions: [], rating: null, is_hidden: false });
    assert(html.includes("No answer found.") && html.includes("does not invent one"));
    assert(!html.includes("chat-sources") && !html.includes("suggestion-card"));
});

test("sources and every suggestion kind render with escaped text and the right action", async () => {
    const { renderMessage } = await import("../public/js/assistant.mjs");
    const html = renderMessage({ id: 7, role: "assistant", content: "Answer", rating: true, is_hidden: false,
        sources: [{ id: 3, name: "Guide <b>" }], data_sources: ["Team wellbeing: Platform"],
        suggestions: [{ kind: "activity", activity_id: "2", title: "Webinar <i>" }, { kind: "support_sessions" },
            { kind: "existing_action", action_id: "1", title: "Plan" },
            { kind: "new_action", team_id: "1", team_name: "Platform", area: "workloadBalance", title: "Reset", description: "Do it", source_week: "2026-11-30" },
            { kind: "existing_activity", activity_id: "5", title: "Workshop" },
            { kind: "new_activity", department_id: null, department_name: null, area: "stress", type: "webinar", format: "online", duration_minutes: 45, title: "Calm", description: "d", source_week: null }] });
    assert(html.includes('data-source-document="3"') && html.includes("Guide &lt;b&gt;") && html.includes("Team wellbeing: Platform"));
    assert(html.includes('data-activity="2"') && html.includes("Webinar &lt;i&gt;"));
    assert(html.includes('href="#sessions"') && html.includes('href="#action-plans"') && html.includes('href="#activity-edit-5"'));
    assert(html.includes("data-suggest-action") && html.includes("Workload Balance") && html.includes("week of 30 Nov"));
    assert(html.includes("data-suggest-activity") && html.includes("All employees") && html.includes("Webinar · Online · 45 min"));
    assert(html.includes('data-rate="up" data-message="7" aria-pressed="true"'));
});

test("a hidden answer shows its notice and cannot be rated", async () => {
    const { renderMessage } = await import("../public/js/assistant.mjs");
    const html = renderMessage({ id: 9, role: "assistant", content: "This answer is no longer available.", sources: [], data_sources: [], suggestions: [], is_hidden: true });
    assert(html.includes("no longer available") && !html.includes("data-rate"));
});

test("Knowledge admin lists never show names and hide Manager and HR text", async () => {
    const { renderRatings, renderUnanswered } = await import("../public/js/knowledge-admin.mjs");
    const ratings = renderRatings([
        { id: 1, is_positive: true, question: "Yoga class <x>?", answer: "No.", asker_role: "employee", cited_documents: ["Wellbeing Support Guide"], created_at: "2026-12-12T10:00:00Z", is_chat_deleted: true },
        { id: 2, is_positive: false, question: null, answer: null, asker_role: "manager", cited_documents: [], created_at: "2026-12-12T11:00:00Z", is_chat_deleted: false }]);
    assert(ratings.includes("Yoga class &lt;x&gt;?") && ratings.includes("chat deleted") && ratings.includes("Sources: Wellbeing Support Guide"));
    assert(ratings.includes("Manager question (text not shown)") && ratings.includes("No document cited"));
    const unanswered = renderUnanswered([{ question: null, asker_role: "hr", created_at: "2026-12-12T10:00:00Z" }]);
    assert(unanswered.includes("Text not shown") && unanswered.includes("HR"));
});

test("a failed first question shows the error and Retry instead of the empty-chat introduction", async () => {
    const assistant = await import("../public/js/assistant.mjs?first-question-error");
    const api = { conversations: async () => [], ask: async () => { throw new assistant.AssistantError("Keystone is busy, please try again in a minute.", 429); } };
    const element = { textContent: "", disabled: false, focus() {}, scrollTop: 0, scrollHeight: 0 };
    const listeners = {}, root = { innerHTML: "", addEventListener: (type, handler) => { listeners[type] = handler; }, querySelector: () => element };
    globalThis.document = { querySelector: (selector) => selector === "#assistant-root" ? root : null };
    try {
        assistant.resetAssistantState();
        await assistant.loadAssistant(api);
        assistant.bindAssistant("employee", api, { toast() {}, openDialog() {} });
        listeners.input({ target: { id: "assistant-question", value: "Is there yoga?" } });
        listeners.submit({ preventDefault() {} });
        await new Promise((resolve) => setTimeout(resolve, 0));
        assert(root.innerHTML.includes("Keystone is busy, please try again in a minute."));
        assert(root.innerHTML.includes("data-retry-question") && root.innerHTML.includes("Is there yoga?"));
        assert(!root.innerHTML.includes("assistant-intro"));
    } finally { delete globalThis.document; assistant.resetAssistantState(); }
});
