const state = {
  user: null,
  profile: null,
  cart: null,
  orders: [],
  tokens: [],
  busy: false,
  pollTimer: null,
};

const $ = (id) => document.getElementById(id);

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = { raw: text }; }
  if (!res.ok) {
    const msg = data?.detail?.reason || data?.error?.reason || data?.detail || `HTTP ${res.status}`;
    const err = new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
    err.status = res.status;
    throw err;
  }
  return data;
}

function showView(loggedIn) {
  $("auth-view").classList.toggle("hidden", loggedIn);
  $("app-view").classList.toggle("hidden", !loggedIn);
  if (loggedIn) {
    if (!state.pollTimer) {
      state.pollTimer = setInterval(() => loadOrders(true), 15000);
    }
  } else if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

function switchTab(tab) {
  document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  $("panel-chat").classList.toggle("hidden", tab !== "chat");
  $("panel-orders").classList.toggle("hidden", tab !== "orders");
  $("panel-profile").classList.toggle("hidden", tab !== "profile");
  if (tab === "orders") loadOrders();
  if (tab === "profile") { fillProfileForm(); loadTokens(); }
}

function renderProfileSummary() {
  const p = state.profile || {};
  const pills = [];
  pills.push(`<span class="pill">${escapeHtml(p.city || "Bengaluru")}</span>`);
  pills.push(
    p.diet
      ? `<span class="pill ok">Diet: ${escapeHtml(p.diet)}</span>`
      : `<span class="pill warn">Diet: unset</span>`
  );
  if (p.allergens === null || p.allergens === undefined) {
    pills.push(`<span class="pill warn">Allergies: unset</span>`);
  } else if (p.allergens.length === 0) {
    pills.push(`<span class="pill ok">Allergies: none</span>`);
  } else {
    pills.push(`<span class="pill warn">Allergies: ${escapeHtml(p.allergens.join(", "))}</span>`);
  }
  pills.push(
    p.default_budget != null
      ? `<span class="pill">Budget: ₹${escapeHtml(p.default_budget)}</span>`
      : `<span class="pill warn">Budget: unset</span>`
  );
  $("profile-summary").innerHTML = pills.join("");
}

function fillProfileForm() {
  const p = state.profile || {};
  $("prof-name").value = p.full_name || "";
  $("prof-address").value = p.address || "";
  $("prof-city").value = p.city || "Bengaluru";
  $("prof-diet").value = p.diet || "";
  const noAll = Array.isArray(p.allergens) && p.allergens.length === 0;
  $("prof-no-allergies").checked = noAll;
  $("prof-allergens").value = Array.isArray(p.allergens) ? p.allergens.join(", ") : "";
  $("prof-allergens").disabled = noAll;
  $("prof-budget").value = p.default_budget != null ? p.default_budget : "";
  $("prof-spice").value = p.spice_pref || "";
}

function renderCart() {
  const c = state.cart;
  const el = $("cart-panel");
  if (!c || !c.items || c.items.length === 0) {
    el.innerHTML = `<p class="muted small">Your cart is empty.</p>`;
    return;
  }
  const itemsHtml = c.items
    .map(
      (i) => `
      <div class="cart-item">
        <div>
          <strong>${escapeHtml(i.name)}</strong>
          <div class="muted small">× ${escapeHtml(i.quantity)} · ₹${escapeHtml(i.price)} each</div>
        </div>
        <div>
          <strong>₹${escapeHtml(i.line_total)}</strong>
          <button class="btn ghost tiny" data-remove-dish="${escapeHtml(i.dish_id)}">×</button>
        </div>
      </div>`
    )
    .join("");
  el.innerHTML = `
    <div class="muted small" style="margin-bottom:6px;">
      From <strong>${escapeHtml(c.restaurant?.name || "")}</strong> · ETA ~${escapeHtml(c.eta_minutes)} min
    </div>
    ${itemsHtml}
    <div class="cart-total"><span>Total</span><span>₹${escapeHtml(c.total)}</span></div>
    ${c.requires_high_value_confirmation ? `<p class="small" style="color:var(--warn);margin:6px 0 0;">Above ₹2,000: requires a second confirmation before placing.</p>` : ""}
  `;
  el.querySelectorAll("[data-remove-dish]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        state.cart = await api("/api/cart/items", {
          method: "POST",
          body: JSON.stringify({ dish_id: btn.dataset.removeDish, quantity: 0 }),
        });
        renderCart();
      } catch (err) {
        appendMsg("system", err.message);
      }
    });
  });
}

