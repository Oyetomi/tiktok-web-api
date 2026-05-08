#!/usr/bin/env python3
"""Inject fetch hook into all Brave pages to capture profile-update body."""
import asyncio, json, time
from pathlib import Path

CDP_URL = "http://localhost:9222"
OUT = Path("/Users/abbey/Desktop/tiktok-web-api/recon_profile_body.json")

HOOK = r"""
(() => {
  if (window.__profHookInstalled) return;
  window.__profHookInstalled = true;
  window.__profCalls = [];
  const origFetch = window.fetch;
  window.fetch = async function(input, init = {}) {
    const url = typeof input === "string" ? input : (input && input.url);
    if (url && /\/api\/update\/profile/.test(url)) {
      let body = null;
      try {
        const b = (init && init.body) || (input && input.body);
        if (typeof b === "string") body = b;
        else if (b instanceof URLSearchParams) body = b.toString();
        else if (b instanceof FormData) { const o={}; b.forEach((v,k)=>o[k]=v); body = JSON.stringify(o); }
        else if (b instanceof ArrayBuffer || ArrayBuffer.isView(b)) body = "BIN:"+(b.byteLength||b.length);
      } catch {}
      const hdrs = {};
      try { new Headers((init && init.headers) || {}).forEach((v,k)=>hdrs[k]=v); } catch {}
      window.__profCalls.push({ t: Date.now(), url, method: (init && init.method) || "POST", headers: hdrs, body });
    }
    return origFetch.apply(this, arguments);
  };

  const origOpen = XMLHttpRequest.prototype.open;
  const origSend = XMLHttpRequest.prototype.send;
  const origSet = XMLHttpRequest.prototype.setRequestHeader;
  XMLHttpRequest.prototype.open = function(m, u) { this.__pm = m; this.__pu = u; return origOpen.apply(this, arguments); };
  XMLHttpRequest.prototype.setRequestHeader = function(k, v) { this.__ph = this.__ph || {}; this.__ph[k] = v; return origSet.apply(this, arguments); };
  XMLHttpRequest.prototype.send = function(body) {
    if (this.__pu && /\/api\/update\/profile/.test(String(this.__pu))) {
      let bs = null;
      try { if (typeof body === "string") bs = body; else if (body instanceof URLSearchParams) bs = body.toString(); else if (body && body.byteLength!=null) bs = "BIN:"+body.byteLength; } catch {}
      window.__profCalls.push({ t: Date.now(), url: String(this.__pu), method: this.__pm, headers: this.__ph||{}, body: bs });
    }
    return origSend.apply(this, arguments);
  };
})();
"""


async def main():
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        browser = await pw.chromium.connect_over_cdp(CDP_URL)
        ctx = browser.contexts[0]
        print(f"[+] {len(ctx.pages)} pages — installing hook")

        async def install(p):
            try:
                await p.evaluate(HOOK)
                print(f"[+] hooked {p.url[:100]}")
            except Exception as e:
                print(f"[!] hook failed on {p.url[:60]}: {e}")

        for p in ctx.pages:
            await install(p)

        async def on_new(p):
            await p.wait_for_load_state("domcontentloaded")
            await install(p)
        ctx.on("page", lambda p: asyncio.create_task(on_new(p)))

        print("\n=== READY — go edit profile bio in Brave + Save ===\n")
        captured = []
        for _ in range(120):  # 4 min poll
            await asyncio.sleep(2)
            for p in ctx.pages:
                try:
                    calls = await p.evaluate("() => { const c = window.__profCalls || []; window.__profCalls = []; return c; }")
                    for c in calls:
                        captured.append(c)
                        OUT.write_text(json.dumps(captured, indent=2))
                        print(f"[!] PROFILE CALL: {c['method']} {c['url'][:80]}")
                        print(f"    body: {c.get('body')}")
                except Exception:
                    pass
            if captured: break
        print(f"\n[+] {len(captured)} → {OUT}")


asyncio.run(main())
