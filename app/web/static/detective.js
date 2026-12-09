import { comparisonMap, initPicker } from "./maps.js";

const byId = (id) => document.getElementById(id);
const param = (name) => new URLSearchParams(window.location.search).get(name);
const segment = (value) => encodeURIComponent(value);
const localDate = (value) => new Date(value).toLocaleString();
const tokenKey = "detective-browser-token";
const photoLimitMessage = () =>
  "Photo must be " + (document.getElementById("report-form")?.dataset.imageLimit ?? "5 MB") + " or smaller";

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function link(text, href, className) {
  const node = element("a", text, className);
  node.href = href;
  return node;
}

function authHeaders() {
  const token = sessionStorage.getItem(tokenKey);
  return token ? { Authorization: "Bearer " + token } : {};
}

function showSession() {
  const signedIn = Boolean(sessionStorage.getItem(tokenKey));
  byId("account-status").textContent = signedIn
    ? "This tab holds the key to your reports. Keep it open until pickup."
    : "A browser session starts with your first report.";
  byId("end-session").hidden = !signedIn;
}

byId("end-session").addEventListener("click", () => {
  sessionStorage.removeItem(tokenKey);
  window.location.assign("/");
});
showSession();

/** Apply credentials only to requests to this application's API. */
async function api(path, { method = "GET", form, json } = {}) {
  const headers = authHeaders();
  if (json !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    method, headers, body: form ?? (json === undefined ? undefined : JSON.stringify(json)),
    cache: "no-store",
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    let message = response.status === 413 ? photoLimitMessage() + "." : "Try again in a moment.";
    if (typeof body?.detail === "string" && response.status !== 413) message = body.detail;
    if (response.status === 401 && headers.Authorization) {
      message = "This session is unavailable. Refresh once. If it still fails, use End browser session at the bottom of the page and create a new report.";
    }
    const error = new Error(message);
    error.status = response.status;
    error.details = Array.isArray(body?.detail) ? body.detail : [];
    throw error;
  }
  return body;
}

function clearErrors(form) {
  byId("form-errors").replaceChildren();
  form.querySelectorAll("[aria-invalid]").forEach((field) => field.removeAttribute("aria-invalid"));
}

/** Keep the live error region mounted and point each error back to its field. */
function showErrors(fallback, errors = []) {
  const container = byId("form-errors");
  container.replaceChildren(element("p", errors.length ? "Correct the following fields." : fallback));
  if (!errors.length) return;
  const list = element("ul");
  let first;
  for (const [field, message] of errors) {
    const item = element("li");
    if (field) {
      field.setAttribute("aria-invalid", "true");
      const label = field.labels?.[0]?.textContent ?? "Field";
      item.append(link(label + " — " + message, "#" + field.id));
      first ??= field;
    } else {
      item.textContent = message;
    }
    list.append(item);
  }
  container.append(list);
  first?.focus();
}

function formIssues(form) {
  return [...form.querySelectorAll("input, textarea, select")]
    .filter((field) => !field.validity.valid || (field.required && !field.value.trim()))
    .map((field) => [field, field.validationMessage || "Enter a value."]);
}

function submitError(error, form) {
  const errors = (error.details ?? []).map(({ loc, msg }) => {
    const field = loc[1] === "answers" ? byId("answer-" + loc[2]) : form.elements.namedItem(loc[1]);
    return [field, msg];
  });
  showErrors(error.message, errors);
}

function reportPage() {
  const form = byId("report-form");
  const result = byId("report-result");
  const kind = document.body.dataset.kind;
  void initPicker(byId("picker-map"), byId("latitude"), byId("longitude"), byId("map-status"));
  const photo = byId("image");
  const photoStatus = byId("image-status");
  const photoTooLarge = () => (photo.files[0]?.size ?? 0) > Number(form.dataset.maxImageBytes);
  photo.addEventListener("change", () => {
    if (photoTooLarge()) {
      photo.setAttribute("aria-invalid", "true");
      photoStatus.textContent = photoLimitMessage() + ". Choose a smaller photo.";
    } else {
      photo.removeAttribute("aria-invalid");
      photoStatus.textContent = "";
    }
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearErrors(form);
    result.replaceChildren();
    const issues = formIssues(form);
    const occurredAt = byId("occurred_at");
    if (new Date(occurredAt.value).getTime() > Date.now()) {
      issues.push([occurredAt, "Choose a date and time in the past."]);
    }
    if (photoTooLarge()) {
      photoStatus.textContent = photoLimitMessage() + ". Choose a smaller photo.";
      issues.push([photo, photoLimitMessage() + "."]);
    }
    if (issues.length) return showErrors("", issues);
    const data = new FormData(form);
    for (const field of ["latitude", "longitude"]) {
      if (data.get(field) === "") data.delete(field);
    }
    data.set("occurred_at", new Date(data.get("occurred_at")).toISOString());
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    result.textContent = "Submitting your report…";
    try {
      const response = await api("/" + kind, { method: "POST", form: data });
      if (response.identity) sessionStorage.setItem(tokenKey, response.identity.token);
      showSession();
      form.reset();
      photoStatus.textContent = "";
      byId("latitude").dispatchEvent(new Event("input"));
      result.textContent = data.has("latitude") && data.has("longitude")
        ? "Report saved. Matching runs in the background."
        : "Report saved. Automatic distance matching needs a map pin or coordinates.";
      result.append(link(kind === "lost" ? "View my matches" : "Check pickup notifications",
        kind === "lost" ? "/my-matches" : "/pickup"));
    } catch (error) {
      result.replaceChildren();
      submitError(error, form);
    } finally {
      button.disabled = false;
    }
  });
}