function renderOrders() {
  const list = state.orders || [];
  const mini = $("mini-orders-panel");
  if (list.length === 0) {
    mini.innerHTML = `<p class="muted small">No orders yet.</p>`;
  } else {
    mini.innerHTML = list.slice(0, 3).map(
      (o) => `
      <div class="cart-item">
        <div>
          <strong>${escapeHtml(o.order_id)}</strong>
          <div class="muted small">${escapeHtml(o.restaurant_name)} · ₹${escapeHtml(o.total)}</div>
        </div>
        <span class="status-badge ${escapeHtml(o.status)}">${escapeHtml(o.status)}</span>
      </div>`
    ).join("");
  }

  const full = $("orders-list");
  if (list.length === 0) {
    full.innerHTML = `<p class="muted">You haven't placed any orders yet.</p>`;
    return;
  }
  full.innerHTML = list.map((o) => `
    <div class="order-card">
      <div class="order-head">
        <div>
          <strong>${escapeHtml(o.order_id)}</strong> — ${escapeHtml(o.restaurant_name)}
          <div class="muted small">Placed: ${escapeHtml(new Date(o.placed_at).toLocaleString())} · ETA ~${escapeHtml(o.eta_minutes)} min</div>
        </div>
        <span class="status-badge ${escapeHtml(o.status)}">${escapeHtml(o.status)}</span>
      </div>
      <div class="small" style="margin:8px 0;">
        ${(o.items || []).map((i) => `${escapeHtml(i.quantity)}× ${escapeHtml(i.name)}`).join(", ")} · <strong>₹${escapeHtml(o.total)}</strong>
      </div>
      ${o.can_cancel ? `<button class="btn danger small" data-cancel-order="${escapeHtml(o.order_id)}">Cancel order</button>` : `<span class="muted small">Cancellation window closed</span>`}
    </div>
  `).join("");
  full.querySelectorAll("[data-cancel-order]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/orders/${btn.dataset.cancelOrder}/cancel`, {
          method: "POST",
          body: JSON.stringify({ reason: "Cancelled from web UI" }),
        });
        await loadOrders();
      } catch (err) {
        alert(err.message);
      }
    });
  });
}

function renderTokens() {
  const el = $("tokens-list");
  if (!state.tokens.length) {
    el.innerHTML = `<p class="muted small">No tokens created yet.</p>`;
    return;
  }
  el.innerHTML = state.tokens.map((t) => `
    <div class="token-row">
      <div>
        <strong>${escapeHtml(t.name)}</strong>
        <div class="muted small">${escapeHtml(t.prefix)}… ${t.revoked ? "(revoked)" : ""}</div>
      </div>
      ${t.revoked ? "" : `<button class="btn ghost tiny" data-revoke="${escapeHtml(t.id)}">Revoke</button>`}
    </div>
  `).join("");
  el.querySelectorAll("[data-revoke]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/tokens/${btn.dataset.revoke}`, { method: "DELETE" });
      await loadTokens();
    });
  });
}

async function loadOrders(silent = false) {
  try {
    const data = await api("/api/orders");
    state.orders = data.orders || [];
    renderOrders();
  } catch (err) {
    if (!silent) appendMsg("system", err.message);
  }
}

async function loadCart() {
  try {
    state.cart = await api("/api/cart");
    renderCart();
  } catch { /* ignore */ }
}

async function loadTokens() {
  try {
    const data = await api("/api/tokens");
    state.tokens = data.tokens || [];
    renderTokens();
  } catch { /* ignore */ }
}

function appendMsg(role, text) {
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.textContent = text;
  $("chat-messages").appendChild(div);
  $("chat-messages").scrollTop = $("chat-messages").scrollHeight;
  return div;
}

function appendToolChip(name, payload, isResult = false) {
  const det = document.createElement("details");
  det.className = "tool-chip";
  det.innerHTML = `<summary>${isResult ? "Result" : "Tool"}: ${escapeHtml(name)}</summary><pre>${escapeHtml(JSON.stringify(payload, null, 2))}</pre>`;
  $("chat-messages").appendChild(det);
  $("chat-messages").scrollTop = $("chat-messages").scrollHeight;
}

