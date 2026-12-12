import { escapeHtml as e, icon, dateLabel, timeLabel } from "./ui.mjs";
import { AssistantError } from "./assistant.mjs";

// Keystone's admin side inside TeamPulse: documents, ratings and unanswered
// questions. Reached only by the Knowledge admin role; TeamPulse checks the
// role again on every request before calling Keystone.
export const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
export const ADMIN_ROUTES = ["documents", "ratings", "unanswered", "assistant"];
const ROLE_LABELS = { employee: "Employee", manager: "Manager", hr: "HR", knowledge_admin: "Knowledge admin" };

export function createKnowledgeAdminApi(base = "/api/knowledge-admin") {
    async function request(path, method = "GET", body) {
        let response;
        try {
            response = await fetch(`${base}${path}`, { method, credentials: "same-origin", cache: "no-store",
                headers: { Accept: "application/json", ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
                ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
        } catch { throw new AssistantError("Could not reach Keystone. Check your internet connection and retry."); }
        let data = null;
        try { data = await response.json(); } catch { /* A non-JSON error keeps the generic message. */ }
        if (!response.ok) throw new AssistantError(typeof data?.error === "string" ? data.error
            : "Something went wrong on our side, please try again.", response.status);
        return data;
    }
    return {
        async startSession() {
            let response;
            try { response = await fetch("/api/prototype/knowledge-admin-session", { method: "POST", credentials: "same-origin",
                cache: "no-store", headers: { "Content-Type": "application/json" }, body: "{}" }); }
            catch { throw new AssistantError("We couldn’t reach the service. Please try again."); }
            if (!response.ok) throw new AssistantError("Demo access is unavailable. Please try again.", response.status);
        },
        documents: () => request("/documents"),
        upload: (fileName, contentBase64, audience) => request("/documents", "POST", { fileName, contentBase64, audience }),
        remove: (id) => request(`/documents/${encodeURIComponent(id)}`, "DELETE"),
        ratings: () => request("/ratings"),
        unanswered: () => request("/unanswered")
    };
}
export function readFileAsBase64(file) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",", 2)[1] ?? "");
        reader.onerror = () => reject(new AssistantError("The file could not be read. Please choose it again."));
        reader.readAsDataURL(file);
    });
}
const heading = (eyebrow, title, subtitle) => `<div class="page-heading"><div><p class="eyebrow">${e(eyebrow)}</p><h1 id="page-title" tabindex="-1">${e(title)}</h1><p class="subtitle">${e(subtitle)}</p></div></div>`;
const when = (value) => `${dateLabel(value, { year: "numeric" })} · ${timeLabel(value)}`;