async function fillInbox(pickupOnly = false) {
  const target = byId("inbox");
  if (!sessionStorage.getItem(tokenKey)) {
    target.textContent = "Submit a report in this browser tab to get notifications.";
    return;
  }
  try {
    let notices = await api("/notifications");
    if (pickupOnly) notices = notices.filter((notice) => notice.event !== "match_found");
    if (!notices.length) {
      target.textContent = "No notifications yet.";
      return;
    }
    const list = element("ul", undefined, "inbox");
    for (const notice of notices) {
      const row = element("li");
      const targetPath = {
        match_found: "/claim?match=",
        verification_passed: "/pickup?match=",
        handover_scheduled: "/pickup?id=",
        item_returned: "/pickup?id=",
      }[notice.event];
      if (targetPath) row.append(link(notice.message, targetPath + segment(notice.reference_id)));
      else row.textContent = notice.message;
      list.append(row);
    }
    target.replaceChildren(list);
  } catch (error) {
    target.textContent = error.message;
  }
}

function renderMatch(match, compare) {
  const card = element("article", undefined, "panel match-card");
  const image = element("img");
  image.alt = "Privacy-filtered found item photo. A placeholder appears when withheld.";
  image.src = "/found/" + segment(match.found_item_id) + "/image";
  image.loading = "lazy";
  const info = element("div");
  info.append(element("h3", "Match score " + Math.round(match.score * 100) + "%"));
  info.append(element("p", match.explanation));
  if (match.breakdown) {
    const metrics = element("ul", undefined, "metrics");
    for (const [label, key] of [["Visual and text", "similarity"], ["Time", "time"], ["Distance", "distance"]]) {
      metrics.append(element("li", label + " " + Math.round(match.breakdown[key] * 100) + "%"));
    }
    info.append(metrics);
  }
  const actions = element("div", undefined, "actions");
  const button = element("button", "Compare locations", "secondary");
  button.type = "button";
  button.addEventListener("click", () => { void compare(match.lost_position, match.found_position); });
  actions.append(link("Verify ownership", "/claim?match=" + segment(match.id), "button"), button);
  info.append(actions);
  card.append(image, info);
  return card;
}

async function matchPage() {
  const status = byId("match-status");
  const list = byId("match-list");
  const selector = byId("report-id");
  const refresh = byId("refresh-matches");
  const map = byId("comparison-map");
  const mapStatus = byId("comparison-status");
  const compare = comparisonMap(map, mapStatus);
  void fillInbox();
  if (!sessionStorage.getItem(tokenKey)) {
    status.textContent = "Submit a lost report from this tab to see your matches.";
    return;
  }

  async function loadMatches() {
    refresh.disabled = true;
    selector.disabled = true;
    list.replaceChildren();
    mapStatus.textContent = "";
    map.hidden = true;
    status.textContent = "Loading matches…";
    try {
      const matches = await api("/lost/" + segment(selector.value) + "/matches");
      list.replaceChildren(...matches.map((match) => renderMatch(match, async (...positions) => {
        await compare(...positions);
        if (map.childElementCount) map.hidden = false;
      })));
      status.textContent = matches.length
        ? matches.length + (matches.length === 1 ? " possible match" : " possible matches")
        : "No matches for this report yet.";
    } catch (error) {
      status.textContent = error.message;
    } finally {
      refresh.disabled = false;
      selector.disabled = false;
    }
  }

  try {
    const reports = (await api("/my/reports")).filter((report) => report.kind === "lost");
    if (!reports.length) {
      status.textContent = "No lost reports in this browser session.";
      return;
    }
    for (const report of reports) {
      const option = element("option", report.location + " · " + localDate(report.occurred_at));
      option.value = report.id;
      selector.append(option);
    }
    selector.addEventListener("change", loadMatches);
    refresh.addEventListener("click", () => { void loadMatches(); void fillInbox(); });
    await loadMatches();
  } catch (error) {
    status.textContent = error.message;
  }
}

