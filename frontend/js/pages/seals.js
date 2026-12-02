/* 冷链跨段 · 路段铅封 */
(function () {
  // 封册读集合按边分开：正式集合 / 中转旁路账册，一次只显示一边，详情不并列。
  let collection = "formal";
  const FORMAL_KEYS = ['id', 'seal_no', 'box_code', 'route_seg', 'status', 'sealed_at'];
  const BYPASS_KEYS = ['id', 'seal_no', 'box_code', 'route_seg', 'reject_reason', 'fingerprint', 'actor', 'created_at'];

  function paintBlade() {
    const formalBtn = document.getElementById("btn-col-formal");
    const bypassBtn = document.getElementById("btn-col-bypass");
    if (formalBtn) formalBtn.classList.toggle("active", collection === "formal");
    if (bypassBtn) bypassBtn.classList.toggle("active", collection === "bypass");
    const hint = document.getElementById("collection-hint");
    if (hint) {
      hint.textContent =
        collection === "formal"
          ? "当前读：正式集合（route_seal）"
          : "当前读：中转旁路账册（seal_bypass）· 拒因指纹";
    }
  }

  async function reloadBlade() {
    const isBypass = collection === "bypass";
    const url = isBypass ? "/api/seals?collection=bypass" : "/api/seals";
    const data = await CS.api("GET", url);
    CS.renderTable(
      document.getElementById("data-table"),
      data.items,
      isBypass ? BYPASS_KEYS : FORMAL_KEYS,
      isBypass ? "bypass" : "formal"
    );
    if (isBypass) CS.wireRejectButtons();
    else CS.wireStatusButtons("/api/seals", reloadBlade);
    const s = await CS.api("GET", "/api/seals/summary");
    const el = document.getElementById("summary-box");
    if (el) {
      el.textContent = `标题：${s.title}\n总数：${s.total}\n按状态：${JSON.stringify(s.by_status, null, 2)}`;
    }
    await CS.loadOverview();
  }

  CS.ready(async () => {
    CS.mountDrawer("seals");
    paintBlade();
    await reloadBlade();

    document.getElementById("btn-col-formal")?.addEventListener("click", async () => {
      collection = "formal";
      paintBlade();
      await reloadBlade();
    });
    document.getElementById("btn-col-bypass")?.addEventListener("click", async () => {
      collection = "bypass";
      paintBlade();
      await reloadBlade();
    });
    document.getElementById("btn-refresh")?.addEventListener("click", () => reloadBlade());

    document.getElementById("action-form")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      if (!CS.canWrite()) {
        CS.flash("观察员只读", true);
        return;
      }
      const body = Object.fromEntries(new FormData(ev.target).entries());
      try {
        await CS.api("POST", "/api/seals", body);
        CS.flash("已写入正式集合");
        ev.target.reset();
        collection = "formal";
        paintBlade();
        await reloadBlade();
      } catch (e) {
        // 拒因回显；旁路账册同时落了一条指纹，可切到旁路集合查看
        CS.flash(String(e.message || e), true);
        const out = document.getElementById("reject-detail");
        if (out) {
          out.textContent = `本次打封被拒：${String(e.message || e)}\n旁路账册已留下指纹，可切换「中转旁路账册」核对。`;
        }
      }
    });

    document.getElementById("btn-gate")?.addEventListener("click", async () => {
      const box = (document.getElementById("cross-box")?.value || "").trim();
      const out = document.getElementById("cross-box-out");
      if (!out) return;
      if (!box) {
        out.textContent = "先填箱号再读在押封键";
        return;
      }
      try {
        const d = await CS.api("GET", `/api/box/${encodeURIComponent(box)}/seal-gate`);
        const g = d.gate;
        let text = `箱 ${box} 在押封键：${g.blocked ? "拒封" : "可封"}\n`;
        text += `扣留中：${g.on_hold ? "是" : "否"} · 假释：${g.fake_release ? "是" : "否"}\n`;
        text += `拒因：${(g.reasons || []).join("；") || "无"}\n`;
        if (d.hold_lamp && d.hold_lamp.length) {
          text += `释态灯：${d.hold_lamp
            .map((x) => `${x.box_code} ${x.lamp.held ? "在押" : "已释"}${x.lamp.fake_release ? "(假释)" : ""}`)
            .join("；")}\n`;
        }
        text += `旁路拒因条数：${d.rejections.length}`;
        out.textContent = text;
      } catch (e) {
        out.textContent = String(e.message || e);
      }
    });
  });
})();
