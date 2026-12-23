// Calls /mcp directly, so the messages shown are the ones really exchanged.
const $ = (id) => document.getElementById(id);

const SAMPLES = [
  ["What's unread across every account?", "list_emails", { unread_only: true }],
  ["Find the hosting invoices", "search_emails", { query: "invoice" }],
  ["Did I ever answer Sam about the lease?", "search_emails", { query: "lease renewal" }],
  ["Which mailboxes can you reach?", "list_accounts", {}],
  ["Can a query smuggle in a DELETE?", "search_emails", { query: "lease\r\nA1 DELETE INBOX" }],
];

let nextId = 1;
let running = 0;

/** Make an element. Mail text only ever goes in as text, never as HTML. */
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

async function post(url, body) {
  const reply = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json, text/event-stream" },
    body: body && JSON.stringify(body),
  });
  const data = await reply.json().catch(() => null);
  if (!reply.ok) {
    const why = data?.error?.message ?? data?.error;
    throw new Error(typeof why === "string" ? why : `The server answered ${reply.status}.`);
  }
  return data;
}

const rpc = (method, params) => ({ jsonrpc: "2.0", id: nextId++, method, params });

async function callTool(name, args) {
  const turn = ++running;
  const request = rpc("tools/call", { name, arguments: args });
  $("answer").setAttribute("aria-busy", "true");
  const start = performance.now();
  let response, failure;
  try {
    response = await post("/mcp", request);
  } catch (e) {
    failure = e;
  }
  if (turn !== running) return; // a newer call has taken over
  $("answer").setAttribute("aria-busy", "false");
  $("answer").replaceChildren(failure ? errorBox(failure.message) : answer(name, response));
  $("wire").hidden = false;
  $("request").textContent = JSON.stringify(request, null, 2);
  $("response").textContent = failure ? failure.message : JSON.stringify(response, null, 2);
  $("timing").textContent = `${Math.round(performance.now() - start)} ms`;
}

const errorBox = (text) => el("p", { className: "error", textContent: text });

function answer(tool, response) {
  const result = response.result;
  if (!result) return errorBox(response.error?.message ?? "No result.");
  if (result.isError) return errorBox(result.content.map((c) => c.text).join("\n"));
  // get_email answers in text only.
  const data = result.structuredContent?.result ?? JSON.parse(result.content[0].text);
  if (tool === "list_emails" || tool === "search_emails") return mailList(data);
  if (tool === "get_email" && !data.error) return message(data);
  if (tool === "list_accounts") {
    return simpleList(data.map((a) => `${a.label}, ${a.email}: ${a.status}`));
  }
  if (Array.isArray(data)) return simpleList(data);
  return data.error ? errorBox(data.error) : el("pre", { textContent: JSON.stringify(data, null, 2) });
}

const simpleList = (items) =>
  el("ul", {}, ...items.map((text) => el("li", { textContent: text })));

const day = (iso) =>
  iso ? new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "";

function mailList(rows) {
  if (!rows.length) return el("p", { textContent: "No matching mail." });
  return el("ul", { className: "mail" }, ...rows.map(mailRow));
}

function mailRow(r) {
  if (r.error) {
    const row = el("div", { className: "problem", textContent: `${r.account}: ${r.error}` });
    if (r.account === "old-isp") {
      const why = "This account is down on purpose. The others still answer.";
      row.append(el("span", { className: "snippet", textContent: why }));
    }
    return el("li", {}, row);
  }
  const files = r.attachments?.length ? ` (${r.attachments.map((a) => a.filename).join(", ")})` : "";
  const button = el(
    "button",
    { type: "button", className: r.unread ? "unread" : "" },
    el("span", { className: "where", textContent: `${r.account} ${r.folder}` }),
    el(
      "span",
      { className: "what" },
      el("span", { className: "subject", textContent: r.subject }),
      el("span", { className: "snippet", textContent: `${r.from}${files}: ${r.snippet}` }),
    ),
    el("time", { dateTime: r.date ?? "", textContent: day(r.date) }),
  );
  button.addEventListener("click", () => {
    press(null);
    callTool("get_email", { account: r.account, id: r.id, folder: r.folder });
  });
  return el("li", {}, button);
}

