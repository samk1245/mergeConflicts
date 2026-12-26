/* VERITY standalone authentication script (/login and /signup).
 * Reuses the real backend endpoints (/auth/login, /auth/signup, /auth/me).
 */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);

  function setStatus(id, msg, isErr) {
    const node = $(id);
    if (!node) return;
    node.textContent = msg || "";
    node.className = "status-line" + (isErr ? " is-err" : "");
  }

  function wirePasswordToggle(btnId, inputId) {
    const btn = $(btnId);
    const inp = $(inputId);
    if (!btn || !inp) return;
    btn.addEventListener("click", () => {
      const show = inp.type === "password";
      inp.type = show ? "text" : "password";
      btn.textContent = show ? "Hide" : "Show";
    });
  }

  function isValidEmail(email) {
    return /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email);
  }

  async function postJson(path, body) {
    const res = await fetch(path, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const msg = (data.error && data.error.message) ||
        (Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail) ||
        `HTTP ${res.status}`;
      throw new Error(msg);
    }
    return data;
  }

  async function loadHeroVideo() {
    const container = $("authBg");
    if (!container) return;
    try {
      const res = await fetch("/ui/media/manifest.json", { cache: "no-store" });
      if (!res.ok) return;
      const manifest = await res.json();
      const slot = manifest && manifest.slots && manifest.slots.hero;
      if (!slot || !slot.src) {
        const grid = document.createElement("div");
        grid.className = "media-bg-grid";
        container.append(grid);
        return;
      }
      if (slot.type === "video" || /\.(mp4|webm|mov)$/i.test(slot.src)) {
        const video = document.createElement("video");
        video.src = slot.src;
        if (slot.poster) video.poster = slot.poster;
        video.preload = "auto";
        video.autoplay = true;
        video.muted = true;
        video.defaultMuted = true;
        video.loop = true;
        video.playsInline = true;
        video.setAttribute("muted", "");
        video.setAttribute("loop", "");
        video.setAttribute("playsinline", "");
        video.setAttribute("aria-label", slot.alt || "VERITY visual");
        container.append(video);
        video.play().catch(() => {});
      } else {
        const img = document.createElement("img");
        img.src = slot.src;
        img.alt = slot.alt || "VERITY visual";
        container.append(img);
      }
    } catch {
      // Keep CSS gradient fallback cleanly on fetch failure
    }
  }

  async function redirectIfAuthenticated() {
    try {
      const res = await fetch("/auth/me", { credentials: "same-origin", cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (data && data.authenticated) window.location.replace("/dashboard");
    } catch {
      // Ignore transient network errors; server guards also enforce redirects
    }
  }

  function wireLogin() {
    const form = $("loginForm");
    if (!form) return;
    wirePasswordToggle("loginPwToggle", "loginPassword");
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const email = ($("loginEmail").value || "").trim();
      const password = $("loginPassword").value || "";
      const rememberMe = Boolean($("rememberMe") && $("rememberMe").checked);

      if (!email) return setStatus("loginStatus", "Please enter your email address.", true);
      if (!isValidEmail(email)) return setStatus("loginStatus", "Enter a valid email address.", true);
      if (!password) return setStatus("loginStatus", "Please enter your password.", true);

      const btn = $("btnLogin");
      btn.disabled = true;
      setStatus("loginStatus", "Signing in…");
      try {
        await postJson("/auth/login", { email, password, remember_me: rememberMe });
        window.location.replace("/dashboard");
      } catch (err) {
        setStatus("loginStatus", err.message || "Sign in failed.", true);
        btn.disabled = false;
      }
    });
  }

  function wireSignup() {
    const form = $("signupForm");
    if (!form) return;
    wirePasswordToggle("signupPwToggle", "signupPassword");
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = ($("signupName").value || "").trim();
      const email = ($("signupEmail").value || "").trim();
      const password = $("signupPassword").value || "";
      const confirm = $("signupConfirm").value || "";

      if (!name) return setStatus("signupStatus", "Please enter your full name.", true);
      if (!email || !isValidEmail(email)) return setStatus("signupStatus", "Enter a valid email address.", true);
      if (password.length < 8) return setStatus("signupStatus", "Password must be at least 8 characters.", true);
      if (password !== confirm) return setStatus("signupStatus", "Passwords do not match.", true);

      const btn = $("btnSignup");
      btn.disabled = true;
      setStatus("signupStatus", "Creating account…");
      try {
        await postJson("/auth/signup", { name, email, password });
        window.location.replace("/dashboard");
      } catch (err) {
        setStatus("signupStatus", err.message || "Registration failed.", true);
        btn.disabled = false;
      }
    });
  }

  redirectIfAuthenticated();
  loadHeroVideo();
  wireLogin();
  wireSignup();
})();