function appendPreviewCard(stage, preview) {
  const isHigh = stage === "high_value_confirmation_required";
  const card = document.createElement("div");
  card.className = `preview-card${isHigh ? " high-value" : ""}`;
  const items = (preview.items || [])
    .map((i) => `<li>${escapeHtml(i.quantity)}× ${escapeHtml(i.name)} — ₹${escapeHtml(i.line_total)}</li>`)
    .join("");
  const checks = (preview.constraints_applied || []).map((c) => `✓ ${escapeHtml(c)}`).join(" &nbsp;·&nbsp; ");
  card.innerHTML = `
    <h4>${isHigh ? "Second Confirmation Required (High Value > ₹2,000)" : "Order Preview — Confirm to Place"}</h4>
    <div class="small"><strong>${escapeHtml(preview.restaurant?.name || "")}</strong> · ETA ~${escapeHtml(preview.eta_minutes)} min</div>
    <ul class="preview-items">${items}</ul>
    <div><strong>Total: ₹${escapeHtml(preview.total)}</strong></div>
    <div class="preview-checklist">${checks}</div>
    <div style="display:flex;gap:8px;margin-top:8px;">
      <button class="btn primary small" data-action="confirm">${isHigh ? `Approve high-value order (₹${escapeHtml(preview.total)})` : "Confirm Order"}</button>
      <button class="btn ghost small" data-action="cancel">Not now</button>
    </div>
  `;
  const confirmBtn = card.querySelector('[data-action="confirm"]');
  const cancelBtn = card.querySelector('[data-action="cancel"]');
  confirmBtn.addEventListener("click", async () => {
    confirmBtn.disabled = true;
    try {
      const res = await api("/api/chat/confirm", {
        method: "POST",
        body: JSON.stringify({ acknowledge_high_value: isHigh }),
      });
      if (!res.ok) {
        appendMsg("system", res.error?.reason || "Confirmation failed.");
        return;
      }
      if (res.stage === "final_confirmation_required") {
        appendPreviewCard("final_confirmation_required", res.preview);
      } else if (res.data) {
        appendMsg("assistant", `Order ${res.data.order_id} placed! Total ₹${res.data.total}, ETA ~${res.data.eta_minutes} min.`);
        await Promise.all([loadCart(), loadOrders()]);
      }
    } catch (err) {
      appendMsg("system", err.message);
    }
  });
  cancelBtn.addEventListener("click", () => {
    confirmBtn.disabled = true;
    cancelBtn.disabled = true;
    appendMsg("system", "Order not placed. Tell me what you'd like to change.");
  });
  $("chat-messages").appendChild(card);
  $("chat-messages").scrollTop = $("chat-messages").scrollHeight;
}

async function sendChat(message) {
  if (state.busy || !message.trim()) return;
  state.busy = true;
  $("chat-send").disabled = true;
  appendMsg("user", message);
  const assistantEl = appendMsg("assistant", "");
  let hasText = false;

  try {
    const res = await fetch("/api/chat/stream", {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message }),
    });
    if (!res.ok || !res.body) {
      throw new Error(`Chat failed (HTTP ${res.status})`);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() || "";

      for (const block of blocks) {
        const lines = block.split("\n");
        let event = "message";
        let dataRaw = "";
        for (const line of lines) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          else if (line.startsWith("data:")) dataRaw += line.slice(5).trim();
        }
        if (!dataRaw) continue;
        let payload;
        try { payload = JSON.parse(dataRaw); } catch { continue; }

        if (event === "token") {
          hasText = true;
          assistantEl.textContent += payload.text || "";
          $("chat-messages").scrollTop = $("chat-messages").scrollHeight;
        } else if (event === "tool_call") {
          appendToolChip(payload.name, payload.arguments, false);
        } else if (event === "tool_result") {
          appendToolChip(payload.name, payload.result, true);
        } else if (event === "preview") {
          appendPreviewCard(payload.stage, payload.preview);
        } else if (event === "order_placed") {
          await loadOrders();
        } else if (event === "error") {
          appendMsg("system", payload.message || "Error");
        } else if (event === "done" && payload.cart) {
          state.cart = payload.cart;
          renderCart();
        }
      }
    }
    if (!hasText) assistantEl.remove();
  } catch (err) {
    if (!hasText) assistantEl.remove();
    appendMsg("system", err.message);
  } finally {
    state.busy = false;
    $("chat-send").disabled = false;
  }
}

