(() => {
  const SVG_NS = "http://www.w3.org/2000/svg";
  let currentState = null;
  let selectedResidentId = null;
  let selectedRelationshipId = null;
  let selectedRelationshipAnchor = null;
  let currentRelationshipData = null;
  let drawerMode = "resident"; // "resident" | "relationship"
  let activeProfileMode = "social";
  let currentProfileData = null;
  let relFilter = "all";
  let activeCase = null;
  let activeInvTab = "briefing";
  let invPanelOpen = false;
  let chatFilter = "all";
  const expandedThreads = new Set();
  let pollTimer = null;
  let labPanelOpen = false;
  let activeLabTab = "quick";
  let labScenarios = [];
  let labRuns = [];

  const $ = (id) => document.getElementById(id);
  const el = (tag, attrs = {}, parent = null) => {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (parent) parent.appendChild(node);
    return node;
  };

  function showToast(text) {
    const t = $("toast");
    t.textContent = text;
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => { t.textContent = ""; }, 4500);
  }

  function esc(str) {
    const d = document.createElement("div");
    d.textContent = str ?? "";
    return d.innerHTML;
  }

  async function api(path, method = "GET", body = null) {
    const opts = { method, headers: {} };
    if (body !== null) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(path, opts);
    const data = await resp.json();
    if (!resp.ok) {
      throw new Error(data.detail || `HTTP ${resp.status}`);
    }
    return data;
  }

  function renderTopbar(state) {
    const sim = state.simulation;
    const pill = $("sim-status-pill");
    pill.textContent = sim.status;
    pill.className = "pill " + (
      sim.status === "RUNNING" ? "pill-running" :
      sim.status === "STOPPED" ? "pill-stopped" : "pill-paused"
    );
    $("tick-counter").textContent = `Tick #${sim.tick}`;

    const llmBtn = $("btn-llm");
    const llm = state.llm;
    if (llm.active) {
      llmBtn.textContent = `✨ LLM: On (${llm.model})`;
      llmBtn.classList.add("active");
    } else if (llm.enabled && !llm.configured) {
      llmBtn.textContent = "✨ LLM: Fallback (no key)";
      llmBtn.classList.remove("active");
    } else {
      llmBtn.textContent = "✨ LLM: Off";
      llmBtn.classList.remove("active");
    }
  }

  function renderMap(state) {
    const linksLayer = $("links-layer");
    const housesLayer = $("houses-layer");
    const bubblesLayer = $("bubbles-layer");
    linksLayer.innerHTML = "";
    housesLayer.innerHTML = "";
    bubblesLayer.innerHTML = "";

    const byId = Object.fromEntries(state.residents.map((r) => [r.resident_id, r]));
    const connectedIds = new Set();
    if (selectedResidentId) {
      connectedIds.add(selectedResidentId);
      for (const rel of state.relationships) {
        if (rel.source_id === selectedResidentId) connectedIds.add(rel.target_id);
        if (rel.target_id === selectedResidentId) connectedIds.add(rel.source_id);
      }
    }

    const activeRel = selectedRelationshipId
      ? state.relationships.find((r) => r.relationship_id === selectedRelationshipId)
      : null;

    const matchesFilter = (rel) => {
      const ds = rel.display_status || (rel.verified ? "verified" : "unverified");
      if (relFilter === "all") return true;
      if (relFilter === "verified") return ds === "verified";
      if (relFilter === "claimed_unverified") return ds === "claimed" || ds === "unverified";
      if (relFilter === "suspicious") return ds === "suspicious";
      if (relFilter === "blocked") return ds === "blocked";
      return true;
    };

    // Draw interactive relationship lines (visible curve + generous transparent hit target)
    for (const rel of state.relationships) {
      if (!matchesFilter(rel)) continue;
      const a = byId[rel.source_id];
      const b = byId[rel.target_id];
      if (!a || !b) continue;
      const ds = rel.display_status || (rel.verified ? "verified" : "unverified");
      const mx = (a.house_x + b.house_x) / 2;
      const my = (a.house_y + b.house_y) / 2 - (ds === "verified" ? 18 : 8);
      const pathD = `M ${a.house_x},${a.house_y} Q ${mx},${my} ${b.house_x},${b.house_y}`;

      const isSelectedRel = selectedRelationshipId === rel.relationship_id;
      const touchesResident = selectedResidentId && (rel.source_id === selectedResidentId || rel.target_id === selectedResidentId);
      let focusCls = "";
      if (selectedRelationshipId) {
        focusCls = isSelectedRel ? "link-focused" : "link-dimmed";
      } else if (selectedResidentId) {
        focusCls = touchesResident ? "link-focused" : "link-dimmed";
      }
      const cls = [`link-${ds}`, focusCls].filter(Boolean).join(" ");
      el("path", { d: pathD, fill: "none", class: cls }, linksLayer);

      const hit = el("path", { d: pathD, class: "link-hit", "data-rel-id": rel.relationship_id }, linksLayer);
      hit.addEventListener("click", (ev) => {
        ev.stopPropagation();
        openRelationshipCard(rel.relationship_id, ev.clientX, ev.clientY);
      });
    }

    // Latest message per resident for live speech bubbles
    const latestMsg = {};
    for (const m of state.messages) {
      if (!latestMsg[m.sender_id]) latestMsg[m.sender_id] = m;
    }

    // Draw houses (genuine) & pop-up tents (fake sockpuppets)
    for (const r of state.residents) {
      const isSelected = selectedResidentId === r.resident_id;
      const isRelParticipant = activeRel && (activeRel.source_id === r.resident_id || activeRel.target_id === r.resident_id);
      const isDimmed = (selectedResidentId && !connectedIds.has(r.resident_id)) ||
        (activeRel && !isRelParticipant);
      const nodeCls = ["house-node", (isSelected || isRelParticipant) ? "is-selected" : "", isDimmed ? "is-dimmed" : ""].filter(Boolean).join(" ");
      const g = el("g", {
        class: nodeCls,
        transform: `translate(${r.house_x}, ${r.house_y})`,
        "data-resident-id": r.resident_id,
      }, housesLayer);
      g.addEventListener("click", (ev) => {
        ev.stopPropagation();
        openPassport(r.resident_id);
      });

      if (r.is_fake_account) {
        // Selection highlight ring for pop-up account
        el("circle", { class: "house-selection-ring", cy: 2, r: 28 }, g);
        // Suspicious pop-up tent / sockpuppet node
        el("ellipse", { cy: 14, rx: 22, ry: 8, fill: "#7f1d1d", opacity: 0.18 }, g);
        el("polygon", {
          points: "0,-22 -20,12 20,12",
          fill: r.status === "SUSPENDED" ? "#94a3b8" : "#fee2e2",
          stroke: r.status === "SUSPENDED" ? "#475569" : "#dc2626",
          "stroke-width": 2,
        }, g);
        const av = el("text", { y: 5, "text-anchor": "middle", "font-size": 15 }, g);
        av.textContent = r.status === "SUSPENDED" ? "🚫" : r.avatar_emoji;
        const lbl = el("text", { y: 27, "text-anchor": "middle", "font-size": 10, "font-weight": 700, fill: "#991b1b" }, g);
        lbl.textContent = `${r.name.split(" ")[0]} (${r.claimed_relation || "fake"})`;
      } else {
        // Selection highlight ring for genuine house
        el("ellipse", { class: "house-selection-ring", cy: 16, rx: 60, ry: 34 }, g);
        // Cozy 2.5D isometric house
        el("ellipse", { cy: 26, rx: 46, ry: 17, fill: "#1e3a2f", opacity: 0.15 }, g);
        // Walls
        el("rect", {
          class: "house-body",
          x: -34, y: -12, width: 68, height: 36, rx: 4,
          fill: "#fffdf8", stroke: "#cbd5e1", "stroke-width": 1.5,
        }, g);
        // Side shaded wall for 2.5D depth
        el("polygon", { points: "34,-12 46,-20 46,16 34,24", fill: "#e2e8f0" }, g);
        // Roof
        el("polygon", { points: "0,-44 -42,-10 42,-10", fill: r.house_color, stroke: "#1e293b", "stroke-width": 1.2 }, g);
        el("polygon", { points: "0,-44 42,-10 52,-18 12,-50", fill: r.house_color, opacity: 0.72 }, g);
        // Door & windows
        el("rect", { x: -7, y: 4, width: 14, height: 20, rx: 2, fill: "#78350f" }, g);
        el("rect", { x: -26, y: -2, width: 13, height: 12, rx: 2, fill: "#fef08a", stroke: "#94a3b8", "stroke-width": 1 }, g);
        el("rect", { x: 13, y: -2, width: 13, height: 12, rx: 2, fill: "#bae6fd", stroke: "#94a3b8", "stroke-width": 1 }, g);

        // Resident avatar badge
        el("circle", { cx: -32, cy: 22, r: 14, fill: r.avatar_color, stroke: "#fff", "stroke-width": 2.5 }, g);
        const av = el("text", { x: -32, y: 27, "text-anchor": "middle", "font-size": 14 }, g);
        av.textContent = r.avatar_emoji;

        // Verified checkmark
        if (r.is_verified && r.status === "ACTIVE") {
          el("circle", { cx: 34, cy: -14, r: 9, fill: "#16a34a", stroke: "#fff", "stroke-width": 2 }, g);
          const ck = el("text", { x: 34, y: -10, "text-anchor": "middle", "font-size": 10, fill: "#fff", "font-weight": 800 }, g);
          ck.textContent = "✓";
        }

        // Nameplate & Trust Bar
        el("rect", { x: -50, y: 31, width: 100, height: 28, rx: 8, fill: "#ffffff", stroke: "#cbd5e1", "stroke-width": 1 }, g);
        const nm = el("text", { y: 43, "text-anchor": "middle", "font-size": 10.5, "font-weight": 800, fill: "#0f172a" }, g);
        nm.textContent = r.name;

        const barW = 76;
        el("rect", { x: -38, y: 48, width: barW, height: 5, rx: 3, fill: "#e2e8f0" }, g);
        el("rect", {
          x: -38, y: 48,
          width: Math.max(4, (Math.min(100, r.reputation_score) / 100) * barW),
          height: 5, rx: 3,
          fill: r.reputation_score >= 50 ? "#16a34a" : "#3b82f6",
        }, g);

        // Mini score badge
        const sc = el("text", { x: 0, y: 71, "text-anchor": "middle", "font-size": 9.5, "font-weight": 700, fill: "#334155" }, g);
        sc.textContent = `★ ${r.reputation_score.toFixed(0)} trust  ·  ♥ ${r.popularity_score.toFixed(0)} pop`;

        // Speech bubble for newest message
        const lm = latestMsg[r.resident_id];
        if (lm) {
          const short = lm.content.length > 34 ? lm.content.slice(0, 32) + "…" : lm.content;
          const bg = el("g", { transform: `translate(${r.house_x}, ${r.house_y - 68})` }, bubblesLayer);
          el("rect", {
            x: -88, y: -18, width: 176, height: 24, rx: 10,
            fill: lm.is_flagged ? "#fef2f2" : "#ffffff",
            stroke: lm.is_flagged ? "#ef4444" : "#94a3b8",
            "stroke-width": 1.3,
          }, bg);
          const bt = el("text", { y: -2, "text-anchor": "middle", "font-size": 9.5, fill: lm.is_flagged ? "#991b1b" : "#1e293b" }, bg);
          bt.textContent = (lm.is_flagged ? "⚠ " : "") + short;
        }
      }
    }
  }

  function renderMentions(text, mentions) {
    let html = esc(text);
    for (const mn of (mentions || [])) {
      const first = mn.name.split(" ")[0];
      const safeId = esc(mn.resident_id);
      const token = `@${esc(first)}`;
      if (html.includes(token)) {
        html = html.replaceAll(token, `<span class="mention-link" data-open-res="${safeId}">${token}</span>`);
      }
    }
    return html;
  }

  function renderSingleMsgCard(m, byId, isReply = false, parentSender = "") {
    const target = m.target_id ? byId[m.target_id] : null;
    const senderObj = byId[m.sender_id];
    const cls = isReply
      ? `reply-card ${m.is_flagged ? "flagged" : ""}`
      : `msg-card ${m.is_flagged ? "flagged" : (m.channel === "review" ? "review-ok" : "")}`;

    const chips = [];
    if (senderObj && senderObj.is_verified && m.signature_valid && !m.is_flagged) {
      chips.push(`<span class="chip chip-ok">✓ Verified ID</span>`);
    } else if (!m.signature_valid || (senderObj && !senderObj.is_verified)) {
      chips.push(`<span class="chip chip-warn">⚠ Unverified</span>`);
    }
    if (m.related_interaction_id && !m.is_flagged) chips.push(`<span class="chip chip-info">🔗 Backed by Favor</span>`);
    if (m.trust_impact > 0) chips.push(`<span class="chip chip-ok">+${m.trust_impact.toFixed(0)} Trust</span>`);
    if (m.is_flagged) {
      chips.push(`<span class="chip chip-warn">⚠ Flagged</span>`);
      chips.push(`<span class="chip chip-warn">+0 Trust</span>`);
      for (const c of m.flag_codes) chips.push(`<span class="chip chip-warn">${esc(c)}</span>`);
    }
    if (m.llm_generated) chips.push(`<span class="chip chip-llm">✨ Groq LLM</span>`);

    const rxns = m.reactions || [];
    const rxnHtml = `
      <div class="rxn-bar">
        ${rxns.map((r) => `<button class="rxn-pill" title="${esc(r.names)}" data-react-id="${esc(m.message_id)}" data-react-emoji="${esc(r.reaction)}">${esc(r.reaction)} ${r.count}</button>`).join("")}
        ${["👍", "❤️", "🤔"].map((em) => `<button class="rxn-pill" style="opacity:0.55;" title="React ${em} (does not affect trust)" data-react-id="${esc(m.message_id)}" data-react-emoji="${em}">${em}</button>`).join("")}
      </div>
    `;

    return `
      <div class="${cls}" data-msg-id="${esc(m.message_id)}">
        <div class="msg-header">
          <span class="msg-sender">
            <span class="sender-link" data-open-res="${esc(m.sender_id)}">${senderObj ? esc(senderObj.avatar_emoji) + " " : ""}${esc(m.sender_name)}</span>${target ? ` → <span class="sender-link" data-open-res="${esc(target.resident_id)}">${esc(target.name)}</span>` : ""}
          </span>
          <span class="msg-meta">${esc(m.event_category || m.channel)} · tick #${m.tick}</span>
        </div>
        ${isReply && parentSender ? `<div class="msg-meta" style="margin-bottom:2px;">↳ replying to <strong>${esc(parentSender)}</strong></div>` : ""}
        <div class="msg-body">${renderMentions(m.content, m.mentions)}</div>
        <div class="chips">${chips.join("")}</div>
        ${m.flag_reason ? `<div class="flag-explain">🛡 ${esc(m.flag_reason)}</div>` : ""}
        ${rxnHtml}
        <div class="msg-footer">
          <span>${m.rating ? "⭐".repeat(m.rating) : esc((m.created_at || "").slice(11, 19) + " UTC")}</span>
          <div style="display:flex;gap:4px;align-items:center;">
            <button class="mini-btn" data-add-ev-type="message" data-add-ev-id="${esc(m.message_id)}">+ Evidence</button>
            ${m.is_flagged ? `<button class="mini-btn" data-open-inv-msg="${esc(m.sender_id)}">🕵️ Investigate</button>` : ""}
            <button class="like-btn" data-like="${esc(m.message_id)}">♥ ${m.likes_count} (+1 Pop)</button>
          </div>
        </div>
      </div>
    `;
  }

  function renderChat(state) {
    const feed = $("chat-feed");
    // Sync toolbar buttons with simulation state
    const simStatus = state.simulation.status;
    $("btn-chat-pause").textContent = simStatus === "RUNNING" ? "⏸ Pause" : "▶ Resume";

    if (!state.messages.length) {
      feed.innerHTML = `<p style="color:#64748b;font-size:13px;">No messages yet. Press Auto or Next Round!</p>`;
      return;
    }
    const byId = Object.fromEntries(state.residents.map((r) => [r.resident_id, r]));
    const repliesByParent = {};
    const topLevel = [];
    for (const m of state.messages) {
      if (m.parent_message_id) {
        (repliesByParent[m.parent_message_id] ||= []).push(m);
      } else {
        topLevel.push(m);
      }
    }
    for (const pid of Object.keys(repliesByParent)) {
      repliesByParent[pid].sort((a, b) => (a.created_at > b.created_at ? 1 : -1));
    }

    const matchesChatFilter = (m) => {
      if (chatFilter === "all") return true;
      const cat = m.event_category || "general";
      if (cat === chatFilter) return true;
      // Keep thread if any reply matches filter
      const kids = repliesByParent[m.message_id] || [];
      return kids.some((k) => (k.event_category || "general") === chatFilter);
    };

    const filteredTop = topLevel.filter(matchesChatFilter);
    if (!filteredTop.length) {
      feed.innerHTML = `<div class="empty-state">No messages match the <strong>${esc(chatFilter)}</strong> filter yet.</div>`;
      return;
    }

    feed.innerHTML = filteredTop.map((m) => {
      const kids = repliesByParent[m.message_id] || [];
      const isOpen = expandedThreads.has(m.message_id) || kids.length <= 1;
      const toggleHtml = kids.length > 0
        ? `<button class="reply-toggle-btn" data-toggle-thread="${esc(m.message_id)}">${isOpen ? "▾ Hide" : "▸ Show"} ${kids.length} ${kids.length === 1 ? "reply" : "replies"}</button>`
        : "";
      const threadHtml = kids.length > 0 && isOpen
        ? `<div class="thread-wrap">${kids.map((k) => renderSingleMsgCard(k, byId, true, m.sender_name)).join("")}</div>`
        : "";
      return `<div>${renderSingleMsgCard(m, byId, false)}${toggleHtml}${threadHtml}</div>`;
    }).join("");

    feed.querySelectorAll("[data-like]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const next = await api(`/api/messages/${btn.dataset.like}/like`, "POST");
          renderAll(next);
          showToast("Like added to raw Popularity (+1). Evidence-Backed Trust unchanged!");
        } catch (err) {
          showToast(err.message);
        }
      });
    });
    feed.querySelectorAll("[data-react-id]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await api(`/api/messages/${btn.dataset.reactId}/react`, "POST", { reaction: btn.dataset.reactEmoji });
          renderAll(res.state);
          showToast(res.added ? `Reacted ${btn.dataset.reactEmoji} (no trust impact)` : "Already reacted with that emoji.");
        } catch (err) {
          showToast(err.message);
        }
      });
    });
    feed.querySelectorAll("[data-toggle-thread]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.dataset.toggleThread;
        if (expandedThreads.has(pid)) expandedThreads.delete(pid);
        else expandedThreads.add(pid);
        renderChat(currentState);
      });
    });
    feed.querySelectorAll("[data-open-res]").forEach((elNode) => {
      elNode.addEventListener("click", () => openPassport(elNode.dataset.openRes));
    });
    feed.querySelectorAll("[data-add-ev-type]").forEach((btn) => {
      btn.addEventListener("click", () => addEvidenceToCase(btn.dataset.addEvType, btn.dataset.addEvId));
    });
    feed.querySelectorAll("[data-open-inv-msg]").forEach((btn) => {
      btn.addEventListener("click", () => startInvestigation({ target_resident_id: btn.dataset.openInvMsg }));
    });
  }

  function renderFlags(state) {
    const openCount = state.flags.filter((f) => f.status === "OPEN").length;
    $("flag-count").textContent = openCount;
    const list = $("flags-list");
    if (!state.flags.length) {
      list.innerHTML = `<p style="color:#64748b;font-size:13px;">No suspicious activity flagged yet. Try an attack button above!</p>`;
      return;
    }
    list.innerHTML = state.flags.map((f) => `
      <div class="flag-card ${f.status !== "OPEN" ? "resolved" : ""}">
        <div class="flag-title">${esc(f.severity)} · ${esc(f.flag_type)} (${esc(f.status)})</div>
        <div style="font-size:12px;margin:4px 0;">${esc(f.explanation)}</div>
        <div class="chips">${f.signals.map((s) => `<span class="chip chip-warn">${esc(s)}</span>`).join("")}</div>
        <div class="flag-actions">
          <button class="btn" data-inv-flag="${esc(f.flag_id)}">🕵️ Investigate</button>
          <button class="btn" data-add-flag="${esc(f.flag_id)}">+ Evidence</button>
          ${f.status === "OPEN" ? `
            <button class="btn" data-flag="${esc(f.flag_id)}" data-act="CONFIRM">✓ Confirm Fraud</button>
            <button class="btn btn-atk-red" style="color:#fff;border:none;" data-flag="${esc(f.flag_id)}" data-act="SUSPEND">🚫 Suspend Account</button>
            <button class="btn" data-flag="${esc(f.flag_id)}" data-act="DISMISS">Dismiss</button>
          ` : ""}
        </div>
      </div>
    `).join("");

    list.querySelectorAll("[data-inv-flag]").forEach((btn) => {
      btn.addEventListener("click", () => startInvestigation({ flag_id: btn.dataset.invFlag }));
    });
    list.querySelectorAll("[data-add-flag]").forEach((btn) => {
      btn.addEventListener("click", () => addEvidenceToCase("flag", btn.dataset.addFlag));
    });

    list.querySelectorAll("[data-flag]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const next = await api(`/api/flags/${btn.dataset.flag}/resolve`, "POST", { action: btn.dataset.act });
          renderAll(next);
          showToast(`Flag updated: ${btn.dataset.act}`);
        } catch (err) {
          showToast(err.message);
        }
      });
    });
  }

  function renderLeaderboard(state) {
    const genuine = state.residents.filter((r) => !r.is_fake_account)
      .sort((a, b) => b.reputation_score - a.reputation_score);
    const maxPop = Math.max(40, ...genuine.map((r) => r.popularity_score));
    $("leaderboard-list").innerHTML = genuine.map((r) => `
      <div class="lb-row" data-open="${esc(r.resident_id)}">
        <div class="lb-top">
          <span>${r.avatar_emoji} ${esc(r.name)}</span>
          <span class="chip ${r.trust_status === "ESTABLISHED" ? "chip-ok" : "chip-info"}">${esc(r.trust_status)}</span>
        </div>
        <div class="bar-group">
          <div class="bar-label"><span>Evidence-Backed Trust</span><strong>${r.reputation_score.toFixed(1)} / 100</strong></div>
          <div class="bar-track"><div class="bar-fill-trust" style="width:${Math.min(100, r.reputation_score)}%"></div></div>
        </div>
        <div class="bar-group">
          <div class="bar-label"><span>Raw Social Popularity (likes &amp; reviews)</span><strong>${r.popularity_score.toFixed(0)}</strong></div>
          <div class="bar-track"><div class="bar-fill-pop" style="width:${Math.min(100, (r.popularity_score / maxPop) * 100)}%"></div></div>
        </div>
      </div>
    `).join("");

    $("leaderboard-list").querySelectorAll("[data-open]").forEach((row) => {
      row.addEventListener("click", () => openPassport(row.dataset.open));
    });
  }

  function jumpToChatMessage(messageId) {
    if (!messageId) return;
    document.querySelector('.tab[data-tab="chat"]').click();
    requestAnimationFrame(() => {
      const card = document.querySelector(`[data-msg-id="${messageId}"]`);
      if (!card) {
        showToast("Message is outside the recent chat window.");
        return;
      }
      card.scrollIntoView({ behavior: "smooth", block: "center" });
      card.classList.add("highlight-flash");
      setTimeout(() => card.classList.remove("highlight-flash"), 2200);
    });
  }

  function classifyRelationship(rel) {
    const rtype = (rel.relation_type || "").toLowerCase();
    if (rel.verified && rtype === "friend") return { label: "Verified friendship", cls: "chip-ok" };
    if (rel.verified) return { label: `Verified ${rtype || "neighbor"}`, cls: "chip-ok" };
    if (rtype === "claimed_relative" || rtype === "family") return { label: "Claimed family relationship", cls: "chip-warn" };
    if (rtype === "suspicious_link") return { label: "Suspicious relationship", cls: "chip-warn" };
    if (rtype === "friend") return { label: "Claimed friendship", cls: "chip-warn-amber" };
    return { label: "Unverified relationship", cls: "chip-warn-amber" };
  }

  function identityStatusLabel(r, flags) {
    if (r.status === "REVOKED") return { label: "Revoked", cls: "chip-warn" };
    if (r.status === "SUSPENDED") return { label: "Suspended", cls: "chip-warn" };
    if (r.is_fake_account || flags.some((f) => f.flag_type === "IMPERSONATION_ATTEMPT" && f.subject_id === r.resident_id)) {
      return { label: "Suspicious", cls: "chip-warn" };
    }
    if (r.is_verified) return { label: "Verified", cls: "chip-ok" };
    return { label: "Unverified", cls: "chip-warn-amber" };
  }

  function renderDrawerContent() {
    if (!currentProfileData) return;
    const data = currentProfileData;
    const r = data.resident;
    const idStatus = identityStatusLabel(r, data.flags || []);

    const headerHtml = `
      <div class="drawer-header">
        <div class="drawer-avatar" style="background:${esc(r.avatar_color)}">${esc(r.avatar_emoji)}</div>
        <div style="min-width:0;">
          <h2 style="margin:0;font-size:18px;">${esc(r.name)}</h2>
          <div style="font-size:12px;color:#64748b;">${esc(r.house_name)}</div>
          <div class="chips" style="margin-top:6px;margin-bottom:0;">
            <span class="chip ${idStatus.cls}">${idStatus.label === "Verified" ? "✓ " : "⚠ "}${esc(idStatus.label)}</span>
            <span class="chip chip-info">${esc(r.status)}</span>
            ${r.is_fake_account ? `<span class="chip chip-warn">Pop-up · ${esc(r.claimed_relation || "unverified")}</span>` : ""}
          </div>
        </div>
      </div>
    `;

    // Sync toggle button state
    document.querySelectorAll(".mode-btn").forEach((btn) => {
      const isActive = btn.dataset.mode === activeProfileMode;
      btn.classList.toggle("active", isActive);
      btn.setAttribute("aria-selected", isActive ? "true" : "false");
    });

    if (activeProfileMode === "social") {
      const connsHtml = data.relationships.length
        ? data.relationships.map((rel) => {
            const isSource = rel.source_id === r.resident_id;
            const otherId = isSource ? rel.target_id : rel.source_id;
            const otherName = isSource ? rel.target_name : rel.source_name;
            const otherAvatar = isSource ? rel.target_avatar : rel.source_avatar;
            const otherColor = isSource ? rel.target_color : rel.source_color;
            const info = classifyRelationship(rel);
            return `
              <div class="conn-item ${rel.verified ? "" : "suspicious"}" data-switch="${esc(otherId)}">
                <div class="conn-left">
                  <div style="width:28px;height:28px;border-radius:50%;background:${esc(otherColor)};display:flex;align-items:center;justify-content:center;font-size:14px;">${esc(otherAvatar)}</div>
                  <div>
                    <div class="conn-name">${esc(otherName)}</div>
                    <div class="conn-sub">${esc(rel.relation_type)} · ${rel.verified_interaction_count || 0} verified favors</div>
                  </div>
                </div>
                <span class="chip ${info.cls}">${rel.verified ? "✓ Verified" : "Unverified"}</span>
              </div>
            `;
          }).join("")
        : `<div class="empty-state">No social connections recorded yet.</div>`;

      const activityItems = [];
      for (const m of data.messages.slice(0, 8)) {
        activityItems.push({
          sortKey: m.created_at || "",
          html: `
            <div class="activity-item clickable ${m.is_flagged ? "flagged" : ""}" data-jump-msg="${esc(m.message_id)}">
              <div class="msg-meta"><strong>${esc(m.channel)}</strong> · tick #${m.tick} ${m.is_flagged ? "· ⚠ Flagged" : ""}</div>
              <div style="margin-top:2px;">${esc(m.content)}</div>
            </div>
          `,
        });
      }
      for (const fi of (data.verified_interactions || []).slice(0, 4)) {
        activityItems.push({
          sortKey: fi.completed_at || fi.created_at || "",
          html: `
            <div class="activity-item">
              <div class="msg-meta"><strong>Verified Favor</strong> · tick #${fi.tick}</div>
              <div style="margin-top:2px;">${esc(fi.title)} (${esc(fi.helper_name)} → ${esc(fi.requester_name)})</div>
            </div>
          `,
        });
      }
      activityItems.sort((a, b) => (b.sortKey > a.sortKey ? 1 : -1));
      const actHtml = activityItems.length
        ? activityItems.slice(0, 8).map((a) => a.html).join("")
        : `<div class="empty-state">No public activity yet.</div>`;

      const mp = data.memory_and_personality || {};
      const traitsObj = mp.traits || {};
      const interests = mp.interests || [];
      const topTraitsHtml = Object.entries(traitsObj).slice(0, 4).map(([k, v]) => `
        <div class="trait-row">
          <span style="text-transform:capitalize;color:#475569;">${esc(k.replace("_", " "))}</span>
          <div class="trait-bar-track"><div class="trait-bar-fill" style="width:${Math.round(Number(v) * 100)}%"></div></div>
          <span style="font-weight:700;text-align:right;">${Math.round(Number(v) * 100)}%</span>
        </div>
      `).join("");

      $("drawer-content").innerHTML = `
        ${headerHtml}
        <div class="drawer-section" style="margin-top:10px;">
          <button class="btn btn-investigate" id="btn-drawer-add-res" style="width:100%;">🕵️ Add Resident to Investigation</button>
        </div>
        <div class="drawer-section">
          <p style="font-size:13px;margin:0 0 6px;">${esc(r.bio || "Not available")}</p>
          <p style="font-size:12px;color:#475569;margin:0 0 4px;"><strong>Personality:</strong> ${esc(r.personality || "Not available")}</p>
          ${mp.public_goal ? `<p style="font-size:12px;color:#475569;margin:0;"><strong>Public Goal:</strong> ${esc(mp.public_goal)}</p>` : ""}
          ${interests.length ? `<div class="chips" style="margin-top:6px;margin-bottom:0;">${interests.map((it) => `<span class="chip chip-info">${esc(it)}</span>`).join("")}</div>` : ""}
        </div>
        ${topTraitsHtml ? `<div class="drawer-section"><h3>Personality Snapshot</h3><div class="passport-card">${topTraitsHtml}</div></div>` : ""}

        <div class="drawer-section">
          <h3>Social Statistics</h3>
          <div class="stat-grid-4">
            <div class="stat-box">
              <div class="stat-num" style="color:#16a34a;">${Number(r.reputation_score).toFixed(1)}</div>
              <div class="stat-lbl">Evidence-Backed Trust</div>
            </div>
            <div class="stat-box">
              <div class="stat-num" style="color:#ec4899;">${Number(r.popularity_score).toFixed(0)}</div>
              <div class="stat-lbl">Social Popularity</div>
            </div>
            <div class="stat-box">
              <div class="stat-num" style="color:#2563eb;">${(data.verified_interactions || []).length}</div>
              <div class="stat-lbl">Verified Favors</div>
            </div>
            <div class="stat-box">
              <div class="stat-num">${data.relationships.length}</div>
              <div class="stat-lbl">Connections</div>
            </div>
          </div>
        </div>

        <div class="drawer-section">
          <h3>Social Connections</h3>
          ${connsHtml}
        </div>

        <div class="drawer-section">
          <h3>Recent Activity</h3>
          ${actHtml}
        </div>
      `;
    } else {
      // Mode B: Investigator View (Trust Passport)
      const rb = data.reputation_breakdown || {};
      const fpShort = data.public_key_fingerprint ? `${data.public_key_fingerprint.slice(0, 16)}…${data.public_key_fingerprint.slice(-8)}` : "Not available";

      const relVerifyHtml = data.relationships.length
        ? data.relationships.map((rel) => {
            const isSource = rel.source_id === r.resident_id;
            const otherId = isSource ? rel.target_id : rel.source_id;
            const otherName = isSource ? rel.target_name : rel.source_name;
            const info = classifyRelationship(rel);
            const evText = rel.verified_interaction_count > 0
              ? `${rel.verified_interaction_count} completed signed favor(s)`
              : "No completed verified favors";
            return `
              <div class="conn-item ${rel.verified ? "" : "suspicious"}" data-switch="${esc(otherId)}">
                <div style="min-width:0;">
                  <div class="conn-name">${esc(otherName)}</div>
                  <div class="conn-sub">Claimed: ${esc(rel.relation_type)} · ${esc(evText)}</div>
                  <div class="conn-sub">Independently established: <strong>${rel.verified ? "Yes" : "No"}</strong></div>
                </div>
                <span class="chip ${info.cls}">${esc(info.label)}</span>
              </div>
            `;
          }).join("")
        : `<div class="empty-state">No relationship records available.</div>`;

      const teHtml = data.trust_events.length
        ? data.trust_events.map((e) => `
            <details class="ev-details ${e.score_delta < 0 ? "neg" : ""}">
              <summary>${e.score_delta >= 0 ? "+" : ""}${e.score_delta} Trust · ${esc(e.event_type)} (tick #${e.tick})</summary>
              <div style="margin-top:4px;">${esc(e.reason)}</div>
              <div class="mono" style="margin-top:2px;">Ref: ${esc(e.evidence_ref || "Not available")}</div>
            </details>
          `).join("")
        : `<div class="empty-state">No trust events recorded yet.</div>`;

      const flagsHtml = (data.flags || []).length
        ? data.flags.map((f) => `
            <div class="activity-item flagged ${f.message_id ? "clickable" : ""}" ${f.message_id ? `data-jump-msg="${esc(f.message_id)}"` : ""}>
              <div style="font-weight:800;color:#991b1b;">${esc(f.severity)} · ${esc(f.flag_type)} (${esc(f.status)})</div>
              <div style="margin:3px 0;">${esc(f.explanation)}</div>
              <div class="chips" style="margin-bottom:0;">${(f.signals || []).map((s) => `<span class="chip chip-warn">${esc(s)}</span>`).join("")}</div>
              ${f.message_id ? `<div class="msg-meta" style="margin-top:4px;color:#2563eb;">Click to view original item in Group Chat →</div>` : ""}
            </div>
          `).join("")
        : `<div class="empty-state">No suspicious events recorded for this resident. Absence of flags does not alone prove trustworthiness.</div>`;

      const auditHtml = (data.audit_history || []).length
        ? data.audit_history.slice(0, 15).map((a) => `
            <div class="timeline-item ${esc(a.category)}">
              <div style="font-weight:700;">${esc(a.title)}</div>
              <div style="color:#475569;">${esc(a.detail)}</div>
              <div class="msg-meta">${a.tick !== null && a.tick !== undefined ? `tick #${a.tick} · ` : ""}${esc(a.timestamp)}</div>
            </div>
          `).join("")
        : `<div class="empty-state">No audit history available.</div>`;

      const mp = data.memory_and_personality || {};
      const allTraitsHtml = Object.entries(mp.traits || {}).map(([k, v]) => `
        <div class="trait-row">
          <span style="text-transform:capitalize;color:#475569;">${esc(k.replace("_", " "))}</span>
          <div class="trait-bar-track"><div class="trait-bar-fill" style="width:${Math.round(Number(v) * 100)}%"></div></div>
          <span style="font-weight:700;text-align:right;">${Math.round(Number(v) * 100)}%</span>
        </div>
      `).join("");
      const stmHtml = (mp.short_term_memories || []).length
        ? mp.short_term_memories.map((sm) => `
            <div class="mem-card">
              <div>${esc(sm.summary)}</div>
              <div class="msg-meta">tick #${sm.tick} · ${esc(sm.source_type)}</div>
            </div>
          `).join("")
        : `<div class="empty-state">No recent short-term context buffered yet.</div>`;
      const ltmHtml = (mp.long_term_memories || []).length
        ? mp.long_term_memories.map((lm) => `
            <div class="mem-card ${lm.conflicts_with_id ? "conflict" : ""}">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:4px;">
                <span class="chip chip-info">${esc(lm.memory_type)}</span>
                <span class="msg-meta">imp ${Number(lm.importance).toFixed(2)} · tick #${lm.tick}</span>
              </div>
              <div style="margin-top:3px;"><strong>Observed fact:</strong> ${esc(lm.fact_summary)}</div>
              <div style="color:#475569;"><strong>Interpretation:</strong> ${esc(lm.interpretation)}</div>
              ${lm.conflicts_with_id ? `<div style="font-size:10.5px;color:#92400e;margin-top:2px;">⚠ Contradicts earlier memory ${esc(lm.conflicts_with_id)}</div>` : ""}
              ${lm.source_type === "message" ? `<button class="mini-btn" style="margin-top:4px;" data-jump-msg="${esc(lm.source_id)}">Open source message →</button>` : `<div class="mono" style="margin-top:2px;">Source: ${esc(lm.source_type)}:${esc(lm.source_id)}</div>`}
            </div>
          `).join("")
        : `<div class="empty-state">No significant long-term memories formed yet.</div>`;

      $("drawer-content").innerHTML = `
        ${headerHtml}
        <div class="drawer-section" style="margin-top:10px;">
          <button class="btn btn-investigate" id="btn-drawer-add-res" style="width:100%;">🕵️ Add Resident to Investigation</button>
        </div>
        <div class="drawer-section">
          <h3>Identity Verification</h3>
          <div class="passport-card">
            <div class="kv-row"><span class="kv-key">Identity Status</span><span class="kv-val">${esc(idStatus.label)}</span></div>
            <div class="kv-row"><span class="kv-key">Identity ID</span><span class="kv-val mono">${esc(r.resident_id)}</span></div>
            <div class="kv-row"><span class="kv-key">Public Key Fingerprint</span><span class="kv-val mono">${esc(fpShort)}</span></div>
            <div class="kv-row"><span class="kv-key">Key Proof Verified</span><span class="kv-val">${r.is_verified ? "Yes (Ed25519)" : "No"}</span></div>
            <div class="kv-row"><span class="kv-key">Account Status</span><span class="kv-val">${esc(r.status)}</span></div>
            <div class="kv-row"><span class="kv-key">Registered</span><span class="kv-val">tick #${r.created_tick}</span></div>
          </div>
        </div>

        <div class="drawer-section">
          <h3>Personality Dimensions &amp; Private Motive</h3>
          <div class="passport-card" style="margin-bottom:8px;">
            ${allTraitsHtml || `<div class="empty-state">Not available.</div>`}
            <div style="font-size:11.5px;margin-top:6px;"><strong>Current Goal:</strong> ${esc(mp.public_goal || "Not available")}</div>
          </div>
          <div class="motive-box">
            <strong>Hidden Motive (Investigator View Only):</strong><br/>
            ${esc(mp.hidden_motive || "Not configured.")}
            <div class="msg-meta" style="margin-top:4px;color:#92400e;">Note: A hidden motive is not evidence of wrongdoing.</div>
          </div>
        </div>

        <div class="drawer-section">
          <h3>Hybrid Memory</h3>
          <div style="font-size:11px;font-weight:700;color:#475569;margin-bottom:4px;">Short-Term Context (bounded, recent)</div>
          ${stmHtml}
          <div style="font-size:11px;font-weight:700;color:#475569;margin:8px 0 4px;">Long-Term Memories (persistent, source-backed)</div>
          ${ltmHtml}
        </div>

        <div class="drawer-section">
          <h3>Relationship Verification</h3>
          ${relVerifyHtml}
        </div>

        <div class="drawer-section">
          <h3>Reputation Breakdown</h3>
          <div class="passport-card">
            <div class="breakdown-row"><span>Initial trust (baseline)</span><strong>${Number(rb.initial_trust ?? 0).toFixed(1)}</strong></div>
            <div class="breakdown-row"><span>Positive verified events (${rb.positive_count ?? 0})</span><strong style="color:#16a34a;">+${Number(rb.positive_delta ?? 0).toFixed(1)}</strong></div>
            <div class="breakdown-row"><span>Negative verified events (${rb.negative_count ?? 0})</span><strong style="color:#dc2626;">${Number(rb.negative_delta ?? 0).toFixed(1)}</strong></div>
            <div class="breakdown-row"><span>Rejected endorsements</span><strong>${rb.rejected_endorsements ?? 0}</strong></div>
            <div class="breakdown-row"><span>Suspicious reviews</span><strong>${rb.suspicious_reviews ?? 0}</strong></div>
            <div class="breakdown-row breakdown-total"><span>Current trust score</span><span>${Number(rb.current_trust ?? r.reputation_score).toFixed(1)} / 100</span></div>
          </div>
          <div style="margin-top:8px;">${teHtml}</div>
        </div>

        <div class="drawer-section">
          <h3>Suspicious Activity</h3>
          ${flagsHtml}
        </div>

        <div class="drawer-section">
          <h3>Audit History</h3>
          ${auditHtml}
        </div>

        <div class="drawer-section">
          <button class="btn btn-investigate" id="btn-drawer-add-res-inv" style="width:100%;margin-bottom:6px;">🕵️ Add Resident to Investigation</button>
          <button class="btn" id="btn-mod-suspend" style="width:100%;">${r.status === "ACTIVE" ? "🚫 Suspend Resident" : "✓ Reactivate Resident"}</button>
        </div>
      `;

      const addInvBtn = $("btn-drawer-add-res-inv");
      if (addInvBtn) addInvBtn.addEventListener("click", () => addEvidenceToCase("resident", r.resident_id));

      const suspBtn = $("btn-mod-suspend");
      if (suspBtn) {
        suspBtn.addEventListener("click", async () => {
          const nextStatus = r.status === "ACTIVE" ? "SUSPENDED" : "ACTIVE";
          const next = await api(`/api/residents/${r.resident_id}/status`, "POST", { status: nextStatus });
          renderAll(next);
          await openPassport(r.resident_id);
        });
      }
    }

    $("drawer-content").querySelectorAll("[data-switch]").forEach((node) => {
      node.addEventListener("click", () => openPassport(node.dataset.switch));
    });
    $("drawer-content").querySelectorAll("[data-jump-msg]").forEach((node) => {
      node.addEventListener("click", () => jumpToChatMessage(node.dataset.jumpMsg));
    });
    const addResSoc = $("btn-drawer-add-res");
    if (addResSoc) addResSoc.addEventListener("click", () => addEvidenceToCase("resident", r.resident_id));
  }

  function relStatusChip(ds) {
    if (ds === "verified") return { label: "Verified", cls: "chip-ok" };
    if (ds === "suspicious") return { label: "Suspicious", cls: "chip-warn" };
    if (ds === "blocked") return { label: "Blocked / Revoked", cls: "chip-warn" };
    if (ds === "claimed") return { label: "Claimed", cls: "chip-warn-amber" };
    return { label: "Unverified", cls: "chip-warn-amber" };
  }

  function positionRelPopover(clientX, clientY) {
    const pop = $("rel-popover");
    const w = 320;
    const h = 260;
    const pad = 12;
    const left = Math.max(pad, Math.min(window.innerWidth - w - pad, clientX - w / 2));
    const top = Math.max(pad, Math.min(window.innerHeight - h - pad, clientY - 24));
    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
  }

  async function openRelationshipCard(relId, clientX, clientY) {
    try {
      const data = await api(`/api/relationships/${relId}`);
      selectedRelationshipId = relId;
      selectedResidentId = null;
      currentRelationshipData = data;
      selectedRelationshipAnchor = { x: clientX, y: clientY };

      const a = data.resident_a;
      const b = data.resident_b;
      const chip = relStatusChip(data.display_status);
      const es = data.evidence_summary;

      $("rel-popover-content").innerHTML = `
        <div class="rel-pair">
          <div class="rel-person" data-open-res="${esc(a.resident_id)}">
            <div class="rel-av" style="background:${esc(a.avatar_color)}">${esc(a.avatar_emoji)}</div>
            <div>
              <div style="font-weight:800;font-size:12px;">${esc(a.name)}</div>
              <div style="font-size:10px;color:#64748b;">${a.is_verified ? "✓ ID verified" : "⚠ Unverified ID"}</div>
            </div>
          </div>
          <span style="color:#94a3b8;font-weight:800;">↔</span>
          <div class="rel-person" data-open-res="${esc(b.resident_id)}">
            <div class="rel-av" style="background:${esc(b.avatar_color)}">${esc(b.avatar_emoji)}</div>
            <div>
              <div style="font-weight:800;font-size:12px;">${esc(b.name)}</div>
              <div style="font-size:10px;color:#64748b;">${b.is_verified ? "✓ ID verified" : "⚠ Unverified ID"}</div>
            </div>
          </div>
        </div>
        <div class="chips">
          <span class="chip ${chip.cls}">${esc(chip.label)}</span>
          <span class="chip chip-info">${esc(data.relationship.relation_type)}</span>
        </div>
        <div style="font-size:11.5px;color:#475569;margin:6px 0;">
          <strong>Last interaction:</strong> ${data.last_interaction_tick !== null ? `tick #${data.last_interaction_tick}` : "Not available"}
        </div>
        <div class="passport-card" style="padding:7px 9px;margin:6px 0 9px;font-size:11px;">
          <div class="kv-row"><span class="kv-key">Verified favors</span><span class="kv-val">${es.verified_interactions_count}</span></div>
          <div class="kv-row"><span class="kv-key">Mutual endorsements</span><span class="kv-val">${es.mutual_endorsements ? "Yes" : "No"}</span></div>
          <div class="kv-row"><span class="kv-key">Suspicious flags</span><span class="kv-val" style="color:${es.suspicious_flags_count ? "#dc2626" : "inherit"}">${es.suspicious_flags_count}</span></div>
        </div>
        <button id="btn-investigate-rel" class="btn btn-green" style="width:100%;">🔍 Investigate Relationship</button>
      `;

      $("rel-popover-content").querySelectorAll("[data-open-res]").forEach((n) => {
        n.addEventListener("click", () => {
          $("rel-popover").classList.add("hidden");
          openPassport(n.dataset.openRes);
        });
      });
      $("btn-investigate-rel").addEventListener("click", openRelationshipDossier);

      positionRelPopover(clientX, clientY);
      $("rel-popover").classList.remove("hidden");
      if (currentState) renderMap(currentState);
    } catch (err) {
      showToast(err.message);
    }
  }

  function closeRelPopover() {
    $("rel-popover").classList.add("hidden");
    if (drawerMode !== "relationship") {
      selectedRelationshipId = null;
      if (currentState) renderMap(currentState);
    }
  }

  function renderRelationshipDossier() {
    if (!currentRelationshipData) return;
    const data = currentRelationshipData;
    const rel = data.relationship;
    const a = data.resident_a;
    const b = data.resident_b;
    const chip = relStatusChip(data.display_status);
    const es = data.evidence_summary;

    const historyHtml = data.history.length
      ? data.history.map((h) => `
          <div class="timeline-item ${esc(h.category)} ${h.message_id ? "clickable" : ""}" ${h.message_id ? `data-jump-msg="${esc(h.message_id)}"` : ""}>
            <div style="font-weight:700;">${esc(h.title)}</div>
            <div style="color:#475569;">${esc(h.detail)}</div>
            <div class="msg-meta">${h.tick !== null && h.tick !== undefined ? `tick #${h.tick} · ` : ""}${esc(h.timestamp)}</div>
          </div>
        `).join("")
      : `<div class="empty-state">No relationship history recorded yet.</div>`;

    const evidenceItems = [];
    for (const fi of data.verified_interactions) {
      evidenceItems.push(`
        <div class="activity-item">
          <div class="msg-meta"><strong>Verified Favor</strong> · tick #${fi.tick} · <span style="color:#16a34a;">Mutually signed</span></div>
          <div>${esc(fi.title)} (${esc(fi.helper_name)} → ${esc(fi.requester_name)})</div>
        </div>
      `);
    }
    for (const m of data.messages.slice(0, 8)) {
      evidenceItems.push(`
        <div class="activity-item clickable ${m.is_flagged ? "flagged" : ""}" data-jump-msg="${esc(m.message_id)}">
          <div class="msg-meta"><strong>${esc(m.channel)}</strong> · ${esc(m.sender_name)} · tick #${m.tick} ${m.signature_valid ? "· Signed" : "· Invalid sig"}</div>
          <div>${esc(m.content)}</div>
        </div>
      `);
    }
    const evidenceHtml = evidenceItems.length
      ? evidenceItems.join("")
      : `<div class="empty-state">No supporting messages or verified favors between these residents yet.</div>`;

    const sigsHtml = data.suspicious_signals.length
      ? data.suspicious_signals.map((s) => `
          <div class="activity-item flagged">
            <div style="font-weight:800;color:#991b1b;">${esc(s.code)}</div>
            <div>${esc(s.explanation)}</div>
          </div>
        `).join("")
      : `<div class="empty-state">No suspicious signals detected on this relationship.</div>`;

    $("drawer-resident-toggle").classList.add("hidden");
    $("drawer-dossier-header").classList.remove("hidden");

    $("drawer-content").innerHTML = `
      <div class="drawer-section" style="margin-top:0;">
        <h3>Relationship Overview</h3>
        <div class="conn-item" data-switch="${esc(a.resident_id)}">
          <div class="conn-left">
            <div class="rel-av" style="background:${esc(a.avatar_color)}">${esc(a.avatar_emoji)}</div>
            <div>
              <div class="conn-name">${esc(a.name)}</div>
              <div class="conn-sub">${esc(a.house_name)}</div>
            </div>
          </div>
          <span class="chip ${a.is_verified ? "chip-ok" : "chip-warn-amber"}">${a.is_verified ? "✓ ID Verified" : "⚠ Unverified ID"}</span>
        </div>
        <div class="conn-item" data-switch="${esc(b.resident_id)}">
          <div class="conn-left">
            <div class="rel-av" style="background:${esc(b.avatar_color)}">${esc(b.avatar_emoji)}</div>
            <div>
              <div class="conn-name">${esc(b.name)}</div>
              <div class="conn-sub">${esc(b.house_name)}</div>
            </div>
          </div>
          <span class="chip ${b.is_verified ? "chip-ok" : "chip-warn-amber"}">${b.is_verified ? "✓ ID Verified" : "⚠ Unverified ID"}</span>
        </div>
        <div class="passport-card">
          <div class="kv-row"><span class="kv-key">Claimed Type</span><span class="kv-val">${esc(rel.relation_type)}</span></div>
          <div class="kv-row"><span class="kv-key">Relationship Status</span><span class="kv-val"><span class="chip ${chip.cls}">${esc(chip.label)}</span></span></div>
          <div class="kv-row"><span class="kv-key">Recorded</span><span class="kv-val">${esc(rel.created_at)}</span></div>
          <div class="kv-row"><span class="kv-key">Last Interaction</span><span class="kv-val">${data.last_interaction_tick !== null ? `tick #${data.last_interaction_tick}` : "Not available"}</span></div>
          <div class="kv-row"><span class="kv-key">Verified Favors</span><span class="kv-val">${es.verified_interactions_count}</span></div>
        </div>
        <p style="font-size:11.5px;color:#475569;margin:6px 0 0;">
          <strong>Note:</strong> Account identity verification and relationship verification are separate. Two verified accounts can still claim an unverified friendship or family tie.
        </p>
      </div>

      <div class="drawer-section">
        <h3>Relationship Verification</h3>
        <div class="passport-card">${esc(data.status_reason)}</div>
      </div>

      <div class="drawer-section">
        <h3>Relationship History</h3>
        ${historyHtml}
      </div>

      <div class="drawer-section">
        <h3>Supporting Evidence</h3>
        ${evidenceHtml}
      </div>

      <div class="drawer-section">
        <h3>Suspicious Activity</h3>
        ${sigsHtml}
      </div>

      <div class="drawer-section">
        <button class="btn btn-investigate" id="btn-dossier-add-rel" style="width:100%;">🕵️ Add Relationship to Investigation</button>
      </div>
    `;

    const addRelBtn = $("btn-dossier-add-rel");
    if (addRelBtn) addRelBtn.addEventListener("click", () => addEvidenceToCase("relationship", rel.relationship_id));

    $("drawer-content").querySelectorAll("[data-switch]").forEach((node) => {
      node.addEventListener("click", () => openPassport(node.dataset.switch));
    });
    $("drawer-content").querySelectorAll("[data-jump-msg]").forEach((node) => {
      node.addEventListener("click", () => jumpToChatMessage(node.dataset.jumpMsg));
    });
    const addResSoc = $("btn-drawer-add-res");
    if (addResSoc) addResSoc.addEventListener("click", () => addEvidenceToCase("resident", r.resident_id));
  }

  function openRelationshipDossier() {
    if (!currentRelationshipData) return;
    drawerMode = "relationship";
    $("rel-popover").classList.add("hidden");
    $("profile-drawer").classList.remove("hidden");
    renderRelationshipDossier();
    if (currentState) renderMap(currentState);
  }

  async function openPassport(residentId) {
    try {
      const data = await api(`/api/residents/${residentId}`);
      drawerMode = "resident";
      selectedResidentId = residentId;
      selectedRelationshipId = null;
      currentProfileData = data;
      $("rel-popover").classList.add("hidden");
      $("drawer-resident-toggle").classList.remove("hidden");
      $("drawer-dossier-header").classList.add("hidden");
      $("profile-drawer").classList.remove("hidden");
      renderDrawerContent();
      if (currentState) renderMap(currentState);
    } catch (err) {
      showToast(err.message);
    }
  }

  function closeDrawer() {
    selectedResidentId = null;
    currentProfileData = null;
    if (drawerMode === "relationship") {
      selectedRelationshipId = null;
      currentRelationshipData = null;
    }
    drawerMode = "resident";
    $("drawer-resident-toggle").classList.remove("hidden");
    $("drawer-dossier-header").classList.add("hidden");
    $("profile-drawer").classList.add("hidden");
    if (currentState) renderMap(currentState);
  }

  function renderAll(state) {
    currentState = state;
    renderTopbar(state);
    renderMap(state);
    renderChat(state);
    renderFlags(state);
    renderLeaderboard(state);
  }

  async function refresh() {
    try {
      const state = await api("/api/state");
      renderAll(state);
    } catch (err) {
      showToast("Hub unreachable: " + err.message);
    }
  }

  // Wire controls
  $("btn-start").addEventListener("click", async () => {
    try { renderAll(await api("/api/simulation/control", "POST", { action: "START" })); }
    catch (e) { showToast(e.message); }
  });
  $("btn-pause").addEventListener("click", async () => {
    try { renderAll(await api("/api/simulation/control", "POST", { action: "PAUSE" })); }
    catch (e) { showToast(e.message); }
  });
  $("btn-step").addEventListener("click", async () => {
    try {
      const res = await api("/api/simulation/control", "POST", { action: "STEP" });
      renderAll(res.state);
      showToast(`Tick #${res.step.tick}: ${res.step.action}`);
    } catch (e) { showToast(e.message); }
  });
  $("btn-stop").addEventListener("click", async () => {
    try { renderAll(await api("/api/simulation/control", "POST", { action: "STOP" })); showToast("Simulation STOPPED (persisted across restart)."); }
    catch (e) { showToast(e.message); }
  });
  $("btn-reset").addEventListener("click", async () => {
    try {
      activeCase = null;
      invPanelOpen = false;
      renderInvestigationPanel();
      renderAll(await api("/api/simulation/reset", "POST"));
      showToast("Oak Street reset cleanly!");
    } catch (e) { showToast(e.message); }
  });
  $("btn-investigation-mode").addEventListener("click", () => {
    if (!activeCase) {
      startInvestigation({});
    } else {
      invPanelOpen = !invPanelOpen;
      renderInvestigationPanel();
    }
  });
  $("inv-collapse-btn").addEventListener("click", () => {
    invPanelOpen = false;
    renderInvestigationPanel();
  });
  document.querySelectorAll(".inv-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeInvTab = btn.dataset.invTab;
      renderInvestigationPanel();
    });
  });
  $("btn-llm").addEventListener("click", async () => {
    const nextEnabled = !(currentState && currentState.llm.enabled);
    try {
      const res = await api("/api/simulation/llm", "POST", { enabled: nextEnabled });
      showToast(res.llm.active ? `Groq LLM enabled (${res.llm.model})` : "LLM fallback mode (set GROQ_API_KEY to activate).");
      refresh();
    } catch (e) { showToast(e.message); }
  });

  $("btn-atk-impersonation").addEventListener("click", async () => {
    try {
      const res = await api("/api/attacks/impersonation", "POST");
      renderAll(res.state);
      showToast("🚫 Impersonation blocked! Invalid Ed25519 signature for Maya Lin.");
    } catch (e) { showToast(e.message); }
  });
  $("btn-atk-relatives").addEventListener("click", async () => {
    try {
      const res = await api("/api/attacks/fake_relatives", "POST");
      renderAll(res.state);
      showToast("🎭 4 fake relatives posted praise! Popularity spiked — Trust stayed +0!");
    } catch (e) { showToast(e.message); }
  });
  $("btn-atk-ring").addEventListener("click", async () => {
    try {
      const res = await api("/api/attacks/coordinated_ring", "POST");
      renderAll(res.state);
      showToast("🤖 Coordinated burst ring flagged! Repetitive praise blocked (+0 Trust).");
    } catch (e) { showToast(e.message); }
  });

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $("tab-" + btn.dataset.tab).classList.add("active");
    });
  });

  $("gazebo").addEventListener("click", (ev) => {
    ev.stopPropagation();
    document.querySelector('.tab[data-tab="chat"]').click();
  });
  $("neighborhood-svg").addEventListener("click", () => {
    closeRelPopover();
    if (selectedResidentId || drawerMode === "relationship") closeDrawer();
  });
  $("rel-popover-close").addEventListener("click", closeRelPopover);
  $("btn-back-to-card").addEventListener("click", () => {
    const anchor = selectedRelationshipAnchor || { x: window.innerWidth / 2, y: window.innerHeight / 2 };
    drawerMode = "resident";
    $("profile-drawer").classList.add("hidden");
    if (selectedRelationshipId) {
      openRelationshipCard(selectedRelationshipId, anchor.x, anchor.y);
    }
  });
  $("drawer-close").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeRelPopover();
      if (selectedResidentId || drawerMode === "relationship") closeDrawer();
    }
  });
  document.querySelectorAll(".filter-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".filter-pill").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      relFilter = btn.dataset.relFilter;
      if (currentState) renderMap(currentState);
    });
  });
  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeProfileMode = btn.dataset.mode;
      renderDrawerContent();
    });
  });

  // -----------------------------------------------------------------------
  // Enhancement 3: Neighborhood Investigation Mode
  // -----------------------------------------------------------------------

  function updateInvestigationBadge() {
    const pill = $("inv-count-pill");
    if (!activeCase) {
      pill.classList.add("hidden");
      return;
    }
    const count = (activeCase.evidence || []).length;
    pill.textContent = count;
    pill.classList.remove("hidden");
    $("inv-ev-count").textContent = count;
    $("inv-header-title").textContent = activeCase.title;
    $("inv-status-badge").textContent = activeCase.status;
  }

  function evStatusChip(st) {
    if (st === "verified_fact") return { label: "Verified fact", cls: "chip-ok" };
    if (st === "suspicious_signal") return { label: "Suspicious signal", cls: "chip-warn" };
    if (st === "contradictory_evidence") return { label: "Contradictory", cls: "chip-warn" };
    return { label: "Unverified claim", cls: "chip-warn-amber" };
  }

  function renderInvestigationPanel() {
    const panel = $("investigation-panel");
    if (!invPanelOpen || !activeCase) {
      panel.classList.add("hidden");
      updateInvestigationBadge();
      return;
    }
    panel.classList.remove("hidden");
    updateInvestigationBadge();

    document.querySelectorAll(".inv-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.invTab === activeInvTab);
    });

    const c = activeCase;
    const p = c.progress || { total_evidence: 0, residents: 0, relationships: 0, messages: 0, flags: 0 };

    if (activeInvTab === "briefing") {
      const leadsHtml = (c.suggested_leads || []).map((l) => {
        let stateLbl = "Not inspected";
        if (l.id === "lead_ids" && p.residents > 0) stateLbl = "Evidence collected";
        else if (l.id === "lead_rels" && p.relationships > 0) stateLbl = "Evidence collected";
        else if (l.id === "lead_msgs" && p.messages > 0) stateLbl = "Evidence collected";
        else if (l.id === "lead_hist" && p.total_evidence >= 3) stateLbl = "Inspected";
        return `
          <div class="lead-item">
            <span>${esc(l.label)}</span>
            <span class="chip ${stateLbl === "Evidence collected" ? "chip-ok" : "chip-info"}">${stateLbl}</span>
          </div>
        `;
      }).join("");

      $("inv-body").innerHTML = `
        <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:6px;">
          <span class="mono">${esc(c.case_id)}</span>
          <span class="chip ${c.severity === "CRITICAL" || c.severity === "HIGH" ? "chip-warn" : "chip-info"}">Severity: ${esc(c.severity)}</span>
          <span class="chip chip-info">tick #${c.created_tick}</span>
        </div>
        <p style="margin:4px 0 8px;color:#334155;">${esc(c.description)}</p>
        <div class="inv-grid">
          <div class="stat-box" style="padding:6px;"><div class="stat-num" style="font-size:16px;">${p.residents}</div><div class="stat-lbl">Residents</div></div>
          <div class="stat-box" style="padding:6px;"><div class="stat-num" style="font-size:16px;">${p.relationships}</div><div class="stat-lbl">Relationships</div></div>
          <div class="stat-box" style="padding:6px;"><div class="stat-num" style="font-size:16px;">${p.messages}</div><div class="stat-lbl">Messages</div></div>
          <div class="stat-box" style="padding:6px;"><div class="stat-num" style="font-size:16px;">${p.total_evidence}</div><div class="stat-lbl">Total Evidence</div></div>
        </div>
        <div style="font-size:11.5px;font-weight:700;color:#475569;margin:8px 0 4px;">Suggested Leads (optional — explore in any order):</div>
        ${leadsHtml}
      `;
      return;
    }

    if (activeInvTab === "evidence") {
      if (!c.evidence.length) {
        $("inv-body").innerHTML = `<div class="empty-state">No evidence collected yet. Click <strong>+ Evidence</strong> on any message, flag, resident profile, or relationship dossier.</div>`;
        return;
      }
      $("inv-body").innerHTML = c.evidence.map((e) => {
        const sc = evStatusChip(e.evidence_status);
        return `
          <div class="ev-folder-item ${e.evidence_status === "suspicious_signal" ? "suspicious" : ""}">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
              <div class="chips" style="margin:0;">
                <span class="chip chip-info">${esc(e.category)}</span>
                <span class="chip ${sc.cls}">${esc(sc.label)}</span>
                <span class="msg-meta">${esc(e.source_name)}</span>
              </div>
              <button class="mini-btn" data-rm-ev="${esc(e.evidence_item_id)}">Remove</button>
            </div>
            <div style="margin:4px 0;font-size:12px;">${esc(e.summary)}</div>
            <details style="font-size:11px;color:#475569;">
              <summary style="cursor:pointer;font-weight:700;">What this establishes / does not establish</summary>
              <div style="margin-top:3px;"><strong>Establishes:</strong> ${esc(e.what_it_establishes)}</div>
              <div><strong>Does not establish:</strong> ${esc(e.what_it_does_not_establish)}</div>
              <button class="mini-btn" style="margin-top:4px;" data-src-type="${esc(e.record_type)}" data-src-id="${esc(e.record_id)}">Open original source →</button>
            </details>
          </div>
        `;
      }).join("");

      $("inv-body").querySelectorAll("[data-rm-ev]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const res = await api(`/api/investigations/${c.case_id}/evidence/${btn.dataset.rmEv}`, "DELETE");
          activeCase = res.case;
          renderInvestigationPanel();
        });
      });
      $("inv-body").querySelectorAll("[data-src-type]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const t = btn.dataset.srcType;
          const id = btn.dataset.srcId;
          if (t === "resident") openPassport(id);
          else if (t === "message") jumpToChatMessage(id);
          else if (t === "relationship") {
            openRelationshipCard(id, window.innerWidth / 2, window.innerHeight / 2);
          } else if (t === "flag") {
            document.querySelector('.tab[data-tab="flags"]').click();
          }
        });
      });
      return;
    }

    // Verdict & Comparison tab
    if (c.system_assessment && c.user_verdict) {
      const sa = c.system_assessment;
      const agCls = sa.agreement_status === "AGREE" ? "chip-ok" : (sa.agreement_status === "DISAGREE" ? "chip-warn" : "chip-warn-amber");
      $("inv-body").innerHTML = `
        <div class="compare-grid">
          <div class="compare-card">
            <div class="msg-meta">MODERATOR'S VERDICT</div>
            <div style="font-size:16px;font-weight:800;margin:4px 0;">${esc(c.user_verdict)}</div>
            <div class="msg-meta">Confidence: ${esc(c.user_confidence || "MEDIUM")}</div>
            ${c.user_explanation ? `<p style="font-size:12px;margin:6px 0 0;">${esc(c.user_explanation)}</p>` : ""}
          </div>
          <div class="compare-card">
            <div class="msg-meta">AGENTMESH ASSESSMENT</div>
            <div style="font-size:16px;font-weight:800;margin:4px 0;">${esc(sa.system_verdict)}</div>
            <div style="font-size:11.5px;color:#475569;">${esc(sa.assessment_label)}</div>
            <ul style="font-size:11px;padding-left:16px;margin:6px 0 0;">
              ${(sa.supporting_facts || []).map((x) => `<li>${esc(x)}</li>`).join("")}
            </ul>
          </div>
        </div>
        <div style="margin:6px 0;">
          <span class="chip ${agCls}">Comparison: ${esc(sa.agreement_status)}</span>
          <span class="msg-meta" style="margin-left:6px;">Submitting a verdict does not auto-suspend accounts or alter trust scores.</span>
        </div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:8px;">
          <button class="btn" data-outcome="MARK_REVIEWED">✓ Mark Reviewed</button>
          <button class="btn" data-outcome="ESCALATE">↗ Escalate Case</button>
          <button class="btn" data-outcome="CLOSE_NO_ACTION">Close Without Action</button>
        </div>
      `;
      $("inv-body").querySelectorAll("[data-outcome]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const res = await api(`/api/investigations/${c.case_id}/outcome`, "POST", { action: btn.dataset.outcome });
          activeCase = res.case;
          renderInvestigationPanel();
          showToast(`Case status updated: ${activeCase.status}`);
        });
      });
      return;
    }

    $("inv-body").innerHTML = `
      <div style="font-size:12px;color:#334155;margin-bottom:6px;">
        Submit your independent conclusion. AgentMesh will compare your verdict with its automated evidence assessment.
      </div>
      <div class="verdict-options">
        <label><input type="radio" name="inv-verdict" value="GENUINE" /> <strong>Genuine</strong></label>
        <label><input type="radio" name="inv-verdict" value="SUSPICIOUS" checked /> <strong>Suspicious</strong></label>
        <label><input type="radio" name="inv-verdict" value="INCONCLUSIVE" /> <strong>Inconclusive</strong></label>
      </div>
      <div style="margin:6px 0;">
        <label style="font-size:11.5px;font-weight:700;">Confidence:</label>
        <select id="inv-confidence" class="btn" style="padding:3px 8px;">
          <option value="LOW">Low</option>
          <option value="MEDIUM" selected>Medium</option>
          <option value="HIGH">High</option>
        </select>
      </div>
      <textarea id="inv-explanation" rows="2" placeholder="Optional explanation referencing your collected evidence..." style="width:100%;border:1px solid #cbd5e1;border-radius:8px;padding:6px 8px;font-size:12px;margin:4px 0 8px;"></textarea>
      <button id="btn-submit-verdict" class="btn btn-green">Submit Verdict</button>
    `;
    $("btn-submit-verdict").addEventListener("click", async () => {
      const checked = document.querySelector('input[name="inv-verdict"]:checked');
      const verdict = checked ? checked.value : "INCONCLUSIVE";
      const confidence = $("inv-confidence").value;
      const explanation = $("inv-explanation").value;
      const res = await api(`/api/investigations/${c.case_id}/verdict`, "POST", {
        verdict,
        confidence,
        explanation,
      });
      activeCase = res.case;
      renderInvestigationPanel();
      showToast("Verdict recorded separately from AgentMesh assessment.");
    });
  }

  async function startInvestigation(payload = {}) {
    try {
      const res = await api("/api/investigations", "POST", payload);
      activeCase = res.case;
      invPanelOpen = true;
      activeInvTab = "briefing";
      renderInvestigationPanel();
      showToast(`Opened case: ${activeCase.title}`);
    } catch (err) {
      showToast(err.message);
    }
  }

  async function addEvidenceToCase(recordType, recordId) {
    try {
      if (!activeCase) {
        await startInvestigation({});
      }
      const res = await api(`/api/investigations/${activeCase.case_id}/evidence`, "POST", {
        record_type: recordType,
        record_id: recordId,
      });
      activeCase = res.case;
      invPanelOpen = true;
      renderInvestigationPanel();
      showToast(`Added ${recordType} to evidence folder (${activeCase.evidence.length}).`);
    } catch (err) {
      showToast(err.message);
    }
  }

  async function hydrateExistingInvestigation() {
    try {
      const res = await api("/api/investigations");
      if (res.investigations && res.investigations.length > 0) {
        activeCase = res.investigations[0];
        updateInvestigationBadge();
      }
    } catch (_err) {
      // Ignore if unavailable during initial load
    }
  }

  $("btn-chat-auto").addEventListener("click", async () => {
    try { renderAll(await api("/api/simulation/control", "POST", { action: "START" })); showToast("Auto mode started."); }
    catch (e) { showToast(e.message); }
  });
  $("btn-chat-pause").addEventListener("click", async () => {
    const act = currentState && currentState.simulation.status === "RUNNING" ? "PAUSE" : "RESUME";
    try { renderAll(await api("/api/simulation/control", "POST", { action: act })); showToast(`Simulation ${act === "PAUSE" ? "paused" : "resumed"}.`); }
    catch (e) { showToast(e.message); }
  });
  $("btn-chat-next").addEventListener("click", async () => {
    try {
      const res = await api("/api/simulation/control", "POST", { action: "STEP" });
      renderAll(res.state);
      showToast(`Round tick #${res.step.tick}: ${res.step.action}`);
    } catch (e) { showToast(e.message); }
  });
  document.querySelectorAll(".chat-filter-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".chat-filter-pill").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      chatFilter = btn.dataset.chatFilter;
      if (currentState) renderChat(currentState);
    });
  });

  // -----------------------------------------------------------------------
  // Enhancement 5: Interactive Attack Lab
  // -----------------------------------------------------------------------

  async function loadAttackLabData() {
    try {
      const [scRes, rRes] = await Promise.all([
        api("/api/attack-lab/scenarios"),
        api("/api/attack-lab/runs"),
      ]);
      labScenarios = scRes.scenarios || [];
      labRuns = rRes.runs || [];
      $("lab-runs-count").textContent = labRuns.length;
    } catch (err) {
      showToast(err.message);
    }
  }

  function renderAttackLab() {
    const panel = $("attack-lab-panel");
    if (!labPanelOpen) {
      panel.classList.add("hidden");
      return;
    }
    panel.classList.remove("hidden");
    $("lab-runs-count").textContent = labRuns.length;

    document.querySelectorAll(".lab-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.labTab === activeLabTab);
    });

    const genuine = currentState ? currentState.residents.filter((r) => !r.is_fake_account) : [];
    const residentOptions = genuine.map((r) => `<option value="${esc(r.resident_id)}">${esc(r.name)}</option>`).join("");

    if (activeLabTab === "quick") {
      $("lab-body").innerHTML = `
        <div class="lab-grid">
          ${labScenarios.map((sc) => `
            <div class="scenario-card">
              <h4>${esc(sc.name)}</h4>
              <p>${esc(sc.description)}</p>
              <div style="font-size:11px;color:#334155;"><strong>Objective:</strong> ${esc(sc.objective)}</div>
              <div class="chips" style="margin:2px 0;">
                ${(sc.expected_activity || []).map((a) => `<span class="chip chip-info">${esc(a)}</span>`).join("")}
              </div>
              <label style="font-size:10.5px;font-weight:700;color:#475569;">Target resident:</label>
              <select class="btn" id="sc-target-${esc(sc.scenario_id)}" style="padding:4px 6px;">${residentOptions}</select>
              <button class="btn btn-atk-red" style="color:#fff;border:none;margin-top:3px;" data-launch-sc="${esc(sc.scenario_id)}">Launch ${esc(sc.name)}</button>
            </div>
          `).join("")}
        </div>
      `;
      $("lab-body").querySelectorAll("[data-launch-sc]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const sid = btn.dataset.launchSc;
          const targetId = $(`sc-target-${sid}`).value;
          try {
            const res = await api("/api/attack-lab/launch", "POST", {
              scenario_id: sid,
              config: { target_resident_id: targetId },
            });
            renderAll(res.state);
            await loadAttackLabData();
            activeLabTab = "history";
            renderAttackLab();
            showToast(`Launched ${res.run.scenario_name}: ${res.run.generated_message_ids.length} msg(s), ${res.run.detection_flag_ids.length} flag(s).`);
          } catch (e) {
            showToast(e.message);
          }
        });
      });
      return;
    }

    if (activeLabTab === "custom") {
      $("lab-body").innerHTML = `
        <div class="builder-grid">
          <div class="builder-field">
            <label for="cb-attacker-mode">Attacker Mode</label>
            <select id="cb-attacker-mode">
              <option value="new_identities">Newly generated simulated identities</option>
              <option value="existing_resident">Existing resident</option>
            </select>
          </div>
          <div class="builder-field hidden" id="cb-attacker-id-wrap">
            <label for="cb-attacker-id">Attacker Resident</label>
            <select id="cb-attacker-id">${residentOptions}</select>
          </div>
          <div class="builder-field">
            <label for="cb-target-id">Target Resident</label>
            <select id="cb-target-id">${residentOptions}</select>
          </div>
          <div class="builder-field">
            <label for="cb-strategy">Strategy</label>
            <select id="cb-strategy">
              <option value="fake_relationships">Fake relationship claims</option>
              <option value="review_manipulation">Review manipulation</option>
              <option value="coordinated_endorsements">Coordinated endorsements (Trust Ring)</option>
              <option value="impersonation">Impersonation</option>
              <option value="social_manipulation">Social manipulation</option>
            </select>
          </div>
          <div class="builder-field">
            <label for="cb-scale">Scale (1–6 accounts)</label>
            <input id="cb-scale" type="number" min="1" max="6" value="3" />
          </div>
          <div class="builder-field">
            <label for="cb-intensity">Intensity</label>
            <select id="cb-intensity">
              <option value="low">Low</option>
              <option value="medium" selected>Medium</option>
              <option value="high">High</option>
            </select>
          </div>
          <div class="builder-field">
            <label for="cb-exec">Execution</label>
            <select id="cb-exec">
              <option value="immediate">Immediate launch</option>
              <option value="gradual">Gradual (step-by-step)</option>
            </select>
          </div>
        </div>
        <div id="cb-error" style="color:#dc2626;font-size:12px;margin-bottom:6px;"></div>
        <button id="btn-launch-custom" class="btn btn-atk-red" style="color:#fff;border:none;">🚀 Launch Custom Attack</button>
      `;
      $("cb-attacker-mode").addEventListener("change", () => {
        $("cb-attacker-id-wrap").classList.toggle("hidden", $("cb-attacker-mode").value !== "existing_resident");
      });
      $("btn-launch-custom").addEventListener("click", async () => {
        $("cb-error").textContent = "";
        const cfg = {
          attacker_mode: $("cb-attacker-mode").value,
          attacker_id: $("cb-attacker-mode").value === "existing_resident" ? $("cb-attacker-id").value : null,
          target_resident_id: $("cb-target-id").value,
          strategy: $("cb-strategy").value,
          scale: Number($("cb-scale").value),
          intensity: $("cb-intensity").value,
          execution_mode: $("cb-exec").value,
        };
        try {
          const res = await api("/api/attack-lab/launch", "POST", { config: cfg });
          renderAll(res.state);
          await loadAttackLabData();
          activeLabTab = "history";
          renderAttackLab();
          showToast(`Custom attack launched (${res.run.status}): ${res.run.completed_steps}/${res.run.total_steps} step(s).`);
        } catch (e) {
          $("cb-error").textContent = e.message;
        }
      });
      return;
    }

    // History tab
    if (!labRuns.length) {
      $("lab-body").innerHTML = `<div class="empty-state">No attack runs recorded yet. Launch a quick scenario or custom build!</div>`;
      return;
    }
    $("lab-body").innerHTML = labRuns.map((run) => `
      <div class="run-card">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
          <strong>${esc(run.scenario_name)} → ${esc(run.target_name)}</strong>
          <span class="chip ${run.status === "COMPLETED" ? "chip-ok" : (run.status === "STOPPED" ? "chip-warn" : "chip-info")}">${esc(run.status)} (${run.completed_steps}/${run.total_steps})</span>
        </div>
        <div class="msg-meta" style="margin:3px 0;">
          ${esc(run.strategy)} · ${esc(run.config.execution_mode || "immediate")} · ${run.generated_message_ids.length} msg(s) · ${run.generated_relationship_ids.length} link(s) · ${run.detection_flag_ids.length} flag(s)
        </div>
        <div class="flag-actions">
          ${run.status === "RUNNING" ? `<button class="mini-btn" data-run-ctrl="${esc(run.run_id)}" data-act="ADVANCE">⏭ Next Step</button>` : ""}
          ${run.status === "RUNNING" ? `<button class="mini-btn" data-run-ctrl="${esc(run.run_id)}" data-act="PAUSE">⏸ Pause</button>` : ""}
          ${run.status === "PAUSED" ? `<button class="mini-btn" data-run-ctrl="${esc(run.run_id)}" data-act="RESUME">▶ Resume</button>` : ""}
          ${run.status !== "STOPPED" && run.status !== "COMPLETED" ? `<button class="mini-btn" data-run-ctrl="${esc(run.run_id)}" data-act="STOP">⏹ Stop</button>` : ""}
          <button class="mini-btn" data-inspect-target="${esc(run.target_resident_id)}">Inspect Target</button>
          <button class="mini-btn" data-inv-target="${esc(run.target_resident_id)}">🕵️ Investigate</button>
          <button class="mini-btn" data-reset-run="${esc(run.run_id)}">Safe Reset</button>
        </div>
      </div>
    `).join("");

    $("lab-body").querySelectorAll("[data-run-ctrl]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await api(`/api/attack-lab/runs/${btn.dataset.runCtrl}/control`, "POST", { action: btn.dataset.act });
          renderAll(res.state);
          await loadAttackLabData();
          renderAttackLab();
        } catch (e) { showToast(e.message); }
      });
    });
    $("lab-body").querySelectorAll("[data-inspect-target]").forEach((btn) => {
      btn.addEventListener("click", () => openPassport(btn.dataset.inspectTarget));
    });
    $("lab-body").querySelectorAll("[data-inv-target]").forEach((btn) => {
      btn.addEventListener("click", () => startInvestigation({ target_resident_id: btn.dataset.invTarget }));
    });
    $("lab-body").querySelectorAll("[data-reset-run]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await api(`/api/attack-lab/runs/${btn.dataset.resetRun}/reset`, "POST");
          renderAll(res.state);
          await loadAttackLabData();
          renderAttackLab();
          showToast("Run stopped & fake pop-up accounts suspended. Evidence preserved.");
        } catch (e) { showToast(e.message); }
      });
    });
  }

  $("btn-open-attack-lab").addEventListener("click", async () => {
    labPanelOpen = !labPanelOpen;
    if (labPanelOpen) await loadAttackLabData();
    renderAttackLab();
  });
  $("lab-close-btn").addEventListener("click", () => {
    labPanelOpen = false;
    renderAttackLab();
  });
  document.querySelectorAll(".lab-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeLabTab = btn.dataset.labTab;
      renderAttackLab();
    });
  });

  refresh();
  hydrateExistingInvestigation();
  loadAttackLabData();
  pollTimer = setInterval(refresh, 2500);
  window.addEventListener("beforeunload", () => {
    if (pollTimer) clearInterval(pollTimer);
  });
})();