async function claimPage() {
  const id = param("match");
  const status = byId("claim-status");
  const form = byId("claim-form");
  if (!id) {
    status.textContent = "Choose a candidate in My Matches to begin.";
    return;
  }
  const path = "/matches/" + segment(id) + "/verify/";
  status.textContent = "Preparing ownership questions…";
  try {
    const { questions } = await api(path + "start", { method: "POST" });
    byId("questions").replaceChildren(...questions.map((question, index) => {
      const wrapper = element("div");
      const textarea = element("textarea");
      textarea.id = "answer-" + index;
      textarea.name = "answers";
      textarea.required = true;
      textarea.maxLength = 500;
      textarea.rows = 3;
      const label = element("label", question);
      label.htmlFor = textarea.id;
      wrapper.append(label, textarea);
      return wrapper;
    }));
    status.replaceChildren();
    form.hidden = false;
  } catch (error) {
    status.replaceChildren();
    showErrors(error.message);
    return;
  }
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearErrors(form);
    status.replaceChildren();
    const issues = formIssues(form);
    if (issues.length) return showErrors("", issues);
    const button = form.querySelector("button");
    button.disabled = true;
    status.textContent = "Checking your answers…";
    try {
      const answers = new FormData(form).getAll("answers");
      const result = await api(path + "answer", { method: "POST", json: { answers } });
      status.textContent = result.message;
      form.reset();
      if (result.passed) {
        form.hidden = true;
        const next = link("View pickup details", "/pickup?match=" + segment(id));
        status.append(" ", next);
        next.focus();
      }
    } catch (error) {
      status.replaceChildren();
      submitError(error, form);
    } finally {
      button.disabled = false;
    }
  });
}

async function pickupPage() {
  const id = param("id");
  const match = param("match");
  const status = byId("pickup-status");
  const details = byId("pickup-details");
  const owner = byId("owner-actions");
  const finder = byId("finder-actions");
  const issue = byId("issue-code");
  void fillInbox(true);
  if (!id && !match) {
    status.textContent = "Choose a pickup from your notifications.";
    return;
  }
  let pickup;
  try {
    pickup = await api(id ? "/handover/" + segment(id) : "/matches/" + segment(match) + "/handover");
  } catch (error) {
    showErrors(error.message);
    return;
  }
  const path = "/handover/" + segment(pickup.id);
  const calendar = new URL(pickup.calendar_url);
  const time = localDate(pickup.starts_at) + " to " + localDate(pickup.ends_at);
  details.append(element("p", pickup.pickup_point), element("p", time));
  if (calendar.origin === "https://calendar.google.com") {
    details.append(link("Add pickup to Google Calendar", calendar.href));
  }
  if (pickup.resolved_at) {
    status.textContent = "Item returned " + localDate(pickup.resolved_at) + ".";
    return;
  }
  owner.hidden = pickup.role !== "owner";
  finder.hidden = pickup.role !== "finder";
  issue.addEventListener("click", async () => {
    clearErrors(finder);
    issue.disabled = true;
    try {
      const receipt = await api(path + "/code", { method: "POST" });
      status.replaceChildren(
        element("p", "Show this code to the finder at pickup."),
        element("p", receipt.code, "pickup-code"),
        element("p", "Expires " + localDate(receipt.expires_at) + ". A new code replaces this one."),
      );
    } catch (error) {
      status.replaceChildren();
      showErrors(error.message);
    } finally {
      issue.disabled = false;
    }
  });
  finder.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearErrors(finder);
    const issues = formIssues(finder);
    if (issues.length) return showErrors("", issues);
    const button = finder.querySelector("button");
    button.disabled = true;
    try {
      await api(path + "/confirm", { method: "POST", json: { code: byId("code").value } });
      finder.reset();
      finder.hidden = true;
      status.textContent = "Item return confirmed.";
      void fillInbox(true);
    } catch (error) {
      submitError(error, finder);
    } finally {
      button.disabled = false;
    }
  });
}

function activityPage() {
  const button = byId("refresh-activity");
  const status = byId("activity-status");
  async function refresh() {
    button.disabled = true;
    status.textContent = "Loading activity…";
    try {
      const runs = await api("/activity");
      byId("activity-list").replaceChildren(...runs.map((run) => {
        const row = element("tr");
        for (const cell of [localDate(run.timestamp), run.agent, run.status, run.output_summary, run.duration_ms + " ms"]) {
          row.append(element("td", cell));
        }
        return row;
      }));
      status.textContent = runs.length ? runs.length + " recent steps shown." : "No activity yet.";
    } catch (error) {
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  }
  button.addEventListener("click", refresh);
  void refresh();
}

const pages = {
  report: reportPage, matches: matchPage, claim: claimPage, pickup: pickupPage, activity: activityPage,
};
void pages[document.body.dataset.page]?.();