function message(m) {
  const files = m.attachments.map((a) => `${a.filename} (${a.size} bytes)`).join(", ");
  return el(
    "article",
    { className: "message" },
    el("h3", { textContent: m.subject }),
    el("div", { className: "hint", textContent: `From ${m.from} to ${m.to.join(", ")}, ${day(m.date)}` }),
    el("div", {
      className: "hint",
      textContent: m.unread ? "Still unread: opening it here changed nothing." : "Already read.",
    }),
    ...(files ? [el("div", { className: "hint", textContent: `Attached: ${files}` })] : []),
    el("div", { className: "body", textContent: m.body }),
  );
}

function press(button) {
  for (const b of $("samples").children) b.setAttribute("aria-pressed", String(b === button));
}

for (const [label, tool, args] of SAMPLES) {
  const button = el("button", { type: "button", textContent: label });
  button.addEventListener("click", () => {
    press(button);
    callTool(tool, args);
  });
  $("samples").append(button);
}

// The form is built from what the server says about its own tools.
let tools = [];

function showFields() {
  const tool = tools.find((t) => t.name === $("tool").value);
  $("tool-help").textContent = tool.description.split("\n")[0];
  const required = tool.inputSchema.required ?? [];
  $("fields").replaceChildren(
    ...Object.entries(tool.inputSchema.properties ?? {}).map(([name, schema]) => {
      const type = schema.type ?? schema.anyOf?.find((s) => s.type !== "null")?.type;
      const input = el("input", { name, required: required.includes(name) });
      input.dataset.type = type;
      input.type = type === "boolean" ? "checkbox" : type === "integer" ? "number" : "text";
      if (schema.default != null && type !== "boolean") input.value = schema.default;
      return el("label", {}, required.includes(name) ? `${name} (required)` : name, input);
    }),
  );
}

$("tool").addEventListener("change", showFields);
$("form").addEventListener("submit", (event) => {
  event.preventDefault();
  const args = {};
  for (const input of $("fields").querySelectorAll("input")) {
    if (input.dataset.type === "boolean") args[input.name] = input.checked;
    else if (input.value !== "") {
      args[input.name] = input.dataset.type === "integer" ? Number(input.value) : input.value;
    }
  }
  press(null);
  callTool($("tool").value, args);
});

$("run-checks").addEventListener("click", async () => {
  const button = $("run-checks");
  button.disabled = true;
  $("checks-summary").textContent = "Running…";
  try {
    const results = await post("/api/checks");
    const passed = results.filter((r) => r.passed).length;
    $("checks-summary").textContent = `${passed} of ${results.length} passed.`;
    $("checks").replaceChildren(
      ...results.map((r) =>
        el(
          "li",
          {},
          el("span", { className: r.passed ? "pass" : "fail", textContent: r.passed ? "Pass" : "Fail" }),
          el(
            "div",
            {},
            el("strong", { textContent: r.name }),
            el("p", { className: "hint", textContent: r.evidence }),
          ),
        ),
      ),
    );
  } catch (e) {
    $("checks-summary").textContent = e.message;
  }
  button.disabled = false;
});

$("command").textContent = `claude mcp add --transport http imap-demo ${location.origin}/mcp`;

// Start with an answer on the page instead of an empty space.
$("samples").firstElementChild.click();
post("/mcp", rpc("tools/list", {}))
  .then((reply) => {
    tools = reply.result.tools;
    $("tool").append(...tools.map((t) => el("option", { textContent: t.name })));
    showFields();
  })
  .catch(() => ($("custom").hidden = true));