export function renderDocuments(data) {
    return `${heading("KNOWLEDGE ADMIN", "Documents", "Keystone answers only from these documents. Choose who can see each one: everyone, a department or a team.")}
        <section class="card admin-upload"><h2>Upload a document</h2><form id="document-upload-form" class="admin-upload-form">
        <label>File (.txt, .md or .pdf, at most 5 MB)<input type="file" name="file" accept=".txt,.md,.pdf,text/plain,text/markdown,application/pdf" required></label>
        <label>Who can see it<select name="audience" required>${data.audiences.map((audience) => `<option value="${e(audience.value)}">${e(audience.label)}</option>`).join("")}</select></label>
        <button type="submit" class="button">${icon("download")}Upload</button></form>
        <p class="field-help">A document with the same name replaces the current one. It can be cited in the next answer.</p><p id="document-upload-error" class="form-error" role="alert" hidden></p></section>
        <section class="card action-list"><div class="section-heading"><h2>Current documents</h2><span class="tag">${data.documents.length} documents</span></div>
        ${data.documents.length ? `<div class="table-wrap"><table><caption class="sr-only">Documents Keystone answers from</caption><thead><tr><th scope="col">Document</th><th scope="col">Visible to</th><th scope="col">Size</th><th scope="col"><span class="sr-only">Actions</span></th></tr></thead><tbody>${data.documents.map((document) => `<tr><th scope="row">${e(document.name)}</th><td>${e(document.audience)}</td><td>${Number(document.num_chars).toLocaleString("en-GB")} characters</td><td><button type="button" class="button ghost" data-delete-document="${e(document.id)}" data-document-name="${e(document.name)}">Delete</button></td></tr>`).join("")}</tbody></table></div>` : '<div class="empty-state"><h3>No documents yet</h3><p>Upload the first document above.</p></div>'}</section>`;
}
export function renderRatings(ratings) {
    return `${heading("KNOWLEDGE ADMIN", "Ratings", "Thumbs up or down on Keystone's answers, newest first. Use thumbs down to find documents that need fixing.")}
        <div class="notice">${icon("shield")}<p>Names are never shown. Manager and HR answers contain team or department wellbeing results, so for those only the rating and the cited documents are kept.</p></div>
        <section class="card action-list">${ratings.length ? ratings.map((rating) => `<article class="action-row admin-rating"><div class="action-row-heading"><h3>${rating.question === null ? `${e(ROLE_LABELS[rating.asker_role])} question (text not shown)` : e(rating.question)}</h3><span class="action-status action-status--${rating.is_positive ? "completed" : "planned"}">${rating.is_positive ? "👍 Helpful" : "👎 Not helpful"}</span></div>
            ${rating.answer === null ? "" : `<p class="action-description">${e(rating.answer)}</p>`}
            <p class="field-help">${e(ROLE_LABELS[rating.asker_role] ?? rating.asker_role)} · ${e(when(rating.created_at))}${rating.is_chat_deleted ? " · chat deleted" : ""}${rating.cited_documents.length ? ` · Sources: ${e(rating.cited_documents.join(", "))}` : " · No document cited"}</p></article>`).join("")
        : '<div class="empty-state"><h3>No ratings yet</h3><p>Ratings appear here when people rate Keystone\'s answers.</p></div>'}</section>`;
}
export function renderUnanswered(questions) {
    return `${heading("KNOWLEDGE ADMIN", "Unanswered questions", "Questions Keystone answered with \"No answer found.\", newest first. Each one points to a document that may be missing.")}
        <div class="notice">${icon("shield")}<p>Names are never shown. Manager and HR questions are about team or department wellbeing, so only their count and date are listed.</p></div>
        <section class="card action-list">${questions.length ? `<div class="table-wrap"><table><caption class="sr-only">Questions without an answer</caption><thead><tr><th scope="col">Question</th><th scope="col">Asked by</th><th scope="col">Date</th></tr></thead><tbody>${questions.map((row) => `<tr><th scope="row">${row.question === null ? '<span class="muted">Text not shown</span>' : e(row.question)}</th><td>${e(ROLE_LABELS[row.asker_role] ?? row.asker_role)}</td><td>${e(when(row.created_at))}</td></tr>`).join("")}</tbody></table></div>`
        : '<div class="empty-state"><h3>No unanswered questions</h3><p>Every question so far was answered from the documents.</p></div>'}</section>`;
}
// handlers: { openDialog, closeDialog, toast, rerender }
export function bindDocuments(api, handlers) {
    const form = document.querySelector("#document-upload-form");
    form?.addEventListener("submit", async (event) => {
        event.preventDefault();
        const error = document.querySelector("#document-upload-error"); error.hidden = true;
        const button = form.querySelector('[type="submit"]'); const file = form.elements.file.files[0];
        const fail = (message) => { error.textContent = message; error.hidden = false; };
        if (!file) return fail("Choose a file to upload.");
        if (file.size > MAX_UPLOAD_BYTES) return fail("Choose a file of at most 5 MB.");
        button.disabled = true;
        try {
            const saved = await api.upload(file.name, await readFileAsBase64(file), form.elements.audience.value);
            handlers.toast(`"${saved.name}" uploaded for ${saved.audience}.`); await handlers.rerender();
        } catch (problem) { fail(problem.message); }
        finally { if (button.isConnected) button.disabled = false; }
    });
    document.querySelectorAll("[data-delete-document]").forEach((button) => button.addEventListener("click", () => {
        handlers.openDialog("Delete this document?", `<p class="subtitle">"${e(button.dataset.documentName)}" will never be used in an answer again. Earlier answers that cite it will be hidden.</p>`,
            `<button type="button" class="button secondary" data-close-dialog>Keep document</button><button type="button" class="button danger" data-confirm-delete-document="${e(button.dataset.deleteDocument)}">Delete document</button>`);
        document.querySelector("[data-confirm-delete-document]").addEventListener("click", async (event) => {
            event.currentTarget.disabled = true;
            try { await api.remove(button.dataset.deleteDocument); handlers.closeDialog(); handlers.toast("Document deleted."); await handlers.rerender(); }
            catch (problem) { const message = document.querySelector("#dialog-error"); message.textContent = problem.message; message.hidden = false; }
        });
    }));
}
