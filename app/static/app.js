(() => {
  "use strict";

  const tokenKey = "twiggy_access_token";
  const orderKey = "twiggy_active_order";
  const chatKey = "twiggy_chat_id";
  const statuses = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
  const elements = Object.fromEntries(
    [
      "auth-view", "auth-form", "auth-title", "auth-caption", "auth-email",
      "auth-password", "auth-submit", "auth-error", "auth-switch-caption",
      "auth-switch", "signout-button", "app-view", "chat-form", "chat-input",
      "chat-send", "chat-messages", "preview-card", "cart-count", "cart-content",
      "cart-total", "cart-warning", "preview-button", "profile-panel",
      "profile-form", "profile-address", "profile-city", "profile-diet",
      "profile-allergens", "profile-budget", "profile-lat", "profile-lng",
      "locate-button", "profile-save", "profile-message", "order-panel",
      "order-content", "toast"
    ].map((id) => [id, document.getElementById(id)])
  );

  let authMode = "login";
  let activeOrder = sessionStorage.getItem(orderKey);
  let chatId = sessionStorage.getItem(chatKey);
  let busy = false;
  let profileReady = false;
  let toastTimer;

  function currentToken() {
    return sessionStorage.getItem(tokenKey);
  }

  function setHidden(element, hidden) {
    element.classList.toggle("hidden", hidden);
  }

  function showToast(message) {
    elements.toast.textContent = message;
    setHidden(elements.toast, false);
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => setHidden(elements.toast, true), 4200);
  }

  async function api(path, options = {}) {
    const headers = new Headers(options.headers || {});
    if (currentToken()) headers.set("Authorization", `Bearer ${currentToken()}`);
    if (options.body && !(options.body instanceof FormData)) {
      headers.set("Content-Type", "application/json");
    }
    const response = await fetch(path, { ...options, headers });
    const contentType = response.headers.get("content-type") || "";
    const body = contentType.includes("application/json")
      ? await response.json()
      : await response.text();
    if (!response.ok) {
      const detail = body && typeof body === "object" ? body.detail : body;
      throw new Error(typeof detail === "string" ? detail : `Request failed (${response.status}).`);
    }
    return body;
  }

  function setBusy(value) {
    busy = value;
    elements["chat-send"].disabled = value;
    elements["chat-input"].disabled = value;
    elements["preview-button"].disabled = value || !hasCartItems;
    elements["profile-save"].disabled = value;
    elements["auth-submit"].disabled = value;
  }

  let hasCartItems = false;

  function setAuthMode(mode) {
    authMode = mode;
    const signingUp = mode === "signup";
    elements["auth-title"].textContent = signingUp ? "Create your account" : "Sign in to Genie";
    elements["auth-caption"].textContent = signingUp
      ? "A little setup, then dinner gets easier."
      : "Pick up right where your appetite left off.";
    elements["auth-submit"].textContent = signingUp ? "Create account" : "Sign in";
    elements["auth-switch-caption"].textContent = signingUp ? "Already have an account?" : "New to Twiggy?";
    elements["auth-switch"].textContent = signingUp ? "Sign in" : "Create an account";
    elements["auth-password"].autocomplete = signingUp ? "new-password" : "current-password";
    elements["auth-error"].textContent = "";
  }

  function displayAuthenticated() {
    setHidden(elements["auth-view"], true);
    setHidden(elements["app-view"], false);
    setHidden(elements["signout-button"], false);
    refreshProfile().then((ready) => {
      profileReady = ready;
      if (ready) refreshCart();
    });
    refreshActiveOrder();
  }

  function displaySignedOut() {
    sessionStorage.removeItem(tokenKey);
    sessionStorage.removeItem(orderKey);
    sessionStorage.removeItem(chatKey);
    activeOrder = null;
    chatId = null;
    profileReady = false;
    hasCartItems = false;
    setHidden(elements["auth-view"], false);
    setHidden(elements["app-view"], true);
    setHidden(elements["signout-button"], true);
    setHidden(elements["order-panel"], true);
    setAuthMode("login");
  }

  async function submitAuth(event) {
    event.preventDefault();
    elements["auth-error"].textContent = "";
    const payload = {
      email: elements["auth-email"].value.trim(),
      password: elements["auth-password"].value
    };
    setBusy(true);
    try {
      const result = await api(`/api/auth/${authMode}`, {
        method: "POST",
        body: JSON.stringify(payload)
      });
      sessionStorage.setItem(tokenKey, result.token);
      elements["auth-password"].value = "";
      displayAuthenticated();
    } catch (error) {
      elements["auth-error"].textContent = error.message;
    } finally {
      setBusy(false);
    }
  }

  async function refreshProfile() {
    try {
      const profile = await api("/api/profile");
      elements["profile-address"].value = profile.address || "";
      elements["profile-city"].value = profile.city || "";
      elements["profile-diet"].value = profile.diet || "veg";
      elements["profile-allergens"].value = (profile.allergens || []).join(", ");
      elements["profile-budget"].value = profile.budget ?? "";
      elements["profile-lat"].value = profile.lat ?? "";
      elements["profile-lng"].value = profile.lng ?? "";
      elements["profile-message"].textContent = "";
      const ready = Boolean(
        profile.address && profile.city && profile.diet &&
        profile.lat !== null && profile.lat !== undefined &&
        profile.lng !== null && profile.lng !== undefined
      );
      if (!ready) {
        elements["profile-panel"].open = true;
        showToast("Add your delivery address and location to finish setting up your profile.");
      }
      return ready;
    } catch (error) {
      showToast(`Could not load your profile: ${error.message}`);
      return false;
    }
  }

  function normalizeAllergens(value) {
    return value.split(",").map((item) => item.trim()).filter(Boolean);
  }

  async function saveProfile(event) {
    event.preventDefault();
    const budgetText = elements["profile-budget"].value.trim();
    const payload = {
      address: elements["profile-address"].value.trim(),
      city: elements["profile-city"].value.trim(),
      diet: elements["profile-diet"].value,
      allergens: normalizeAllergens(elements["profile-allergens"].value),
      budget: budgetText === "" ? null : Number(budgetText),
      lat: Number(elements["profile-lat"].value),
      lng: Number(elements["profile-lng"].value)
    };
    elements["profile-message"].textContent = "";
    elements["profile-message"].className = "form-message";
    setBusy(true);
    try {
      const profile = await api("/api/profile", {
        method: "PUT",
        body: JSON.stringify(payload)
      });
      elements["profile-city"].value = profile.city || "";
      elements["profile-message"].textContent = "Preferences saved. Genie will use these for your next search.";
      elements["profile-message"].classList.add("success-message");
      profileReady = true;
      await refreshCart();
    } catch (error) {
      elements["profile-message"].textContent = error.message;
      elements["profile-message"].classList.add("error-message");
    } finally {
      setBusy(false);
    }
  }

  function useCurrentLocation() {
    if (!navigator.geolocation) {
      showToast("Location access is not available in this browser. Enter your coordinates instead.");
      return;
    }
    elements["locate-button"].disabled = true;
    navigator.geolocation.getCurrentPosition(
      (position) => {
        elements["profile-lat"].value = position.coords.latitude.toFixed(6);
        elements["profile-lng"].value = position.coords.longitude.toFixed(6);
        elements["locate-button"].disabled = false;
        showToast("Location added. Save your profile to use it for delivery estimates.");
      },
      (error) => {
        elements["locate-button"].disabled = false;
        const message = error.code === error.PERMISSION_DENIED
          ? "Location permission was not granted. You can enter coordinates manually."
          : "Could not get your location. Try again or enter coordinates manually.";
        showToast(message);
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 }
    );
  }

  function addBubble(role, text = "") {
    const row = document.createElement("div");
    row.className = `chat-row ${role === "user" ? "user-row" : "genie-row"}`;
    const bubble = document.createElement("div");
    bubble.className = `message-bubble ${role === "user" ? "user-bubble" : "genie-bubble"}`;
    const paragraph = document.createElement("p");
    paragraph.textContent = text;
    bubble.append(paragraph);
    if (role !== "user") {
      const trace = document.createElement("div");
      trace.className = "tool-trace hidden";
      bubble.append(trace);
    }
    const time = document.createElement("span");
    time.className = "message-time";
    time.textContent = role === "user" ? "You" : "Genie";
    bubble.append(time);
    row.append(bubble);
    elements["chat-messages"].append(row);
    elements["chat-messages"].scrollTop = elements["chat-messages"].scrollHeight;
    return { row, bubble, paragraph, trace: bubble.querySelector(".tool-trace") };
  }

  function addToolTrace(target, name, args) {
    if (!target || !target.trace) return;
    target.trace.classList.remove("hidden");
    if (!target.trace.querySelector(".tool-trace-title")) {
      const title = document.createElement("span");
      title.className = "tool-trace-title";
      title.textContent = "Genie is checking";
      target.trace.append(title);
    }
    const item = document.createElement("div");
    item.className = "tool-entry";
    const label = document.createElement("span");
    label.textContent = name.replaceAll("_", " ");
    item.append(label);
    if (args && Object.keys(args).length) {
      const details = document.createElement("span");
      details.className = "tool-detail";
      const safeArgs = { ...args };
      delete safeArgs.confirmation_id;
      details.textContent = JSON.stringify(safeArgs);
      item.append(details);
    }
    target.trace.append(item);
    elements["chat-messages"].scrollTop = elements["chat-messages"].scrollHeight;
  }

  function renderPreview(preview) {
    const card = elements["preview-card"];
    card.replaceChildren();
    const heading = document.createElement("h3");
    heading.textContent = "Your order, your call";
    card.append(heading);
    const restaurant = document.createElement("p");
    restaurant.textContent = preview.restaurant_name
      ? `From ${preview.restaurant_name}`
      : "Here’s what’s in your order";
    card.append(restaurant);
    const list = document.createElement("ul");
    list.className = "preview-items";
    (preview.items || []).forEach((item) => {
      const row = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = `${item.quantity} × ${item.name}`;
      const price = document.createElement("span");
      price.textContent = `₹${item.line_total}`;
      row.append(name, price);
      list.append(row);
    });
    card.append(list);
    const address = document.createElement("p");
    address.textContent = `Deliver to: ${preview.address}`;
    card.append(address);
    const eta = document.createElement("p");
    eta.textContent = `Estimated delivery: ${preview.eta_minutes} min`;
    card.append(eta);
    const total = document.createElement("div");
    total.className = "preview-total";
    const totalLabel = document.createElement("span");
    totalLabel.textContent = "Item total";
    const totalPrice = document.createElement("span");
    totalPrice.textContent = `₹${preview.total}`;
    total.append(totalLabel, totalPrice);
    card.append(total);
    const actions = document.createElement("div");
    actions.className = "preview-actions";
    const yes = document.createElement("button");
    yes.className = "button button-primary";
    yes.type = "button";
    yes.textContent = "Yes, continue";
    yes.addEventListener("click", () => sendChatMessage("yes"));
    const no = document.createElement("button");
    no.className = "button button-outline";
    no.type = "button";
    no.textContent = "No, not now";
    no.addEventListener("click", () => sendChatMessage("no"));
    actions.append(yes, no);
    card.append(actions);
    if (preview.requires_extra_confirmation) {
      const note = document.createElement("p");
      note.className = "preview-disclaimer";
      note.textContent = "Over ₹2,000: Genie will ask for a separate second yes before placing.";
      card.append(note);
    }
    setHidden(card, false);
    card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function renderSecondApproval(message) {
    const card = elements["preview-card"];
    card.replaceChildren();
    const heading = document.createElement("h3");
    heading.textContent = "One more yes needed";
    const explanation = document.createElement("p");
    explanation.textContent = message || "This order is over ₹2,000. Give a separate yes to place it.";
    const actions = document.createElement("div");
    actions.className = "preview-actions";
    const yes = document.createElement("button");
    yes.className = "button button-primary";
    yes.type = "button";
    yes.textContent = "Yes, approve order";
    yes.addEventListener("click", () => sendChatMessage("yes"));
    const no = document.createElement("button");
    no.className = "button button-outline";
    no.type = "button";
    no.textContent = "No, stop";
    no.addEventListener("click", () => sendChatMessage("no"));
    actions.append(yes, no);
    card.append(heading, explanation, actions);
    setHidden(card, false);
    card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function clearPreview() {
    elements["preview-card"].replaceChildren();
    setHidden(elements["preview-card"], true);
  }

  function handleChatEvent(type, data, target) {
    if (type === "chat" && data.chat_id) {
      chatId = data.chat_id;
      sessionStorage.setItem(chatKey, chatId);
    } else if (type === "message" && typeof data.content === "string") {
      target.paragraph.textContent += data.content;
      elements["chat-messages"].scrollTop = elements["chat-messages"].scrollHeight;
    } else if (type === "tool_call") {
      addToolTrace(target, data.name || "tool", data.arguments || {});
    } else if (type === "preview") {
      renderPreview(data);
    } else if (type === "approval_required") {
      renderSecondApproval(data.message);
    } else if (type === "order_placed" && data.order) {
      activeOrder = data.order.order_id;
      sessionStorage.setItem(orderKey, activeOrder);
      clearPreview();
      renderOrder(data.order);
      refreshCart();
    } else if (type === "error") {
      showToast(data.message || "Genie could not complete that request.");
    }
  }

  async function sendChatMessage(message) {
    const cleanMessage = message.trim();
    if (!cleanMessage || busy) return;
    clearPreview();
    addBubble("user", cleanMessage);
    const assistant = addBubble("assistant");
    elements["chat-input"].value = "";
    setBusy(true);
    try {
      const response = await fetch("/api/chat/stream", {
        method: "POST",
        headers: {
          "Authorization": `Bearer ${currentToken()}`,
          "Content-Type": "application/json",
          "Accept": "text/event-stream"
        },
        body: JSON.stringify({ message: cleanMessage, chat_id: chatId })
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body.detail || `Chat request failed (${response.status}).`);
      }
      if (!response.body) throw new Error("This browser cannot stream Genie responses.");
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finished = false;
      while (!finished) {
        const chunk = await reader.read();
        buffer += decoder.decode(chunk.value || new Uint8Array(), { stream: !chunk.done });
        const frames = buffer.replace(/\r\n/g, "\n").split("\n\n");
        buffer = frames.pop() || "";
        for (const frame of frames) {
          const lines = frame.split("\n");
          const type = lines.find((line) => line.startsWith("event:"))?.slice(6).trim() || "message";
          const dataText = lines.filter((line) => line.startsWith("data:"))
            .map((line) => line.slice(5).trim()).join("\n");
          if (!dataText) continue;
          try {
            handleChatEvent(type, JSON.parse(dataText), assistant);
          } catch (error) {
            if (error instanceof SyntaxError) {
              console.error("Ignoring malformed Genie event data.");
            } else {
              throw error;
            }
          }
        }
        finished = chunk.done;
      }
      if (buffer.trim()) {
        const lines = buffer.replace(/\r\n/g, "\n").split("\n");
        const type = lines.find((line) => line.startsWith("event:"))?.slice(6).trim() || "message";
        const dataText = lines.filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).trim()).join("\n");
        if (dataText) handleChatEvent(type, JSON.parse(dataText), assistant);
      }
      if (!assistant.paragraph.textContent && !assistant.trace.hasChildNodes()) {
        assistant.paragraph.textContent = "Genie finished that turn.";
      }
      await refreshCart();
    } catch (error) {
      assistant.paragraph.textContent = error.message;
      assistant.paragraph.classList.add("error-message");
      showToast(error.message);
    } finally {
      setBusy(false);
    }
  }

  function currency(amount) {
    return `₹${Number(amount || 0).toLocaleString("en-IN")}`;
  }

  async function refreshCart() {
    if (!currentToken()) return;
    try {
      const cart = await api("/api/cart");
      hasCartItems = Boolean(cart.items && cart.items.length);
      elements["cart-count"].textContent = String(
        (cart.items || []).reduce((sum, item) => sum + item.quantity, 0)
      );
      elements["cart-total"].textContent = currency(cart.total);
      elements["cart-content"].replaceChildren();
      if (!hasCartItems) {
        const empty = document.createElement("div");
        empty.className = "empty-state";
        const icon = document.createElement("span");
        icon.className = "empty-icon";
        icon.textContent = "＋";
        const prompt = document.createElement("p");
        prompt.textContent = "Your cart is waiting for something delicious.";
        const hint = document.createElement("span");
        hint.className = "muted";
        hint.textContent = "Ask Genie to find a dish.";
        empty.append(icon, prompt, hint);
        elements["cart-content"].append(empty);
      } else {
        const restaurant = document.createElement("p");
        restaurant.className = "cart-restaurant";
        restaurant.textContent = cart.restaurant_name || "";
        elements["cart-content"].append(restaurant);
        cart.items.forEach((item) => {
          const row = document.createElement("div");
          row.className = "cart-item";
          const info = document.createElement("div");
          const name = document.createElement("div");
          name.className = "cart-item-name";
          name.textContent = item.name;
          const meta = document.createElement("div");
          meta.className = "cart-item-meta";
          meta.textContent = `${item.quantity} × ${currency(item.unit_price)} · ${item.eta_minutes} min`;
          info.append(name, meta);
          const price = document.createElement("span");
          price.className = "cart-item-price";
          price.textContent = currency(item.line_total);
          row.append(info, price);
          elements["cart-content"].append(row);
        });
      }
      elements["cart-warning"].textContent = cart.profile_budget_warning || "";
      setHidden(elements["cart-warning"], !cart.profile_budget_warning);
      elements["preview-button"].disabled = busy || !hasCartItems;
    } catch (error) {
      showToast(`Could not refresh your cart: ${error.message}`);
    }
  }

  async function requestPreview() {
    if (busy || !hasCartItems) return;
    await sendChatMessage("Please preview my cart for review.");
  }

  function renderOrder(order) {
    setHidden(elements["order-panel"], false);
    elements["order-content"].replaceChildren();
    const reference = document.createElement("p");
    reference.className = "order-summary";
    const referenceLabel = document.createElement("span");
    referenceLabel.textContent = "Order";
    const referenceId = document.createElement("strong");
    referenceId.textContent = order.order_id.slice(0, 8).toUpperCase();
    reference.append(referenceLabel, referenceId);
    const status = document.createElement("p");
    status.className = "order-summary";
    const statusLabel = document.createElement("span");
    statusLabel.textContent = order.restaurant_name || "Status";
    const statusValue = document.createElement("strong");
    statusValue.textContent = order.status.replaceAll("_", " ");
    status.append(statusLabel, statusValue);
    const progress = document.createElement("div");
    progress.className = "order-progress";
    statuses.forEach((step) => {
      const item = document.createElement("div");
      item.className = `progress-step ${statuses.indexOf(step) <= statuses.indexOf(order.status) ? "complete" : ""}`;
      item.textContent = step.replaceAll("_", " ");
      progress.append(item);
    });
    const buttons = document.createElement("div");
    buttons.className = "order-buttons";
    const refresh = document.createElement("button");
    refresh.type = "button";
    refresh.className = "button button-outline";
    refresh.textContent = "Refresh status";
    refresh.addEventListener("click", refreshActiveOrder);
    buttons.append(refresh);
    if (!["OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"].includes(order.status)) {
      const advance = document.createElement("button");
      advance.type = "button";
      advance.className = "button button-primary";
      advance.textContent = "Simulate update";
      advance.addEventListener("click", () => advanceOrder(order.order_id));
      buttons.append(advance);
      const cancel = document.createElement("button");
      cancel.type = "button";
      cancel.className = "button button-outline";
      cancel.textContent = "Cancel order";
      cancel.addEventListener("click", () => cancelOrder(order.order_id));
      buttons.append(cancel);
    }
    elements["order-content"].append(reference, status, progress, buttons);
  }

  async function refreshActiveOrder() {
    if (!currentToken() || !activeOrder) return;
    try {
      const order = await api(`/api/orders/${encodeURIComponent(activeOrder)}`);
      renderOrder(order);
      if (["DELIVERED", "CANCELLED"].includes(order.status)) {
        activeOrder = null;
        sessionStorage.removeItem(orderKey);
      }
    } catch (error) {
      showToast(`Could not refresh order status: ${error.message}`);
    }
  }

  async function advanceOrder(orderId) {
    try {
      const order = await api(`/api/orders/${encodeURIComponent(orderId)}/advance`, { method: "POST" });
      renderOrder(order);
      showToast(`Order status: ${order.status.replaceAll("_", " ")}.`);
      await refreshActiveOrder();
    } catch (error) {
      showToast(error.message);
    }
  }

  async function cancelOrder(orderId) {
    try {
      const order = await api(`/api/orders/${encodeURIComponent(orderId)}/cancel`, { method: "POST" });
      renderOrder(order);
      showToast("Your order was cancelled.");
      activeOrder = null;
      sessionStorage.removeItem(orderKey);
    } catch (error) {
      showToast(error.message);
    }
  }

  elements["auth-form"].addEventListener("submit", submitAuth);
  elements["auth-switch"].addEventListener("click", () => setAuthMode(authMode === "login" ? "signup" : "login"));
  elements["signout-button"].addEventListener("click", displaySignedOut);
  elements["profile-form"].addEventListener("submit", saveProfile);
  elements["locate-button"].addEventListener("click", useCurrentLocation);
  elements["chat-form"].addEventListener("submit", (event) => {
    event.preventDefault();
    sendChatMessage(elements["chat-input"].value);
  });
  elements["preview-button"].addEventListener("click", requestPreview);

  setInterval(() => {
    if (currentToken() && profileReady) {
      refreshCart();
      refreshActiveOrder();
    }
  }, 8000);

  if (currentToken()) {
    displayAuthenticated();
  } else {
    displaySignedOut();
  }
})();