async function bootstrap() {
  try {
    const me = await api("/api/auth/me");
    state.user = me.user;
    state.profile = me.profile;
    $("user-email").textContent = state.user.email;
    renderProfileSummary();
    showView(true);
    await Promise.all([loadCart(), loadOrders()]);
    if ($("chat-messages").children.length === 0) {
      appendMsg("assistant", "Hi! I'm Twiggy Genie. Tell me what you feel like eating (plus your diet, allergies, and budget if not saved in your profile).");
    }
  } catch {
    showView(false);
  }
}

// Event wiring
$("tab-login").addEventListener("click", () => {
  $("tab-login").classList.add("active");
  $("tab-signup").classList.remove("active");
  $("login-form").classList.remove("hidden");
  $("signup-form").classList.add("hidden");
  $("auth-error").classList.add("hidden");
});
$("tab-signup").addEventListener("click", () => {
  $("tab-signup").classList.add("active");
  $("tab-login").classList.remove("active");
  $("signup-form").classList.remove("hidden");
  $("login-form").classList.add("hidden");
  $("auth-error").classList.add("hidden");
});

$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("auth-error").classList.add("hidden");
  const fd = new FormData(e.target);
  try {
    await api("/api/auth/login", { method: "POST", body: JSON.stringify(Object.fromEntries(fd)) });
    await bootstrap();
  } catch (err) {
    $("auth-error").textContent = err.message;
    $("auth-error").classList.remove("hidden");
  }
});

$("signup-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("auth-error").classList.add("hidden");
  const fd = new FormData(e.target);
  const body = Object.fromEntries(fd);
  if (!body.diet) delete body.diet;
  try {
    await api("/api/auth/signup", { method: "POST", body: JSON.stringify(body) });
    await bootstrap();
  } catch (err) {
    $("auth-error").textContent = err.message;
    $("auth-error").classList.remove("hidden");
  }
});

$("logout-btn").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST" });
  state.user = null;
  state.profile = null;
  $("chat-messages").innerHTML = "";
  showView(false);
});

document.querySelectorAll(".nav-btn").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));
document.querySelectorAll("[data-goto]").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.goto)));

$("chat-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const input = $("chat-input");
  const text = input.value;
  input.value = "";
  sendChat(text);
});

$("reset-chat-btn").addEventListener("click", async () => {
  await api("/api/chat/reset", { method: "POST" });
  $("chat-messages").innerHTML = "";
  appendMsg("assistant", "Started a fresh chat. What would you like to order?");
});

$("clear-cart-btn").addEventListener("click", async () => {
  state.cart = await api("/api/cart", { method: "DELETE" });
  renderCart();
});

$("refresh-orders-btn").addEventListener("click", () => loadOrders());
$("orders-reload-btn").addEventListener("click", () => loadOrders());

$("prof-no-allergies").addEventListener("change", (e) => {
  $("prof-allergens").disabled = e.target.checked;
  if (e.target.checked) $("prof-allergens").value = "";
});

$("profile-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("profile-msg").classList.add("hidden");
  const noAll = $("prof-no-allergies").checked;
  const rawAll = $("prof-allergens").value.trim();
  let allergens = null;
  if (noAll) allergens = [];
  else if (rawAll) allergens = rawAll.split(",").map((s) => s.trim()).filter(Boolean);

  const budgetRaw = $("prof-budget").value.trim();
  const payload = {
    full_name: $("prof-name").value.trim(),
    address: $("prof-address").value.trim(),
    city: $("prof-city").value,
    diet: $("prof-diet").value || null,
    allergens,
    default_budget: budgetRaw ? Number(budgetRaw) : null,
    spice_pref: $("prof-spice").value.trim() || null,
  };
  try {
    state.profile = await api("/api/profile", { method: "PUT", body: JSON.stringify(payload) });
    renderProfileSummary();
    $("profile-msg").textContent = "Profile saved!";
    $("profile-msg").classList.remove("hidden");
  } catch (err) {
    alert(err.message);
  }
});

$("token-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = $("token-name").value.trim() || "mcp-client";
  try {
    const res = await api("/api/tokens", { method: "POST", body: JSON.stringify({ name }) });
    $("token-name").value = "";
    $("new-token-box").textContent = `Copy now (shown once): ${res.token}`;
    $("new-token-box").classList.remove("hidden");
    await loadTokens();
  } catch (err) {
    alert(err.message);
  }
});

bootstrap();
